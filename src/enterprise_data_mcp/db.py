from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Tuple, Union

from enterprise_data_mcp.models import AccessPolicy, ColumnInfo, ForeignKeyInfo, TableSchema

TABLE_DESCRIPTIONS: Dict[str, str] = {
    "customers": "Enterprise B2B customer accounts, regions, segments, and restricted PII fields.",
    "products": "SaaS & enterprise product catalog with unit prices and margins.",
    "orders": "Customer orders, revenue, refunds, regions, and fulfillment statuses.",
    "daily_metrics": "Monthly/daily KPI rollups including net revenue, refund rate, and churn.",
    "support_tickets": "Customer support tickets, severity, resolution SLA hours, and CSAT scores.",
}

ENTERPRISE_DDL_SQLITE: str = """
CREATE TABLE IF NOT EXISTS customers (
    customer_id INTEGER PRIMARY KEY,
    account_name TEXT NOT NULL,
    segment TEXT NOT NULL,
    region TEXT NOT NULL,
    signup_date TEXT NOT NULL,
    annual_contract_value REAL NOT NULL,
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
    unit_price REAL NOT NULL,
    gross_margin_pct REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    order_date TEXT NOT NULL,
    order_month TEXT NOT NULL,
    region TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    gross_amount REAL NOT NULL,
    refund_amount REAL NOT NULL,
    net_amount REAL NOT NULL,
    status TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE IF NOT EXISTS daily_metrics (
    metric_id INTEGER PRIMARY KEY,
    metric_date TEXT NOT NULL,
    metric_month TEXT NOT NULL,
    region TEXT NOT NULL,
    total_revenue REAL NOT NULL,
    refund_total REAL NOT NULL,
    refund_rate_pct REAL NOT NULL,
    active_accounts INTEGER NOT NULL,
    churned_accounts INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    created_month TEXT NOT NULL,
    region TEXT NOT NULL,
    severity TEXT NOT NULL,
    category TEXT NOT NULL,
    resolution_hours REAL NOT NULL,
    csat_score REAL NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);
"""


