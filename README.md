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

`python ingest_ticket.py` runs a self-contained demo (in-memory vector store,
fake embeddings — swap in a real embedding provider and a `pgvector`-backed
client for production). Schema DDL for the SQL query lives in `ARCHITECTURE.md`.
