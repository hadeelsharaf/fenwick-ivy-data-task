-- Finds semantically similar, unresolved maintenance tickets at properties
-- whose lease expires in the next 60 days.
--
-- Assumes the application layer already ran the vector similarity search
-- and hands in a ranked list of ticket_ids (best match first). That list
-- is materialized here as `ranked_matches` for a self-contained example —
-- in practice this is a temp table or a parameterized VALUES list built
-- from the vector store's response.

WITH ranked_matches (ticket_id, rank) AS (
    VALUES
        ('t-1001', 1),
        ('t-1042', 2),
        ('t-0987', 3)
        -- ... populated from the vector search results
)

SELECT
    t.ticket_id,
    t.property_id,
    t.text,
    t.resolved,
    l.lease_end_date,
    r.rank
FROM ranked_matches r
JOIN maintenance_tickets t ON t.ticket_id = r.ticket_id
JOIN leases l              ON l.property_id = t.property_id
WHERE t.resolved = false
  AND l.lease_end_date BETWEEN CURRENT_DATE AND CURRENT_DATE + INTERVAL '60 days'
ORDER BY r.rank;
