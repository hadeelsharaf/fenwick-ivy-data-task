# Data Architecture — Ivy (Ops Assistant)

## TL;DR

Split storage by how stable the shape of the data is, not by which system is trendiest:

| Data | Where | Why |
|---|---|---|
| Property / tenant / lease records (fields every agency has) | Postgres, fixed relational schema | Queryable, joinable, enforces referential integrity, supports compliance/audit needs |
| Per-agency variable fields (whatever each legacy system happens to export) | Postgres, `JSONB` column FK'd to the core entity | Flexible like a document store, but still lives next to — and can be indexed against — the structured data |
| Maintenance ticket text for semantic search | Postgres + `pgvector` extension | One less system to run at this stage; upgrade path to a dedicated vector DB stays open |

## Why not "one JSON-blob collection, no fixed schema"

It's a reasonable zero-to-one shortcut — no migration ever blocks onboarding a new agency — but it breaks down fast for what Ivy actually needs to do:

- **No queryable schema.** "Properties with leases expiring in 60 days" becomes an application-side scan-and-parse of every document instead of an indexed `WHERE` clause. That cost grows linearly with every agency you onboard.
- **No referential integrity.** Nothing stops a ticket pointing at a tenant or lease that doesn't exist, or a lease surviving after its property is deleted. In a compliance-heavy domain (tenant PII, lease terms), that's not just messy — it's a liability.
- **Joins become application logic.** Connecting ticket embeddings to lease status — exactly what's asked for in Q1.3 — turns into fetch-everything-then-join-in-Python instead of one SQL query. That's slower, harder to test, and harder to reason about at 3am.
- **Access control and audit get harder.** Property management data includes tenant PII. Field- or row-level access control (and audit trails) is native to Postgres (row-level security, column grants) and awkward to bolt onto a schemaless blob store.
- **Cost at scale.** No index selectivity means full-document scans as the collection grows — it's cheap on day one and expensive by month twelve, which is exactly when you can least afford to replatform.

The one thing it gets right — never blocking onboarding on a schema migration — is exactly what the `JSONB` column preserves, without giving up the rest.

## Architecture

```mermaid
flowchart TB
    A[Agency legacy export] --> B[Per-agency adapter<br/>normalize + validate]
    B --> C[(Postgres — core tables<br/>agencies / properties / tenants / leases)]
    B --> D[(Postgres — agency_raw JSONB<br/>GIN indexed, FK to core entity)]
    B --> E[Maintenance ticket text]
    E --> F[Chunk + embed]
    F --> G[(Postgres + pgvector<br/>ticket_embeddings)]
    G -- similarity search --> H[Ivy query layer]
    C -- lease / property join --> H
    D -- agency-specific fields --> H
    H --> I[Agent-facing UI]
```

- **Core tables** hold the ~20% of fields every agency shares (property address, tenant, lease start/end, rent). This is what powers the lease-expiry join.
- **`agency_raw` JSONB** absorbs whatever a given legacy system exports that doesn't map cleanly yet — indexed with a GIN index so it's still queryable, and foreign-keyed to a real `property_id`/`tenant_id` so it can't float free of the structured data. As patterns repeat across agencies, fields graduate from JSONB into real columns — a normal, low-drama migration instead of a system rewrite.
- **`pgvector`** keeps embeddings in the same database as the structured data. That means the SQL in Q1.3 is one query, not an app-layer merge of two systems. It also means one fewer piece of infrastructure to run, patch, and pay for as the first (and only) data hire.

### Minimal DDL (what `similar_tickets_query.sql` assumes)

