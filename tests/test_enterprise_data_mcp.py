from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, List, Tuple
from unittest.mock import MagicMock, patch

import httpx

from enterprise_data_mcp.audit import AuditLogger
from enterprise_data_mcp.db import PostgresBackend, SQLiteBackend
from enterprise_data_mcp.llm import EnterpriseLLMClient
from enterprise_data_mcp.models import AccessRole
from enterprise_data_mcp.security import get_policy_for_role
from enterprise_data_mcp.server import EnterpriseDataMCPServer
from enterprise_data_mcp.tools import EnterpriseDataToolSuite
from enterprise_data_mcp.workflow import EnterpriseDataAgent


def _build_test_server(tmp_path: Path) -> EnterpriseDataMCPServer:
    backend = SQLiteBackend(db_path=tmp_path / "test_enterprise.db", seed_demo=True)
    audit = AuditLogger(log_path=tmp_path / "audit.jsonl")
    agent = EnterpriseDataAgent(backend=backend, audit_logger=audit)
    return EnterpriseDataMCPServer(agent=agent)


def test_schema_discovery_and_rbac_filtering(tmp_path: Path) -> None:
    server = _build_test_server(tmp_path)

    analyst_schema = server.call_tool("discover_schema", {"role": "analyst"})
    assert analyst_schema["status"] == "ok"
    table_names = {t["table_name"] for t in analyst_schema["tables"]}
    assert {"customers", "products", "orders", "daily_metrics", "support_tickets"}.issubset(table_names)

    cust = next(t for t in analyst_schema["tables"] if t["table_name"] == "customers")
    sensitive = {c["name"] for c in cust["columns"] if c["is_sensitive_blocked"]}
    assert {"email", "tax_id", "internal_ssn", "credit_limit_notes"}.issubset(sensitive)

    finance_schema = server.call_tool("discover_schema", {"role": "finance_viewer"})
    assert "support_tickets" in finance_schema["blocked_tables_omitted"]


def test_structured_retrieval_and_parameterized_sql(tmp_path: Path) -> None:
    server = _build_test_server(tmp_path)

    res = server.call_tool(
        "retrieve_structured_data",
        {
            "table": "orders",
            "columns": ["order_id", "order_month", "region", "net_amount"],
            "filters": [{"column": "region", "operator": "eq", "value": "West"}],
            "order_by": "net_amount",
            "limit": 10,
            "role": "analyst",
        },
    )
    assert res["status"] == "ok"
    assert res["row_count"] > 0
    assert all(r["region"] == "West" for r in res["rows"])

    sql_res = server.call_tool(
        "run_parameterized_sql",
        {
            "sql": "SELECT region, SUM(net_amount) AS net_rev FROM orders WHERE order_month = %s GROUP BY region",
            "params": ["2026-10"],
            "role": "analyst",
        },
    )
    assert sql_res["status"] == "ok"
    assert sql_res["row_count"] >= 2


def test_sql_injection_dml_and_sensitive_column_blocked_and_audited(tmp_path: Path) -> None:
    server = _build_test_server(tmp_path)

    dml = server.call_tool("run_parameterized_sql", {"sql": "DELETE FROM orders WHERE order_id = 101"})
    assert dml["status"] == "error"
    assert dml["error_code"] == "READ_ONLY_VIOLATION"

    multi = server.call_tool("run_parameterized_sql", {"sql": "SELECT * FROM orders; DROP TABLE orders"})
    assert multi["status"] == "error"
    assert multi["error_code"] == "MULTI_STATEMENT_FORBIDDEN"

    comments = server.call_tool("run_parameterized_sql", {"sql": "SELECT * FROM orders -- bypass"})
    assert comments["status"] == "error"
    assert comments["error_code"] == "SQL_COMMENTS_FORBIDDEN"

    pii = server.call_tool("run_parameterized_sql", {"sql": "SELECT account_name, internal_ssn FROM customers"})
    assert pii["status"] == "error"
    assert pii["error_code"] == "SENSITIVE_COLUMN_DENIED"

    denied_table = server.call_tool(
        "run_parameterized_sql",
        {"sql": "SELECT * FROM support_tickets", "role": "finance_viewer"},
    )
    assert denied_table["status"] == "error"
    assert denied_table["error_code"] == "TABLE_ACCESS_DENIED"

    audit_summary = server.read_resource("db://audit/summary")
    assert audit_summary["denied_events"] == 5
    audit_file = tmp_path / "audit.jsonl"
    assert audit_file.exists()
    assert len(audit_file.read_text(encoding="utf-8").splitlines()) == 5


def test_business_summarization_and_anomaly_detection(tmp_path: Path) -> None:
    server = _build_test_server(tmp_path)

    summary = server.call_tool(
        "summarize_business_data",
        {
            "table": "orders",
            "group_by": "region",
            "metric_columns": ["net_amount", "refund_amount"],
            "role": "analyst",
        },
    )
    assert summary["status"] == "ok"
    assert summary["total_rows_matched"] == 18
    assert summary["overall_totals"]["refund_amount"] > 0

    anom = server.call_tool(
        "detect_data_anomalies",
        {
            "table": "daily_metrics",
            "metric_column": "refund_total",
            "dimension_column": "metric_month",
            "z_threshold": 1.8,
        },
    )
    assert anom["status"] == "ok"
    assert anom["anomalies_found"] >= 1
    assert anom["findings"][0]["dimension_value"] == "2026-10"
    assert anom["findings"][0]["direction"] == "spike"
    assert anom["findings"][0]["severity"] == "high"


