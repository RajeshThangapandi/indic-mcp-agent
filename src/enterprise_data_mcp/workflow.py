from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from enterprise_data_mcp.audit import AuditLogger
from enterprise_data_mcp.db import DatabaseBackend, create_default_backend
from enterprise_data_mcp.llm import EnterpriseLLMClient
from enterprise_data_mcp.models import (
    AnomalyFinding,
    BusinessInsightReport,
    BusinessQuestionRequest,
    TableSchema,
)
from enterprise_data_mcp.tools import EnterpriseDataToolSuite


class EnterpriseDataAgent:
    def __init__(
        self,
        backend: Optional[DatabaseBackend] = None,
        audit_logger: Optional[AuditLogger] = None,
        llm_client: Optional[EnterpriseLLMClient] = None,
    ) -> None:
        self.backend = backend or create_default_backend()
        self.audit = audit_logger or AuditLogger()
        self.tools = EnterpriseDataToolSuite(backend=self.backend, audit_logger=self.audit)
        self.llm = llm_client or EnterpriseLLMClient()

    def answer_business_question(self, **raw_args: Any) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            req = BusinessQuestionRequest(**raw_args)
        except ValidationError as exc:
            return {
                "status": "error",
                "error_code": "VALIDATION_ERROR",
                "message": str(exc),
                "suggestion": "Provide a non-empty `question` and valid `role`.",
            }

        audit_ids: List[str] = []
        schema_res = self.tools.discover_schema(role=req.role.value)
        if schema_res.get("status") != "ok":
            return schema_res
        if schema_res.get("audit_event_id"):
            audit_ids.append(str(schema_res["audit_event_id"]))

        tables = [TableSchema(**t) for t in schema_res.get("tables", [])]

        used_llm = False
        plan = self.llm.plan_nl_to_sql(req.question, tables) if self.llm.is_configured() else None
        if plan is not None:
            used_llm = True
        else:
            plan = EnterpriseLLMClient.deterministic_nl_to_sql(req.question)

        sql_res = self.tools.run_parameterized_sql(
            sql=plan.sql,
            params=plan.params,
            limit=req.limit,
            role=req.role.value,
        )
        if sql_res.get("status") != "ok" and used_llm:
            plan = EnterpriseLLMClient.deterministic_nl_to_sql(req.question)
            used_llm = False
            sql_res = self.tools.run_parameterized_sql(
                sql=plan.sql,
                params=plan.params,
                limit=req.limit,
                role=req.role.value,
            )

        if sql_res.get("status") != "ok":
            return sql_res
        if sql_res.get("audit_event_id"):
            audit_ids.append(str(sql_res["audit_event_id"]))

        rows = sql_res.get("rows", [])
        columns = sql_res.get("columns", [])

        anomalies: List[AnomalyFinding] = []
        if req.include_anomalies and rows and plan.metric_column and plan.dimension_column:
            anom_res = self.tools.detect_data_anomalies(
                rows=rows,
                metric_column=plan.metric_column,
                dimension_column=plan.dimension_column,
                role=req.role.value,
            )
            if anom_res.get("status") == "ok":
                if anom_res.get("audit_event_id"):
                    audit_ids.append(str(anom_res["audit_event_id"]))
                anomalies = [AnomalyFinding(**f) for f in anom_res.get("findings", [])]

        llm_insights = (
            self.llm.generate_business_insights(req.question, rows, anomalies)
            if self.llm.is_configured()
            else None
        )
        if isinstance(llm_insights, dict) and llm_insights.get("executive_summary"):
            used_llm = True
            insight_payload = llm_insights
        else:
            insight_payload = EnterpriseLLMClient.deterministic_insights(
                question=req.question,
                rows=rows,
                anomalies=anomalies,
                metric_column=plan.metric_column,
                dimension_column=plan.dimension_column,
            )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        report = BusinessInsightReport(
            question=req.question,
            role=req.role,
            backend=self.backend.backend_name,
            plan=plan,
            row_count=len(rows),
            columns=columns,
            rows_preview=rows[:20],
            anomalies=anomalies,
            executive_summary=str(insight_payload.get("executive_summary", "")),
            key_insights=[str(i) for i in insight_payload.get("key_insights", [])],
            recommended_followups=[str(f) for f in insight_payload.get("recommended_followups", [])],
            used_llm=used_llm,
            latency_ms=latency_ms,
            audit_event_ids=audit_ids,
        )
        return report.model_dump()


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="enterprise_data_mcp.workflow",
        description="Run natural-language Enterprise Data Intelligence queries with anomaly detection.",
    )
    parser.add_argument("--question", required=True, help="Natural-language business question.")
    parser.add_argument(
        "--role",
        default="analyst",
        choices=["analyst", "finance_viewer", "support_ops", "admin_readonly"],
        help="Access-control role for database queries.",
    )
    parser.add_argument(
        "--audit-log",
        default="./out/enterprise_audit.jsonl",
        help="Path to write JSONL audit log events.",
    )
    args = parser.parse_args()

    agent = EnterpriseDataAgent(audit_logger=AuditLogger(Path(args.audit_log)))
    result = agent.answer_business_question(question=args.question, role=args.role)
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
