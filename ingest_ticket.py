"""
Ingest a raw maintenance ticket: chunk the free text, embed each chunk, and
upsert it into the vector store, keyed off the ticket + property data that
lives in Postgres.

The reasoning behind the chunking parameters, the metadata field set, and the
deterministic-ID / delete-before-upsert scheme is written up in ARCHITECTURE.md
-> "Ticket ingestion — chunking and metadata strategy". It lives there rather
than here so the design rationale sits next to the schema it implies, instead
of drifting out of sync with it. Comments below note only what the code alone
doesn't make obvious.
"""

import hashlib
from datetime import datetime, timezone


def get_embedding(text: str) -> list[float]:
    """Stub — replace with a real embedding call (e.g. OpenAI, Azure OpenAI)."""
    raise NotImplementedError


def chunk_text(text: str, max_words: int = 250, overlap_words: int = 40) -> list[str]:
    """Word-based sliding-window chunking. Returns [text] unchanged when it's
    already short enough that splitting would subtract signal rather than add
    it — the common case for tickets. (ARCHITECTURE.md -> Chunking, for why
    these defaults and why the short-circuit.)"""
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

    # Delete-before-upsert, not upsert alone: per-index IDs overwrite chunks
    # 0..n-1, so an edit that *shrinks* the chunk count would leave the tail
    # behind as orphans. (ARCHITECTURE.md -> Vector IDs and idempotency.)
    vector_db.delete(filter={"ticket_id": ticket_id})

    for i, chunk in enumerate(chunks):
        embedding = get_embedding(chunk)
        vector_db.upsert(
            id=_vector_id(ticket_id, i),
            vector=embedding,
            # Each field earns its place — see ARCHITECTURE.md -> Metadata.
            # Note what is absent: no tenant names or contact details.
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
    # Same ticket_id both times — that's the whole point: the second call must
    # replace the first ticket's vectors, not sit alongside them.
    first = ingest_ticket(db, "t-1001", "leak under kitchen sink " * 250,
                          property_id="p-42", lease_id="l-17")
    second = ingest_ticket(db, "t-1001", "Leak under kitchen sink — fixed.",
                           property_id="p-42", lease_id="l-17")
    assert len(db.rows) == second == 1, "re-ingest left orphans or duplicates"
    print(f"first ingest: {first} chunks; after shorter re-ingest: "
          f"{len(db.rows)} row - no orphans, no duplicates")
