
CREATE TABLE IF NOT EXISTS customers (
    customer_id INTEGER PRIMARY KEY,
    account_name TEXT NOT NULL,
    segment TEXT NOT NULL,
    region TEXT NOT NULL,
    signup_date DATE NOT NULL,
    annual_contract_value DOUBLE PRECISION NOT NULL,
    email TEXT NOT NULL,
    tax_id TEXT NOT NULL,
    internal_ssn TEXT NOT NULL,
    credit_limit_notes TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    product_id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    unit_price DOUBLE PRECISION NOT NULL,
    gross_margin_pct DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    product_id INTEGER NOT NULL REFERENCES products(product_id),
    order_date DATE NOT NULL,
    order_month TEXT NOT NULL,
    region TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    gross_amount DOUBLE PRECISION NOT NULL,
    refund_amount DOUBLE PRECISION NOT NULL,
    net_amount DOUBLE PRECISION NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_metrics (
    metric_id INTEGER PRIMARY KEY,
    metric_date DATE NOT NULL,
    metric_month TEXT NOT NULL,
    region TEXT NOT NULL,
    total_revenue DOUBLE PRECISION NOT NULL,
    refund_total DOUBLE PRECISION NOT NULL,
    refund_rate_pct DOUBLE PRECISION NOT NULL,
    active_accounts INTEGER NOT NULL,
    churned_accounts INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    created_month TEXT NOT NULL,
    region TEXT NOT NULL,
    severity TEXT NOT NULL,
    category TEXT NOT NULL,
    resolution_hours DOUBLE PRECISION NOT NULL,
    csat_score DOUBLE PRECISION NOT NULL
);

INSERT INTO customers VALUES
(1, 'Acme Manufacturing', 'Enterprise', 'North', '2025-01-12', 120000.0, 'ops@acme.example', 'TAX-901', '000-11-0001', 'Approved 90-day net'),
(2, 'Vanguard Logistics', 'Enterprise', 'West', '2025-02-04', 185000.0, 'fin@vanguard.example', 'TAX-902', '000-11-0002', 'Watchlist: Q4 dispute'),
(3, 'Horizon Retail Group', 'Mid-Market', 'South', '2025-03-19', 64000.0, 'it@horizon.example', 'TAX-903', '000-11-0003', 'Standard terms'),
(4, 'Nova Health Systems', 'Enterprise', 'East', '2025-04-08', 210000.0, 'data@novahealth.example', 'TAX-904', '000-11-0004', 'HIPAA BAA signed'),
(5, 'Kaveri AgriTech', 'Mid-Market', 'South', '2025-05-21', 52000.0, 'admin@kaveri.example', 'TAX-905', '000-11-0005', 'Standard terms'),
(6, 'Meridian FinServ', 'Enterprise', 'West', '2025-06-02', 240000.0, 'sec@meridian.example', 'TAX-906', '000-11-0006', 'Executive sponsor'),
(7, 'Solstice Energy', 'SMB', 'North', '2025-07-15', 28000.0, 'billing@solstice.example', 'TAX-907', '000-11-0007', 'Auto-pay enabled'),
(8, 'BluePeak Media', 'Mid-Market', 'East', '2025-08-11', 72000.0, 'tech@bluepeak.example', 'TAX-908', '000-11-0008', 'Standard terms')
ON CONFLICT (customer_id) DO NOTHING;

INSERT INTO products VALUES
(1, 'ENT-CORE', 'Enterprise Data Platform', 'Platform', 12000.0, 82.0),
(2, 'AI-COPILOT', 'AI Insights Add-On', 'AI Module', 4500.0, 88.0),
(3, 'PIPE-SYNC', 'Realtime ETL Connector', 'Integration', 3000.0, 76.0),
(4, 'GOV-AUDIT', 'Compliance & Audit Pack', 'Security', 6000.0, 85.0)
ON CONFLICT (product_id) DO NOTHING;

INSERT INTO orders VALUES
(101, 1, 1, '2026-06-10', '2026-06', 'North', 4, 48000.0, 0.0, 48000.0, 'completed'),
(102, 2, 1, '2026-06-14', '2026-06', 'West', 5, 60000.0, 1000.0, 59000.0, 'completed'),
(103, 3, 2, '2026-06-20', '2026-06', 'South', 6, 27000.0, 0.0, 27000.0, 'completed'),
(104, 4, 1, '2026-07-05', '2026-07', 'East', 6, 72000.0, 0.0, 72000.0, 'completed'),
(105, 6, 4, '2026-07-18', '2026-07', 'West', 8, 48000.0, 0.0, 48000.0, 'completed'),
(106, 5, 3, '2026-07-24', '2026-07', 'South', 7, 21000.0, 500.0, 20500.0, 'completed'),
(107, 1, 2, '2026-08-09', '2026-08', 'North', 9, 40500.0, 0.0, 40500.0, 'completed'),
(108, 2, 4, '2026-08-15', '2026-08', 'West', 9, 54000.0, 1200.0, 52800.0, 'completed'),
(109, 8, 1, '2026-08-22', '2026-08', 'East', 4, 48000.0, 0.0, 48000.0, 'completed'),
(110, 4, 2, '2026-09-07', '2026-09', 'East', 12, 54000.0, 0.0, 54000.0, 'completed'),
(111, 6, 1, '2026-09-14', '2026-09', 'West', 5, 60000.0, 1500.0, 58500.0, 'completed'),
(112, 3, 3, '2026-09-25', '2026-09', 'South', 10, 30000.0, 0.0, 30000.0, 'completed'),
(113, 2, 1, '2026-10-08', '2026-10', 'West', 5, 60000.0, 34000.0, 26000.0, 'partial_refund'),
(114, 6, 2, '2026-10-16', '2026-10', 'West', 10, 45000.0, 22500.0, 22500.0, 'partial_refund'),
(115, 1, 4, '2026-10-21', '2026-10', 'North', 8, 48000.0, 0.0, 48000.0, 'completed'),
(116, 4, 1, '2026-11-04', '2026-11', 'East', 6, 72000.0, 500.0, 71500.0, 'completed'),
(117, 6, 1, '2026-11-11', '2026-11', 'West', 6, 72000.0, 1800.0, 70200.0, 'completed'),
(118, 5, 2, '2026-11-18', '2026-11', 'South', 8, 36000.0, 0.0, 36000.0, 'completed')
ON CONFLICT (order_id) DO NOTHING;

INSERT INTO daily_metrics VALUES
(1, '2026-06-30', '2026-06', 'All', 134000.0, 1000.0, 0.75, 142, 2),
(2, '2026-07-31', '2026-07', 'All', 140500.0, 500.0, 0.36, 148, 1),
(3, '2026-08-31', '2026-08', 'All', 141300.0, 1200.0, 0.85, 155, 2),
(4, '2026-09-30', '2026-09', 'All', 142500.0, 1500.0, 1.05, 161, 2),
(5, '2026-10-31', '2026-10', 'All', 96500.0, 56500.0, 36.93, 159, 6),
(6, '2026-11-30', '2026-11', 'All', 177700.0, 2300.0, 1.28, 170, 1),
(7, '2026-05-31', '2026-05', 'All', 129000.0, 900.0, 0.70, 136, 2),
(8, '2026-04-30', '2026-04', 'All', 125500.0, 800.0, 0.64, 131, 1)
ON CONFLICT (metric_id) DO NOTHING;

INSERT INTO support_tickets VALUES
(1, 1, '2026-08', 'North', 'low', 'How-To', 4.5, 4.8),
(2, 3, '2026-09', 'South', 'medium', 'Connector', 11.0, 4.4),
(3, 2, '2026-10', 'West', 'critical', 'Billing Overcharge', 38.5, 2.1),
(4, 6, '2026-10', 'West', 'critical', 'Billing Overcharge', 42.0, 1.9),
(5, 4, '2026-11', 'East', 'low', 'Permissions', 5.0, 4.9),
(6, 5, '2026-11', 'South', 'medium', 'API Limit', 9.5, 4.5)
ON CONFLICT (ticket_id) DO NOTHING;