def test_nl_to_sql_business_question_with_llm_and_deterministic_fallback(tmp_path: Path) -> None:
    server = _build_test_server(tmp_path)

    offline_report = server.call_tool(
        "answer_business_question",
        {"question": "Are there any anomalies in monthly refund rate or total refunds?", "role": "analyst"},
    )
    assert offline_report["status"] == "ok"
    assert offline_report["used_llm"] is False
    assert offline_report["row_count"] == 8
    assert len(offline_report["anomalies"]) >= 1
    assert "2026-10" in offline_report["executive_summary"]

    def mock_llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode("utf-8"))
        user_msg = body["messages"][-1]["content"]
        if "Question:" in user_msg and "Schema:" in user_msg:
            content = json.dumps(
                {
                    "intent": "west_region_orders",
                    "target_tables": ["orders"],
                    "sql": "SELECT order_month, region, SUM(net_amount) AS net_rev FROM orders WHERE region = %s GROUP BY order_month, region ORDER BY order_month ASC",
                    "params": ["West"],
                    "metric_column": "net_rev",
                    "dimension_column": "order_month",
                    "reasoning": "Parameterized query for West region monthly net revenue.",
                }
            )
        else:
            content = json.dumps(
                {
                    "executive_summary": "West region net revenue dropped sharply in 2026-10 due to partial refunds.",
                    "key_insights": ["West region dipped to 48,500 in 2026-10 before rebounding in 2026-11."],
                    "recommended_followups": ["Inspect West support tickets in 2026-10."],
                }
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": content}}]},
        )

    backend = SQLiteBackend(db_path=tmp_path / "llm_test.db", seed_demo=True)
    audit = AuditLogger(log_path=tmp_path / "llm_audit.jsonl")
    llm = EnterpriseLLMClient(api_key="test-key", http_transport=httpx.MockTransport(mock_llm_handler))
    agent = EnterpriseDataAgent(backend=backend, audit_logger=audit, llm_client=llm)

    llm_report = agent.answer_business_question(question="Show West region monthly revenue trend", role="analyst")
    assert llm_report["status"] == "ok"
    assert llm_report["used_llm"] is True
    assert "West region net revenue" in llm_report["executive_summary"]


def test_mcp_protocol_jsonrpc_and_stdio(tmp_path: Path) -> None:
    server = _build_test_server(tmp_path)

    init = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init is not None
    assert init["result"]["serverInfo"]["name"] == "enterprise-data-mcp"

    tools = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools is not None
    names = {t["name"] for t in tools["result"]["tools"]}
    assert {
        "discover_schema",
        "retrieve_structured_data",
        "run_parameterized_sql",
        "summarize_business_data",
        "detect_data_anomalies",
        "answer_business_question",
    } == names

    resources = server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
    assert resources is not None
    assert len(resources["result"]["resources"]) == 3

    auth_fail = server.handle_http_request("POST", "/mcp", headers={}, body="{}", expected_token="secret")
    assert auth_fail[0] == 401


def test_postgres_backend_readonly_and_parameterized_queries(tmp_path: Path) -> None:
    executed: List[Tuple[str, Any]] = []

    class FakeCol:
        def __init__(self, name: str) -> None:
            self.name = name

    fake_cursor = MagicMock()
    fake_cursor.description = [FakeCol("region"), FakeCol("net_revenue")]
    fake_cursor.fetchmany.return_value = [("West", 120000.0)]

    def record_exec(sql: str, params: Any = None) -> None:
        executed.append((sql, params))

    fake_cursor.execute.side_effect = record_exec

    fake_conn = MagicMock()
    fake_conn.__enter__.return_value = fake_conn
    fake_conn.cursor.return_value.__enter__.return_value = fake_cursor

    pg = PostgresBackend("postgresql://enterprise_ro:pw@localhost:5432/enterprise_intelligence")
    with patch.object(pg, "_connect", return_value=fake_conn):
        suite = EnterpriseDataToolSuite(backend=pg, audit_logger=AuditLogger(tmp_path / "pg_audit.jsonl"))
        res = suite.run_parameterized_sql(
            sql="SELECT region, SUM(net_amount) AS net_revenue FROM orders WHERE region = %s GROUP BY region",
            params=["West"],
            role=AccessRole.ANALYST.value,
        )

    assert res["status"] == "ok"
    assert res["backend"] == "postgresql"
    assert res["rows"] == [{"region": "West", "net_revenue": 120000.0}]
    assert executed[0][0] == "SET TRANSACTION READ ONLY"
    assert "statement_timeout" in executed[1][0]
    assert executed[2][1] == ["West"]
    assert get_policy_for_role(AccessRole.ANALYST).statement_timeout_ms == 5000


def test_enterprise_cli_help_and_stdio_exit() -> None:
    import os
    import subprocess

    src_dir = str(Path(__file__).resolve().parent.parent / "src")
    env = dict(os.environ)
    env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    proc = subprocess.run(
        [sys.executable, "-m", "enterprise_data_mcp", "--help"],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 0
    assert "Enterprise Data Intelligence MCP Server" in proc.stdout
