**Ivy retrieval fix — what broke, what changed**

- **What broke:** Ivy was surfacing maintenance issues that were already resolved, and showing duplicate entries for the same ticket after re-ingestion.
- **Root cause:** the ingestion function generated a random ID on every call (so an edit or retry created a brand-new vector instead of updating the old one), and ticket status was never recorded in the vector store at all — resolved tickets had no way to disappear from results.
- **What changed:** IDs are now deterministic (hashed from ticket_id), so re-ingesting a ticket overwrites its existing entry instead of duplicating it. Every vector now carries a `resolved` flag that retrieval filters on.
- **What to watch:** I've added a daily duplicate-rate check and a stale-hit check comparing the vector store against the source-of-truth ticket table — I'll get pinged if either fires, so this shouldn't reach a client again before I catch it.
- **One-off cleanup:** the fix stops new duplicates, but entries created before it — the duplicated and already-resolved ones — are still in the store. I'm running a one-off backfill to clear them; until that finishes, the occasional stale or duplicate result can still appear.
- **Follow-up:** adding a CI test that ingests the same ticket twice and checks for exactly one vector, so this exact bug can't quietly come back as the ingestion code evolves.
