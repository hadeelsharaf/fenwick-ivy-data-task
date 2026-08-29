-- Q1.3 — semantically similar, UNRESOLVED tickets at properties whose
-- lease expires in the next 60 days.
--
-- ID format note: ticket IDs here ('t-1001', ...) are the RAW business
-- ticket_ids, assumed NOT to be in the format of the ingestion function's
-- _vector_id() (a sha256 hash). That hash is only the vector store's
-- internal row key for idempotent upserts; the raw ticket_id travels in
-- each vector's metadata, and that's what the search returns and what
-- joins against maintenance_tickets.ticket_id below.
--
-- Two versions on purpose:
--
--   Query A answers the brief exactly as worded: "assuming your vector
--   search returns a ranked list of ticket IDs to join against". That's
--   the shape you need when the vector store is a separate system — the
--   app runs the similarity search, gets ranked ticket IDs back, and
--   hands them to SQL.
--
--   Query B is what the Q1.1 architecture actually unlocks: embeddings
--   live in the SAME Postgres (pgvector), so the similarity search runs
--   inside the query itself — no app-layer hand-off at all. This is the
--   version we'd run in production; A is kept because it's what the brief
--   asks for and it's the fallback shape if we ever migrate to a
--   dedicated vector DB.
--
-- Join notes (apply to both):
--   * Ingestion stores lease_id on each ticket for exactly this join, so
--     it's used whenever it's known; property-level matching is only the
--     fallback for tickets that never mapped to a single lease.
--   * DISTINCT ON collapses the fan-out that fallback can cause when one
--     property has several leases ending inside the window — without it,
--     one ticket surfaces once per matching lease.


-- ---------------------------------------------------------------------
-- Query A — join against a ranked list handed in by the application
-- ---------------------------------------------------------------------
-- Assumes the application layer already ran the vector similarity search
-- and hands in a ranked list of ticket_ids (best match first). That
-- search looks like this (client-side, against the store built by
-- ingest_ticket.py):
--
--     query_vec = get_embedding("water leak under kitchen sink")
--     hits = vector_db.query(
--         vector=query_vec,            # cosine similarity against every chunk
--         top_k=50,                    # over-fetch: long tickets = several chunks
--         filter={"resolved": False},  # metadata filter at search time
--     )
--     # hits, ranked best-first, one row per CHUNK. Note: each hit's row
--     # KEY is the sha256 from _vector_id() — that's only the store's
--     # idempotent upsert key. The join key used here is the raw
--     # ticket_id carried in the hit's metadata:
--     #   [{"ticket_id": "t-1001", "chunk_index": 0, "score": 0.91},
--     #    {"ticket_id": "t-1042", "chunk_index": 2, "score": 0.87}, ...]
--     # keep each ticket's best-scoring chunk, then enumerate:
--     #   [("t-1001", 1), ("t-1042", 2), ("t-0987", 3)]
--
-- `ranked_matches` below is NOT real data: it's a mock standing in for
-- that result, materialized as literal rows so the file is self-contained
-- and runnable. In production the application builds it as a
-- parameterized VALUES list (or temp table) — one (ticket_id, rank) pair
-- per hit, best match first.

WITH ranked_matches (ticket_id, rank) AS (
    VALUES
        ('t-1001', 1),
        ('t-1042', 2),
        ('t-0987', 3)
        -- ... populated from the vector search results
)

SELECT *
FROM (
    SELECT DISTINCT ON (t.ticket_id)
        t.ticket_id,
        t.property_id,
        t.text,
        l.lease_id,
        l.lease_end_date,
        r.rank
    FROM ranked_matches r
    JOIN maintenance_tickets t ON t.ticket_id = r.ticket_id
    JOIN leases l
      ON  l.property_id = t.property_id
      AND (t.lease_id IS NULL OR l.lease_id = t.lease_id)
    WHERE t.resolved = false
      AND l.lease_end_date BETWEEN CURRENT_DATE AND CURRENT_DATE + INTERVAL '60 days'
    ORDER BY t.ticket_id, l.lease_end_date   -- keep the soonest-ending lease per ticket
) deduped
ORDER BY rank;


-- ---------------------------------------------------------------------
-- Query B — similarity computed in-database (pgvector, one query)
-- ---------------------------------------------------------------------
-- The application passes exactly one parameter:
--   :query_embedding — the embedded search text,
--                      e.g. get_embedding("water leak under sink")::vector
--
-- Similarity semantics: `1 - (embedding <=> q)` is cosine similarity —
-- the same quantity scikit-learn's cosine_similarity() puts in its
-- matrix. sklearn materializes the full N×N matrix; retrieval only needs
-- the one row comparing the query against every stored chunk, sorted.
-- The `ORDER BY <=> ... LIMIT` form lets Postgres answer that from the
-- HNSW index (approximate, ~log N) instead of scanning all N vectors.
-- (Schema for ticket_embeddings: see ARCHITECTURE.md, Minimal DDL.)

WITH chunk_matches AS (
    -- Query vs every stored chunk, best first. Over-fetch (50 chunks for
    -- a top-10 answer) because a long ticket is stored as several chunk
    -- vectors and can occupy multiple slots, and because resolved /
    -- no-expiring-lease tickets are only filtered out after this step.
    SELECT
        e.ticket_id,
        1 - (e.embedding <=> :query_embedding) AS similarity
    FROM ticket_embeddings e
    ORDER BY e.embedding <=> :query_embedding
    LIMIT 50
),

ticket_matches AS (
    -- Collapse chunks to tickets: a ticket is as similar as its
    -- best-matching chunk.
    SELECT ticket_id, MAX(similarity) AS similarity
    FROM chunk_matches
    GROUP BY ticket_id
)

SELECT *
FROM (
    SELECT DISTINCT ON (t.ticket_id)
        t.ticket_id,
        t.property_id,
        t.text,
        l.lease_id,
        l.lease_end_date,
        m.similarity
    FROM ticket_matches m
    JOIN maintenance_tickets t ON t.ticket_id = m.ticket_id
    JOIN leases l
      ON  l.property_id = t.property_id
      AND (t.lease_id IS NULL OR l.lease_id = t.lease_id)
    WHERE t.resolved = false
      AND l.lease_end_date BETWEEN CURRENT_DATE AND CURRENT_DATE + INTERVAL '60 days'
    ORDER BY t.ticket_id, l.lease_end_date   -- keep the soonest-ending lease per ticket
) deduped
ORDER BY similarity DESC
LIMIT 10;
