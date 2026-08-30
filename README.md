# Q1 — Data Architecture, Ingestion, Retrieval Query

Lead Data Engineer trial task for **Ivy** (Fenwick AI). This repo answers
**Question 1** only.

> **Two-repo submission.** Q2 — the retrieval-quality regression (root causes,
> corrected ingestion function, monitoring, founder update) — lives in
> [`fenwick-ivy-data-fix-monitor`](https://github.com/hadeelsharaf/fenwick-ivy-data-fix-monitor).
> The two are split so each question reads as a self-contained piece of work;
> where one genuinely depends on the other, the link is explicit rather than
> implied.

*Tooling note: Claude Code was consulted while preparing this submission, and
reviewed the repo with its skills when asked.*

## Contents

| File | Answers |
|---|---|
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | **Q1.1** — core data architecture, the JSON-blob critique, mermaid diagram, minimal DDL, and the one piece deliberately not built yet — plus the **Q1.2** chunking + metadata decision notes |
| [`ingest_ticket.py`](ingest_ticket.py) | **Q1.2** — chunk / embed / upsert function (rationale lives in `ARCHITECTURE.md`, next to the schema it implies) |
| [`similar_tickets_query.sql`](similar_tickets_query.sql) | **Q1.3** — semantically similar unresolved tickets joined against leases expiring within 60 days |
| [`requirements.txt`](requirements.txt) | Dependencies for `ingest_ticket.py` — none at runtime; stdlib only, Python 3.10+ |

## Running it

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python ingest_ticket.py
```

`ingest_ticket.py` runs a self-contained demo against an in-memory vector store
with fake embeddings: it ingests a long ticket (several chunks), re-ingests it
much shorter, and shows that re-ingestion leaves neither duplicates nor orphaned
chunks. For production, swap in a real embedding provider and a `pgvector`-backed
client — the client interface the demo mirrors is `upsert` + `delete`.

`requirements.txt` is intentionally empty of runtime pins (the code is stdlib
only) but names the production swap-ins it would carry.

The DDL that `similar_tickets_query.sql` assumes — `leases`,
`maintenance_tickets`, `ticket_embeddings` and its HNSW index — is in
[`ARCHITECTURE.md` → Minimal DDL](ARCHITECTURE.md#minimal-ddl-what-similar_tickets_querysql-assumes).