def seed_enterprise_sqlite(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM customers")
    if cur.fetchone()[0] > 0:
        return

    customers = [
        (1, "Acme Manufacturing", "Enterprise", "North", "2025-01-12", 120000.0, "ops@acme.example", "TAX-901", "000-11-0001", "Approved 90-day net"),
        (2, "Vanguard Logistics", "Enterprise", "West", "2025-02-04", 185000.0, "fin@vanguard.example", "TAX-902", "000-11-0002", "Watchlist: Q4 dispute"),
        (3, "Horizon Retail Group", "Mid-Market", "South", "2025-03-19", 64000.0, "it@horizon.example", "TAX-903", "000-11-0003", "Standard terms"),
        (4, "Nova Health Systems", "Enterprise", "East", "2025-04-08", 210000.0, "data@novahealth.example", "TAX-904", "000-11-0004", "HIPAA BAA signed"),
        (5, "Kaveri AgriTech", "Mid-Market", "South", "2025-05-21", 52000.0, "admin@kaveri.example", "TAX-905", "000-11-0005", "Standard terms"),
        (6, "Meridian FinServ", "Enterprise", "West", "2025-06-02", 240000.0, "sec@meridian.example", "TAX-906", "000-11-0006", "Executive sponsor"),
        (7, "Solstice Energy", "SMB", "North", "2025-07-15", 28000.0, "billing@solstice.example", "TAX-907", "000-11-0007", "Auto-pay enabled"),
        (8, "BluePeak Media", "Mid-Market", "East", "2025-08-11", 72000.0, "tech@bluepeak.example", "TAX-908", "000-11-0008", "Standard terms"),
    ]
    cur.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", customers)

    products = [
        (1, "ENT-CORE", "Enterprise Data Platform", "Platform", 12000.0, 82.0),
        (2, "AI-COPILOT", "AI Insights Add-On", "AI Module", 4500.0, 88.0),
        (3, "PIPE-SYNC", "Realtime ETL Connector", "Integration", 3000.0, 76.0),
        (4, "GOV-AUDIT", "Compliance & Audit Pack", "Security", 6000.0, 85.0),
    ]
    cur.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)", products)

    orders = [
        (101, 1, 1, "2026-06-10", "2026-06", "North", 4, 48000.0, 0.0, 48000.0, "completed"),
        (102, 2, 1, "2026-06-14", "2026-06", "West", 5, 60000.0, 1000.0, 59000.0, "completed"),
        (103, 3, 2, "2026-06-20", "2026-06", "South", 6, 27000.0, 0.0, 27000.0, "completed"),
        (104, 4, 1, "2026-07-05", "2026-07", "East", 6, 72000.0, 0.0, 72000.0, "completed"),
        (105, 6, 4, "2026-07-18", "2026-07", "West", 8, 48000.0, 0.0, 48000.0, "completed"),
        (106, 5, 3, "2026-07-24", "2026-07", "South", 7, 21000.0, 500.0, 20500.0, "completed"),
        (107, 1, 2, "2026-08-09", "2026-08", "North", 9, 40500.0, 0.0, 40500.0, "completed"),
        (108, 2, 4, "2026-08-15", "2026-08", "West", 9, 54000.0, 1200.0, 52800.0, "completed"),
        (109, 8, 1, "2026-08-22", "2026-08", "East", 4, 48000.0, 0.0, 48000.0, "completed"),
        (110, 4, 2, "2026-09-07", "2026-09", "East", 12, 54000.0, 0.0, 54000.0, "completed"),
        (111, 6, 1, "2026-09-14", "2026-09", "West", 5, 60000.0, 1500.0, 58500.0, "completed"),
        (112, 3, 3, "2026-09-25", "2026-09", "South", 10, 30000.0, 0.0, 30000.0, "completed"),
        # Intentional 2026-10 West refund & billing anomaly
        (113, 2, 1, "2026-10-08", "2026-10", "West", 5, 60000.0, 34000.0, 26000.0, "partial_refund"),
        (114, 6, 2, "2026-10-16", "2026-10", "West", 10, 45000.0, 22500.0, 22500.0, "partial_refund"),
        (115, 1, 4, "2026-10-21", "2026-10", "North", 8, 48000.0, 0.0, 48000.0, "completed"),
        (116, 4, 1, "2026-11-04", "2026-11", "East", 6, 72000.0, 500.0, 71500.0, "completed"),
        (117, 6, 1, "2026-11-11", "2026-11", "West", 6, 72000.0, 1800.0, 70200.0, "completed"),
        (118, 5, 2, "2026-11-18", "2026-11", "South", 8, 36000.0, 0.0, 36000.0, "completed"),
    ]
    cur.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", orders)

    # 8 monthly/regional rollup points with a clear 2026-10 spike in refund_total & drop in net revenue
    daily_metrics = [
        (1, "2026-06-30", "2026-06", "All", 134000.0, 1000.0, 0.75, 142, 2),
        (2, "2026-07-31", "2026-07", "All", 140500.0, 500.0, 0.36, 148, 1),
        (3, "2026-08-31", "2026-08", "All", 141300.0, 1200.0, 0.85, 155, 2),
        (4, "2026-09-30", "2026-09", "All", 142500.0, 1500.0, 1.05, 161, 2),
        (5, "2026-10-31", "2026-10", "All", 96500.0, 56500.0, 36.93, 159, 6),
        (6, "2026-11-30", "2026-11", "All", 177700.0, 2300.0, 1.28, 170, 1),
        (7, "2026-05-31", "2026-05", "All", 129000.0, 900.0, 0.70, 136, 2),
        (8, "2026-04-30", "2026-04", "All", 125500.0, 800.0, 0.64, 131, 1),
    ]
    cur.executemany("INSERT INTO daily_metrics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", daily_metrics)

    support_tickets = [
        (1, 1, "2026-08", "North", "low", "How-To", 4.5, 4.8),
        (2, 3, "2026-09", "South", "medium", "Connector", 11.0, 4.4),
        (3, 2, "2026-10", "West", "critical", "Billing Overcharge", 38.5, 2.1),
        (4, 6, "2026-10", "West", "critical", "Billing Overcharge", 42.0, 1.9),
        (5, 4, "2026-11", "East", "low", "Permissions", 5.0, 4.9),
        (6, 5, "2026-11", "South", "medium", "API Limit", 9.5, 4.5),
    ]
    cur.executemany("INSERT INTO support_tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?)", support_tickets)
    conn.commit()


