# ID scheme: the ID must be a pure function of the ticket's identity so re-ingest overwrites, not duplicates.
# Search path: asked what property the ID needs (idempotency, not uniqueness/ordering) -> ruled out random uuid4/uuid7 -> natural-key hash (uuid5 would also do).
"""
Q2 — Fixing the retrieval quality regression.

Original code:

    def ingest_ticket(ticket_id, text, property_id):
        embedding = get_embedding(text)
        vector_db.upsert(id=str(uuid4()), vector=embedding,
                          metadata={"property_id": property_id, "text": text})

Root causes
-----------
1. Duplicates: `id=str(uuid4())` mints a brand-new random ID on every call.
   Re-ingesting the same ticket — an edit, a status change, a retry after
   a timeout — writes a second vector next to the first instead of
   replacing it. Nothing in the system ever points ticket_id -> vector_id,
   so there's no way to know two rows are "the same ticket."

2. Stale results: the metadata carries no status field at all. Once a
   ticket is embedded, nothing in the vector store ever reflects that it
   got resolved later. Retrieval has no signal to filter on, so resolved
   tickets keep surfacing indefinitely — this isn't a retrieval-quality
   bug so much as a missing-data bug that looks like one.

Fix
---
- Deterministic ID (hash of ticket_id) makes upsert idempotent: the same
  ticket always overwrites the same row.
- `resolved` + `updated_at` in metadata give retrieval something to filter
  and monitoring something to check freshness against.
- A cheap `resolve_ticket()` path updates status without re-embedding —
  resolving a ticket shouldn't cost an embedding-API call.
"""

import hashlib
from datetime import datetime, timezone


def _vector_id(ticket_id: str) -> str:
    return hashlib.sha256(ticket_id.encode()).hexdigest()


def ingest_ticket(vector_db, ticket_id: str, text: str, property_id: str, resolved: bool = False) -> None:
    embedding = get_embedding(text)
    vector_db.upsert(
        id=_vector_id(ticket_id),              # was: str(uuid4()) — fixes duplicates
        vector=embedding,
        metadata={
            "ticket_id": ticket_id,
            "property_id": property_id,
            "text": text,
            "resolved": resolved,              # new — fixes stale results at query time
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
    )


def resolve_ticket(vector_db, ticket_id: str) -> None:
    """Mark a ticket resolved without paying for a re-embed — this is a
    metadata-only update, called from wherever the ticket's status
    actually changes in the source system."""
    vector_db.update_metadata(
        id=_vector_id(ticket_id),
        metadata={"resolved": True, "updated_at": datetime.now(timezone.utc).isoformat()},
    )


def get_embedding(text: str) -> list[float]:
    """Stub — replace with a real embedding call."""
    raise NotImplementedError


# Retrieval-side note: every query against vector_db must filter on
# metadata.resolved == False. The fix above makes that filter possible;
# it's on whoever owns the query path to actually apply it.
