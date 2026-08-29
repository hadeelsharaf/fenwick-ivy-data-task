# Monitoring — catching this class of bug automatically

> **Q2 deliverables map** — this file covers subpoint 3 (monitoring checks). The rest:
>
> 1. **Root causes** (stale results + duplicates) — diagnosed in the docstring of [`ingest_ticket_fixed.py`](ingest_ticket_fixed.py)
> 2. **Rewrite with comments** — the fixed code in the same file, [`ingest_ticket_fixed.py`](ingest_ticket_fixed.py); the Q1 ingester [`ingest_ticket.py`](ingest_ticket.py) builds the same fixes in from the start (plus chunking)
> 3. **Monitoring checks** — this file
> 4. **Slack-style update to the founders** — [`SLACK_UPDATE.md`](SLACK_UPDATE.md)

Both symptoms (duplicates, stale results) are silent by nature: nothing
throws an error, they just slowly degrade what agents see. So the checks
below are scheduled jobs, not exception handlers.

1. **Vector-duplication check** (daily)
   Compare `COUNT(*)` to `COUNT(DISTINCT (ticket_id, chunk_index))` in the
   vector store. The Q1 ingester legitimately writes several vectors per
   long ticket — one per chunk — so the invariant is one row per
   `(ticket_id, chunk_index)`, not one per ticket. Any ratio above 1.0
   means something is minting more than one vector per chunk — alert
   immediately, this should never happen with deterministic IDs. This
   check would have caught the original bug on day one.

2. **Stale-hit check** (daily)
   Sample N tickets marked `resolved = true` in the source-of-truth
   Postgres table and confirm their vector metadata agrees. Any mismatch
   means a resolution event didn't propagate — alert with the offending
   ticket_ids so it's a two-minute fix, not a client-reported ticket.

3. **Idempotency test** (CI, on every change to the ingestion path)
   Ingest the same synthetic ticket twice — once long (multi-chunk), then
   re-ingest it shorter — and assert exactly one row per
   `(ticket_id, chunk_index)` remains, with no orphaned higher-index
   chunks surviving the second ingest. Cheap, fast, and turns this
   regression class (duplicates *and* orphans) into something that fails
   a PR instead of shipping to production.

4. **Freshness lag** (daily)
   Track the gap between a ticket's `updated_at` in Postgres and its
   `updated_at` in vector metadata. A growing lag means re-ingestion is
   falling behind or silently failing somewhere in the pipeline.

## If scope grows beyond the regression fix

Maturing ticket tracking (ServiceNow-style) would add lifecycle fields — `reported_at`,
`resolved_at` (superseding the `resolved` boolean), and `duplicate_of` in Postgres — with every change to them logged as an audit trail.

- **Freshness lag (check #4) gets sharper:** `resolved_at` is a true event timestamp, so
  the check measures actual propagation latency (resolved in Postgres at 10:02 → vector
  store agrees by 10:07) and can alert on an explicit threshold, instead of watching a
  vague gap between two `updated_at` copies.