class DatabaseBackend(Protocol):
    backend_name: str

    def discover_tables(self, policy: AccessPolicy) -> Tuple[List[TableSchema], List[str]]: ...

    def execute_readonly_query(
        self,
        sql: str,
        params: Union[List[Any], Dict[str, Any]],
        policy: AccessPolicy,
    ) -> Tuple[List[str], List[Dict[str, Any]]]: ...


class SQLiteBackend:
    backend_name = "sqlite"

    def __init__(self, db_path: Optional[Union[str, Path]] = None, seed_demo: bool = True) -> None:
        self.db_path = str(db_path or Path("./out/enterprise_demo.db"))
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(ENTERPRISE_DDL_SQLITE)
        if seed_demo:
            seed_enterprise_sqlite(self._conn)

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _adapt_sql_and_params(
        sql: str,
        params: Union[List[Any], Dict[str, Any]],
    ) -> Tuple[str, Union[List[Any], Dict[str, Any]]]:
        if isinstance(params, dict):
            adapted = re.sub(r"%\(([A-Za-z_][A-Za-z0-9_]*)\)s", r":\1", sql)
            return adapted, params
        adapted = sql.replace("%s", "?")
        return adapted, list(params)

    def discover_tables(self, policy: AccessPolicy) -> Tuple[List[TableSchema], List[str]]:
        cur = self._conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        all_tables = [r[0] for r in cur.fetchall()]
        allowed_set = {t.lower() for t in policy.allowed_tables}
        blocked_set = {c.lower() for c in policy.blocked_columns}

        discovered: List[TableSchema] = []
        omitted: List[str] = []

        for tbl in all_tables:
            if tbl.lower() not in allowed_set:
                omitted.append(tbl)
                continue

            cur.execute(f'SELECT COUNT(*) FROM "{tbl}"')
            row_count = int(cur.fetchone()[0])

            cur.execute(f'PRAGMA table_info("{tbl}")')
            cols: List[ColumnInfo] = []
            for col_row in cur.fetchall():
                c_name = str(col_row[1])
                cols.append(
                    ColumnInfo(
                        name=c_name,
                        data_type=str(col_row[2]),
                        nullable=not bool(col_row[3]),
                        is_primary_key=bool(col_row[5]),
                        is_sensitive_blocked=(c_name.lower() in blocked_set),
                    )
                )

            cur.execute(f'PRAGMA foreign_key_list("{tbl}")')
            fks: List[ForeignKeyInfo] = [
                ForeignKeyInfo(
                    column=str(fk[3]),
                    references_table=str(fk[2]),
                    references_column=str(fk[4]),
                )
                for fk in cur.fetchall()
            ]

            discovered.append(
                TableSchema(
                    table_name=tbl,
                    row_count=row_count,
                    description=TABLE_DESCRIPTIONS.get(tbl, ""),
                    columns=cols,
                    foreign_keys=fks,
                )
            )
        return discovered, omitted

    def execute_readonly_query(
        self,
        sql: str,
        params: Union[List[Any], Dict[str, Any]],
        policy: AccessPolicy,
    ) -> Tuple[List[str], List[Dict[str, Any]]]:
        adapted_sql, adapted_params = self._adapt_sql_and_params(sql, params)
        cur = self._conn.cursor()
        cur.execute("PRAGMA query_only = ON")
        try:
            cur.execute(adapted_sql, adapted_params)
            col_names = [d[0] for d in (cur.description or [])]
            fetched = cur.fetchmany(policy.max_rows)
            rows = [{col: row[idx] for idx, col in enumerate(col_names)} for row in fetched]
            return col_names, rows
        finally:
            cur.execute("PRAGMA query_only = OFF")


