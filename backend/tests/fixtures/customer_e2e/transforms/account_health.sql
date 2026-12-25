WITH ticket_rollup AS (
    SELECT
        account_id,
        COUNT(*) AS ticket_count,
        SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_ticket_count,
        SUM(CASE WHEN severity IN ('high', 'critical') AND status = 'open' THEN 1 ELSE 0 END) AS severe_open_ticket_count
    FROM tickets
    GROUP BY account_id
),
usage_rollup AS (
    SELECT
        account_id,
        SUM(event_count) AS monthly_events,
        SUM(active_users) AS monthly_active_users
    FROM product_usage
    GROUP BY account_id
),
opportunity_rollup AS (
    SELECT
        account_id,
        SUM(CASE WHEN stage IN ('Proposal', 'Negotiation') THEN amount ELSE 0 END) AS late_stage_pipeline
    FROM opportunities
    GROUP BY account_id
),
invoice_rollup AS (
    SELECT
        account_id,
        SUM(CASE WHEN invoice_status = 'overdue' THEN invoice_amount ELSE 0 END) AS overdue_invoice_amount
    FROM invoices
    GROUP BY account_id
)
SELECT
    accounts.account_id,
    accounts.account_name,
    accounts.industry,
    accounts.region,
    accounts.owner_id,
    COALESCE(ticket_rollup.open_ticket_count, 0) AS open_ticket_count,
    COALESCE(ticket_rollup.severe_open_ticket_count, 0) AS severe_open_ticket_count,
    COALESCE(usage_rollup.monthly_active_users, 0) AS monthly_active_users,
    COALESCE(opportunity_rollup.late_stage_pipeline, 0) AS late_stage_pipeline,
    COALESCE(invoice_rollup.overdue_invoice_amount, 0) AS overdue_invoice_amount
FROM accounts
LEFT JOIN ticket_rollup ON ticket_rollup.account_id = accounts.account_id
LEFT JOIN usage_rollup ON usage_rollup.account_id = accounts.account_id
LEFT JOIN opportunity_rollup ON opportunity_rollup.account_id = accounts.account_id
LEFT JOIN invoice_rollup ON invoice_rollup.account_id = accounts.account_id;
