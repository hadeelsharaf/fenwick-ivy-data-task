-- Finds semantically similar, unresolved maintenance tickets at properties
-- whose lease expires in the next 60 days.
--
-- Assumes the application layer already ran the vector similarity search
-- and hands in a ranked list of ticket_ids (best match first). That list
-- is materialized here as `ranked_matches` for a self-contained example —
-- in practice this is a temp table or a parameterized VALUES list built
-- from the vector store's response.
--
-- Join notes:
--   * Ingestion stores lease_id on each ticket for exactly this join, so
--     it's used whenever it's known; property-level matching is only the
--     fallback for tickets that never mapped to a single lease.
--   * DISTINCT ON collapses the fan-out that fallback can cause when one
--     property has several leases ending inside the window — without it,
--     one ticket surfaces once per matching lease.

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