class PostgresBackend:
    backend_name = "postgresql"

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def _connect(self) -> Any:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL backend requires `psycopg` (`pip install 'psycopg[binary]>=3.2.0'`)."
            ) from exc
        return psycopg.connect(self.dsn)

    def discover_tables(self, policy: AccessPolicy) -> Tuple[List[TableSchema], List[str]]:
        allowed_set = {t.lower() for t in policy.allowed_tables}
        blocked_set = {c.lower() for c in policy.blocked_columns}

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                    ORDER BY table_name
                    """
                )
                all_tables = [r[0] for r in cur.fetchall()]

                discovered: List[TableSchema] = []
                omitted: List[str] = []

                for tbl in all_tables:
                    if tbl.lower() not in allowed_set:
                        omitted.append(tbl)
                        continue

                    cur.execute(f'SELECT COUNT(*) FROM "{tbl}"')
                    row_count = int(cur.fetchone()[0])

                    cur.execute(
                        """
                        SELECT c.column_name, c.data_type, c.is_nullable = 'YES',
                               EXISTS (
                                   SELECT 1
                                   FROM information_schema.table_constraints tc
                                   JOIN information_schema.key_column_usage kcu
                                     ON tc.constraint_name = kcu.constraint_name
                                    AND tc.table_schema = kcu.table_schema
                                   WHERE tc.table_schema = 'public'
                                     AND tc.table_name = c.table_name
                                     AND tc.constraint_type = 'PRIMARY KEY'
                                     AND kcu.column_name = c.column_name
                               ) AS is_pk
                        FROM information_schema.columns c
                        WHERE c.table_schema = 'public' AND c.table_name = %s
                        ORDER BY c.ordinal_position
                        """,
                        (tbl,),
                    )
                    cols = [
                        ColumnInfo(
                            name=str(r[0]),
                            data_type=str(r[1]),
                            nullable=bool(r[2]),
                            is_primary_key=bool(r[3]),
                            is_sensitive_blocked=(str(r[0]).lower() in blocked_set),
                        )
                        for r in cur.fetchall()
                    ]

                    cur.execute(
                        """
                        SELECT kcu.column_name, ccu.table_name, ccu.column_name
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.key_column_usage kcu
                          ON tc.constraint_name = kcu.constraint_name
                         AND tc.table_schema = kcu.table_schema
                        JOIN information_schema.constraint_column_usage ccu
                          ON tc.constraint_name = ccu.constraint_name
                         AND tc.table_schema = ccu.table_schema
                        WHERE tc.constraint_type = 'FOREIGN KEY'
                          AND tc.table_schema = 'public'
                          AND tc.table_name = %s
                        """,
                        (tbl,),
                    )
                    fks = [
                        ForeignKeyInfo(
                            column=str(fk[0]),
                            references_table=str(fk[1]),
                            references_column=str(fk[2]),
                        )
                        for fk in cur.fetchall()
                    ]

                    discovered.append(
                        TableSchema(
                            table_name=tbl,
                            row_count=row_count,
                            description=TABLE_DESCRIPTIONS.get(tbl, ""),
                            columns=cols,
                            foreign_keys=fks,
                        )
                    )
                return discovered, omitted

    def execute_readonly_query(
        self,
        sql: str,
        params: Union[List[Any], Dict[str, Any]],
        policy: AccessPolicy,
    ) -> Tuple[List[str], List[Dict[str, Any]]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SET LOCAL statement_timeout = %s", (int(policy.statement_timeout_ms),))
                cur.execute(sql, params)
                col_names = [d.name for d in (cur.description or [])]
                fetched = cur.fetchmany(policy.max_rows)
                rows = [{col: row[idx] for idx, col in enumerate(col_names)} for row in fetched]
                return col_names, rows


def create_default_backend(dsn: Optional[str] = None) -> DatabaseBackend:
    effective_dsn = (dsn or os.environ.get("DATABASE_URL", "")).strip()
    if effective_dsn.startswith(("postgresql://", "postgres://")):
        return PostgresBackend(effective_dsn)
    sqlite_path = os.environ.get("ENTERPRISE_SQLITE_PATH", "./out/enterprise_demo.db")
    return SQLiteBackend(db_path=sqlite_path, seed_demo=True)