```sql
CREATE TABLE leases (
    lease_id        text PRIMARY KEY,
    property_id     text NOT NULL,              -- FK -> properties
    lease_end_date  date NOT NULL
);

CREATE TABLE maintenance_tickets (
    ticket_id    text PRIMARY KEY,
    property_id  text NOT NULL,                 -- FK -> properties
    lease_id     text REFERENCES leases(lease_id),  -- nullable: not every ticket maps to one lease
    text         text NOT NULL,
    resolved     boolean NOT NULL DEFAULT false,
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE ticket_embeddings (
    vector_id    text PRIMARY KEY,              -- sha256(ticket_id:chunk_index), see ingest_ticket.py
    ticket_id    text NOT NULL REFERENCES maintenance_tickets(ticket_id) ON DELETE CASCADE,
    chunk_index  int  NOT NULL,
    embedding    vector(1536) NOT NULL,         -- dimension of the chosen embedding model
    UNIQUE (ticket_id, chunk_index)
);

-- Approximate-nearest-neighbor index; `ORDER BY embedding <=> $q LIMIT k`
-- queries are answered from this instead of scanning every vector.
CREATE INDEX ON ticket_embeddings USING hnsw (embedding vector_cosine_ops);
```

### Ticket ingestion — chunking and metadata strategy

Implemented in `ingest_ticket.py`. Both decisions below are driven by one
observation about the corpus: **a maintenance ticket is not a document.** The
median ticket is two or three sentences written by a busy agent or a tenant
("leak under kitchen sink, tenant reports water on the floor since Tuesday"),
not a 40-page lease. Strategies borrowed from document-RAG actively hurt here.

#### Chunking

| Decision | Choice | Why |
|---|---|---|
| Split short tickets? | **No** — text under the threshold passes through as a single chunk | A 40-word ticket already *is* one coherent semantic unit. Splitting it produces fragments that each embed to a weaker, noisier vector than the whole, and inflates the row count for nothing. Chunking is a remedy for text too long to embed faithfully; applied to short text it only subtracts signal. |
| Split unit | **Words**, sliding window (`max_words=250`, `overlap_words=40`) | Words approximate tokens closely enough for the length regime here without pulling in a tokenizer dependency, and they never split mid-word the way a character window does. |
| Window size | **250 words** (~330 tokens) | Far inside any current embedding model's context, so the limit is never the binding constraint. The real constraint is *dilution*: one vector averaged over too much text matches everything weakly. 250 words keeps a chunk to roughly one topic. |
| Overlap | **40 words** (~16%) | The failure mode without overlap is a boundary landing mid-sentence and cutting a symptom away from its cause ("...water damage spreading to the // unit below"). Overlap means any given sentence survives intact in at least one chunk. 16% buys that cheaply; higher overlap mostly buys near-duplicate vectors that crowd out real results in the top-k. |

**What would change this:** if ticket text starts carrying appended
correspondence threads or contractor reports (i.e. the corpus stops looking
like short tickets), the right move is structural chunking — split on message
or section boundaries — not a bigger word window. The word-window approach is
correct *for this corpus*, and is deliberately the simplest thing that is.

#### Metadata

Every chunk carries the fields below. None is incidental — each exists because
a specific query or failure mode needs it:

| Field | Why it's on the chunk |
|---|---|
| `ticket_id` | The join key back to `maintenance_tickets`, and the handle that makes re-ingestion idempotent (delete-by-ticket before upsert). Without it a vector is an orphan — retrievable but not explainable. |
| `property_id` | Lets retrieval scope to one property before ranking, and is the join key for the lease-expiry query in `similar_tickets_query.sql`. The most common real question is "has *this* property had this problem before", which is a filter, not a similarity. |
| `lease_id` (nullable) | Connects a ticket to lease terms — who was responsible, was it in-tenancy. Nullable on purpose: common-area and between-tenancy tickets legitimately map to no lease, and forcing one would mean inventing data. |
| `chunk_index` | Reconstruct ordering when several chunks of one ticket are retrieved, and half of the deterministic vector ID. |
| `text` | The chunk itself, stored alongside the vector so retrieval returns readable evidence in one hop rather than a second round-trip to Postgres per hit. |
| `resolved` | The fix for the Q2 regression. A vector store has no idea a ticket got closed later; without a status field on the chunk, retrieval has nothing to filter on and resolved tickets surface forever. See [`ingest_ticket_fixed.py`](https://github.com/hadeelsharaf/fenwick-ivy-data-fix-monitor/blob/main/ingest_ticket_fixed.py) in the Q2 repo. |
| `updated_at` | Freshness. Lets retrieval prefer recent context, and gives monitoring something to assert against (see [`MONITORING.md`](https://github.com/hadeelsharaf/fenwick-ivy-data-fix-monitor/blob/main/MONITORING.md) in the Q2 repo) — a chunk whose `updated_at` predates its ticket's is a sync bug, detectable as a query. |

**Deliberately *not* in metadata: tenant names and contact details.** Embedding
metadata is the least governed copy of the data — it gets denormalized, cached,
and shipped into prompts. Keeping PII out of it by construction is why the
governance note below stays cheap to honor. Unit numbers are fine; people's
names are not.

#### Vector IDs and idempotency

The vector ID is `sha256(ticket_id:chunk_index)` — a pure function of the
ticket's identity, never a random `uuid4()`. Same ticket, same chunk, same row,
so re-ingesting after an edit, a status change, or a retried timeout
**overwrites** instead of quietly accumulating near-duplicate vectors that then
compete with each other in the top-k. This is [the Q2 bug](https://github.com/hadeelsharaf/fenwick-ivy-data-fix-monitor), prevented by
construction rather than patched later.

Per-index IDs alone aren't sufficient, though: if an edit shrinks a ticket from
three chunks to one, chunks 1 and 2 from the previous ingest overwrite nothing
and survive as orphans — still indexed, still retrievable, now stale. So
ingestion deletes the ticket's existing vectors *before* upserting. That makes
re-ingestion idempotent as a whole, not merely per chunk index.

### Governance note (unprompted, because it matters here)
Property/tenant data is PII, and lease terms carry legal weight. From day one: row-level security on tenant-facing tables, no raw tenant PII in embedding metadata (ticket text can reference a unit number, not a tenant name), and an audit log on any read of tenant contact info. This is cheap to build in now and expensive to retrofit once agencies expect a security questionnaire answered.

## The one piece I would *not* build yet

**The dedicated vector-database migration.** Two concrete triggers define when that project becomes worth doing, and neither has fired: (a) vector query volume/QPS measurably competing with transactional Postgres load, or (b) the corpus growing past the range where `pgvector`'s HNSW/IVFFlat indexes stay fast (rule of thumb: tens of millions of vectors, or sub-50ms latency at high concurrent QPS).

Until a trigger fires, `pgvector` inside the existing Postgres instance is the deliberate interim: it covers ticket-scale semantic search comfortably up to a few million vectors, adds zero new infrastructure and zero new failure modes, and is watched by the same monitoring as the rest of Postgres. What's being deferred is not a technology choice but the *migration project* — standing up, operating, and keeping a second stateful system in sync — which would burn weeks of a one-person data team's three-month runway on a problem we don't yet have. And because embeddings are derived data, deferring stays cheap: when a trigger does fire, the move is a re-embed/replay from Postgres, not a data rescue.

## Cloud pieces deliberately deferred — add only when data volume demands it

There is a well-worn AWS-native lakehouse evolution of this design. None of it goes in on day one: every piece below adds monthly spend and operational surface, and the client's budget is a real constraint, so each earns its way in only when a concrete trigger fires — never speculatively.

| Piece | What it would add | Don't add until |
|---|---|---|
| S3 + Iceberg (via Glue) | Immutable raw landing zone for agency exports — replay, audit, rebuildability | Agency count / export volume outgrows "re-request the file"; cheapest item here, so it's the first to justify itself |
| Athena | SQL over the lake for analytics | Cross-agency reporting measurably strains the operational Postgres |
| DynamoDB | Single-digit-ms key-value reads | A proven access pattern actually needs that latency — not speculatively |
| OpenSearch Serverless | Hybrid vector + keyword retrieval | The pgvector revisit triggers above fire |
| Lake Formation | Centralized lake governance (row/column-level grants, audit) | A lake exists *and* has multiple consumers; until then Postgres RLS covers it |
| EventBridge / Kinesis | Streaming propagation of `resolved` / `updated_at` into derived indexes | Batch-sync freshness lag becomes visible to agents/users |

The ordering rule is simple: the trigger fires first, the invoice comes second. Until then, one Postgres instance is the whole bill.
