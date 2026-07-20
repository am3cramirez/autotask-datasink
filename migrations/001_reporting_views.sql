-- Reporting views over the synced Autotask data.
-- Applied after entity tables are generated from the registry (see db.ensure_schema).
-- These are convenience views for the agent's run_report tool and ad-hoc SQL.

-- Open tickets grouped by company, with the company name resolved.
CREATE OR REPLACE VIEW report_open_tickets_by_company AS
SELECT
    c.id                         AS company_id,
    c.name                       AS company_name,
    count(*)                     AS open_tickets,
    min(t.create_date)           AS oldest_ticket_created,
    max(t.last_activity_date)    AS latest_activity
FROM tickets t
LEFT JOIN companies c ON c.id = t.company_id
WHERE t.completed_date IS NULL
GROUP BY c.id, c.name
ORDER BY open_tickets DESC;

-- Ticket aging buckets for still-open tickets.
CREATE OR REPLACE VIEW report_ticket_aging AS
SELECT
    CASE
        WHEN t.create_date > now() - interval '7 days'  THEN '0-7 days'
        WHEN t.create_date > now() - interval '30 days' THEN '8-30 days'
        WHEN t.create_date > now() - interval '90 days' THEN '31-90 days'
        ELSE '90+ days'
    END                          AS age_bucket,
    count(*)                     AS tickets
FROM tickets t
WHERE t.completed_date IS NULL
GROUP BY age_bucket
ORDER BY age_bucket;

-- Hours logged per resource (last 90 days), billable vs non-billable.
CREATE OR REPLACE VIEW report_resource_utilization AS
SELECT
    r.id                                         AS resource_id,
    r.first_name || ' ' || r.last_name           AS resource_name,
    round(sum(te.hours_worked)::numeric, 2)      AS hours_worked,
    round(sum(te.hours_to_bill)::numeric, 2)     AS hours_billable,
    count(*)                                     AS time_entries
FROM time_entries te
LEFT JOIN resources r ON r.id = te.resource_id
WHERE te.date_worked > now() - interval '90 days'
GROUP BY r.id, r.first_name, r.last_name
ORDER BY hours_worked DESC NULLS LAST;

-- Contract portfolio with days remaining.
CREATE OR REPLACE VIEW report_contract_summary AS
SELECT
    co.id                                            AS contract_id,
    co.contract_name,
    c.name                                           AS company_name,
    co.status,
    co.start_date,
    co.end_date,
    (co.end_date::date - now()::date)                AS days_remaining
FROM contracts co
LEFT JOIN companies c ON c.id = co.company_id
ORDER BY co.end_date NULLS LAST;

-- Per-company health snapshot: open tickets + recent hours + active CIs.
CREATE OR REPLACE VIEW report_customer_health AS
SELECT
    c.id                                             AS company_id,
    c.name                                           AS company_name,
    count(DISTINCT t.id) FILTER (WHERE t.completed_date IS NULL) AS open_tickets,
    count(DISTINCT ci.id) FILTER (WHERE ci.is_active) AS active_config_items,
    max(t.last_activity_date)                        AS last_ticket_activity
FROM companies c
LEFT JOIN tickets t              ON t.company_id = c.id
LEFT JOIN configuration_items ci ON ci.company_id = c.id
GROUP BY c.id, c.name
ORDER BY open_tickets DESC;
