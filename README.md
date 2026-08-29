# Lead Data Engineer Trial Task — Ivy (Fenwick AI)

*Tooling note: Claude Code was consulted while preparing this submission, and reviewed the repo with its skills when asked.*

## Contents

| File | Answers |
|---|---|
| `ARCHITECTURE.md` | Q1.1 — core data architecture, JSON-blob critique, mermaid diagram, the one piece deliberately not built yet |
| `ingest_ticket.py` | Q1.2 — chunk / embed / upsert function, with chunking + metadata reasoning in comments |
| `similar_tickets_query.sql` | Q1.3 — join of ranked vector-search results against unresolved tickets + 60-day lease expiry |
| `ingest_ticket_fixed.py` | Q2.1/Q2.2 — root-cause diagnosis and the corrected ingestion function |
| `MONITORING.md` | Q2.3 — checks to catch this class of bug automatically |
| `SLACK_UPDATE.md` | Q2.4 — founder-facing update |

## Running it

The embedding call and vector store client (`get_embedding`, `vector_db`)
are stubbed per the brief — swap in a real embedding provider (e.g. Azure
OpenAI or OpenAI) and a `pgvector`-backed client to run end to end:

```bash
pip install psycopg2-binary pgvector
```

```python
from ingest_ticket import ingest_ticket

ingest_ticket(vector_db, ticket_id="t-1001", text="Leak under kitchen sink...",
              property_id="p-42", lease_id="l-7", resolved=False)
```

`similar_tickets_query.sql` assumes `maintenance_tickets` and `leases`
tables exist per the schema in `ARCHITECTURE.md`, and that the application
layer has already run a vector similarity search and materialized its
ranked results into the `ranked_matches` CTE (shown here as static
`VALUES` for a runnable example).
