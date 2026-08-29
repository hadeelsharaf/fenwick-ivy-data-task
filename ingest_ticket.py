"""
Ingest a raw maintenance ticket: chunk the free text, embed each chunk,
and upsert into the vector store keyed off the ticket + property data
that lives in Postgres.

Decision notes (asked for in the brief):

- Chunking: most maintenance tickets are a few sentences ("leak under
  kitchen sink, tenant reports water on floor since Tuesday"). Chunking
  a 40-word ticket into pieces would hurt retrieval, not help it, so we
  only split text that's actually long enough to need it, and use a
  small word overlap so a chunk boundary doesn't cut a sentence's
  meaning in half.

- Metadata: every chunk carries property_id, lease_id, ticket_id and
  resolved status. That's not incidental — it's what makes the Q1.3
  SQL query possible (joining semantic matches back to lease data) and
  what lets retrieval filter out resolved tickets (the exact bug fixed
  in Q2).

- IDs: deterministic, derived from (ticket_id, chunk_index) rather than
  a random uuid4(). Re-ingesting the same ticket (an edit, a status
  change) overwrites its existing vectors instead of creating new ones
  next to them. This is the fix that Q2 needed retrofitted — here it's
  built in from the start. Per-index IDs alone don't cover an edit that
  *shrinks* a ticket's chunk count, so ingestion also deletes the
  ticket's existing vectors before upserting — see ingest_ticket().
"""

import hashlib
from datetime import datetime, timezone


def get_embedding(text: str) -> list[float]:
    """Stub — replace with a real embedding call (e.g. OpenAI, Azure OpenAI)."""
    raise NotImplementedError


def chunk_text(text: str, max_words: int = 250, overlap_words: int = 40) -> list[str]:
    """Word-based sliding-window chunking. Returns [text] unchanged if it's
    already short enough that chunking wouldn't add anything."""
    words = text.split()
    if len(words) <= max_words:
        return [text]

    chunks = []
    start = 0
    while start < len(words):
        end = start + max_words
        chunks.append(" ".join(words[start:end]))
        if end >= len(words):
            break
        start = end - overlap_words
    return chunks


def _vector_id(ticket_id: str, chunk_index: int) -> str:
    """Deterministic ID: same ticket + chunk always maps to the same vector,
    so upsert() overwrites instead of duplicating on re-ingestion."""
    return hashlib.sha256(f"{ticket_id}:{chunk_index}".encode()).hexdigest()


def ingest_ticket(
    vector_db,
    ticket_id: str,
    text: str,
    property_id: str,
    lease_id: str | None = None,
    resolved: bool = False,
) -> int:
    """Chunk, embed, and upsert one maintenance ticket. Returns the number
    of chunks written."""
    now = datetime.now(timezone.utc).isoformat()
    chunks = chunk_text(text)

    # Delete-before-upsert: per-index IDs overwrite chunks 0..n-1, but if an
    # edit shrank the ticket from 3 chunks to 1, chunks 1-2 from the previous
    # ingest would survive as orphaned, still-retrievable text. Clearing the
    # ticket's vectors first makes re-ingestion idempotent as a whole, not
    # just per chunk index.
    vector_db.delete(filter={"ticket_id": ticket_id})

    for i, chunk in enumerate(chunks):
        embedding = get_embedding(chunk)
        vector_db.upsert(
            id=_vector_id(ticket_id, i),
            vector=embedding,
            metadata={
                "ticket_id": ticket_id,
                "property_id": property_id,
                "lease_id": lease_id,
                "chunk_index": i,
                "text": chunk,
                "resolved": resolved,
                "updated_at": now,
            },
        )
    return len(chunks)


class InMemoryVectorDB:
    """Minimal in-memory stand-in for the vector store client so this file
    runs end to end with no external services. Mirrors the interface the
    real (pgvector-backed) client is expected to expose: upsert + delete."""

    def __init__(self):
        self.rows: dict[str, dict] = {}

    def upsert(self, id: str, vector: list[float], metadata: dict) -> None:
        self.rows[id] = {"vector": vector, "metadata": metadata}

    def delete(self, filter: dict) -> None:
        self.rows = {
            rid: row
            for rid, row in self.rows.items()
            if any(row["metadata"].get(k) != v for k, v in filter.items())
        }


if __name__ == "__main__":
    # Self-contained demo: ingest a long ticket (3 chunks), then re-ingest it
    # much shorter — the assert proves re-ingestion leaves neither orphaned
    # chunks nor duplicates.
    def get_embedding(text: str) -> list[float]:  # demo-only fake embedding
        return [float(len(text) % 7)] * 8

    db = InMemoryVectorDB()
    first = ingest_ticket(db, "t-1001", "leak under kitchen sink " * 150,
                          property_id="p-42", lease_id="l-7")
    second = ingest_ticket(db, "t-1001", "Leak under kitchen sink — fixed.",
                           property_id="p-42", lease_id="l-7")
    assert len(db.rows) == second == 1, "re-ingest left orphans or duplicates"
    print(f"first ingest: {first} chunks; after shorter re-ingest: "
          f"{len(db.rows)} row — no orphans, no duplicates")
