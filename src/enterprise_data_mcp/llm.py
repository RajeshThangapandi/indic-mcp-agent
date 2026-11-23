from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional

import httpx
from openai import OpenAI

from enterprise_data_mcp.models import AnomalyFinding, NLQueryPlan, TableSchema


class EnterpriseLLMClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        http_transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.model = model or os.environ.get("LLM_MODEL", "gpt-4o-mini")
        self.api_key = api_key if api_key is not None else (
            os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
        )
        self._transport = http_transport

    def is_configured(self) -> bool:
        has_real_key = bool(self.api_key and not self.api_key.startswith("your_"))
        return has_real_key or self._transport is not None

    def _chat_json(self, system_prompt: str, user_prompt: str) -> Optional[Dict[str, Any]]:
        if not self.is_configured():
            return None
        try:
            with httpx.Client(
                base_url=self.base_url,
                timeout=httpx.Timeout(30.0),
                transport=self._transport,
            ) as hc:
                oa = OpenAI(
                    base_url=self.base_url,
                    api_key=self.api_key or "test-key",
                    http_client=hc,
                    max_retries=1,
                )
                resp = oa.chat.completions.create(
                    model=self.model,
                    temperature=0.0,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                )
                content = str(resp.choices[0].message.content or "").strip()
                m = re.search(r"\{.*\}", content, re.DOTALL)
                if m:
                    return json.loads(m.group(0))
        except Exception:
            return None
        return None

    def plan_nl_to_sql(
        self,
        question: str,
        tables: List[TableSchema],
    ) -> Optional[NLQueryPlan]:
        schema_summary = [
            {
                "table": t.table_name,
                "columns": [
                    f"{c.name} ({c.data_type})"
                    for c in t.columns
                    if not c.is_sensitive_blocked
                ],
                "foreign_keys": [f"{fk.column} -> {fk.references_table}.{fk.references_column}" for fk in t.foreign_keys],
            }
            for t in tables
        ]
        sys_prompt = (
            "You translate natural-language enterprise business questions into strictly read-only, "
            "parameterized SELECT SQL queries using %s placeholders. Return ONLY a JSON object with keys: "
            "intent, target_tables (list), sql (string), params (list), metric_column (string or null), "
            "dimension_column (string or null), reasoning (string). Never use DDL/DML, comments, or blocked columns."
        )
        usr_prompt = f"Schema:\n{json.dumps(schema_summary, indent=2)}\n\nQuestion: {question}"
        parsed = self._chat_json(sys_prompt, usr_prompt)
        if not parsed:
            return None
        try:
            return NLQueryPlan(**parsed)
        except Exception:
            return None

    def generate_business_insights(
        self,
        question: str,
        rows: List[Dict[str, Any]],
        anomalies: List[AnomalyFinding],
    ) -> Optional[Dict[str, Any]]:
        sys_prompt = (
            "You are an enterprise BI analyst. Given SQL query results and statistical anomalies, "
            "return ONLY a JSON object with keys: executive_summary (string), "
            "key_insights (list of 2-4 concise strings), recommended_followups (list of 1-3 strings)."
        )
        usr_prompt = (
            f"Question: {question}\n"
            f"Retrieved rows (up to 30): {json.dumps(rows[:30], default=str)}\n"
            f"Detected anomalies: {json.dumps([a.model_dump() for a in anomalies], default=str)}"
        )
        return self._chat_json(sys_prompt, usr_prompt)

    @staticmethod
    def deterministic_nl_to_sql(question: str) -> NLQueryPlan:
        q = question.lower()

        region_match = re.search(r"\b(north|south|east|west)\b", q)
        month_match = re.search(r"\b(2026-\d{2})\b", q)

        if any(kw in q for kw in ("anomal", "spike", "drop", "outlier", "refund rate", "churn", "monthly trend", "monthly revenue")):
            return NLQueryPlan(
                intent="monthly_kpi_and_anomaly_analysis",
                target_tables=["daily_metrics"],
                sql=(
                    "SELECT metric_month, total_revenue, refund_total, refund_rate_pct, "
                    "active_accounts, churned_accounts "
                    "FROM daily_metrics ORDER BY metric_month ASC LIMIT 100"
                ),
                params=[],
                metric_column="refund_total" if "refund" in q else ("churned_accounts" if "churn" in q else "total_revenue"),
                dimension_column="metric_month",
                reasoning="Selected `daily_metrics` time-series KPIs ordered chronologically for trend and anomaly inspection.",
            )

        if any(kw in q for kw in ("ticket", "support", "sla", "csat", "billing")):
            if region_match:
                reg = region_match.group(1).capitalize()
                return NLQueryPlan(
                    intent="regional_support_tickets",
                    target_tables=["support_tickets", "customers"],
                    sql=(
                        "SELECT t.ticket_id, c.account_name, t.created_month, t.region, t.severity, "
                        "t.category, t.resolution_hours, t.csat_score "
                        "FROM support_tickets t JOIN customers c ON t.customer_id = c.customer_id "
                        "WHERE t.region = %s ORDER BY t.resolution_hours DESC LIMIT 100"
                    ),
                    params=[reg],
                    metric_column="resolution_hours",
                    dimension_column="created_month",
                    reasoning=f"Filtered support tickets by region='{reg}' using parameterized binding.",
                )
            return NLQueryPlan(
                intent="support_sla_overview",
                target_tables=["support_tickets", "customers"],
                sql=(
                    "SELECT t.created_month, t.region, t.severity, t.category, "
                    "c.account_name, t.resolution_hours, t.csat_score "
                    "FROM support_tickets t JOIN customers c ON t.customer_id = c.customer_id "
                    "ORDER BY t.resolution_hours DESC LIMIT 100"
                ),
                params=[],
                metric_column="resolution_hours",
                dimension_column="created_month",
                reasoning="Joined `support_tickets` with `customers` to evaluate resolution SLA and CSAT scores.",
            )

        if any(kw in q for kw in ("product", "sku", "margin", "catalog")):
            return NLQueryPlan(
                intent="product_revenue_breakdown",
                target_tables=["orders", "products"],
                sql=(
                    "SELECT p.product_name, p.category, COUNT(o.order_id) AS order_count, "
                    "SUM(o.net_amount) AS net_revenue, SUM(o.refund_amount) AS total_refunds "
                    "FROM orders o JOIN products p ON o.product_id = p.product_id "
                    "GROUP BY p.product_name, p.category ORDER BY net_revenue DESC LIMIT 50"
                ),
                params=[],
                metric_column="net_revenue",
                dimension_column="product_name",
                reasoning="Aggregated net revenue and refunds by product from `orders` and `products`.",
            )

        if any(kw in q for kw in ("customer", "account", "top", "segment")):
            return NLQueryPlan(
                intent="customer_revenue_ranking",
                target_tables=["orders", "customers"],
                sql=(
                    "SELECT c.account_name, c.segment, c.region, COUNT(o.order_id) AS order_count, "
                    "SUM(o.net_amount) AS net_revenue, SUM(o.refund_amount) AS total_refunds "
                    "FROM orders o JOIN customers c ON o.customer_id = c.customer_id "
                    "GROUP BY c.account_name, c.segment, c.region ORDER BY net_revenue DESC LIMIT 50"
                ),
                params=[],
                metric_column="net_revenue",
                dimension_column="account_name",
                reasoning="Aggregated customer net revenue and refund exposure across non-sensitive customer fields.",
            )

        if region_match or month_match:
            conditions: List[str] = []
            params: List[Any] = []
            if region_match:
                conditions.append("region = %s")
                params.append(region_match.group(1).capitalize())
            if month_match:
                conditions.append("order_month = %s")
                params.append(month_match.group(1))
            where_sql = "WHERE " + " AND ".join(conditions)
            return NLQueryPlan(
                intent="filtered_regional_orders",
                target_tables=["orders"],
                sql=(
                    f"SELECT order_id, order_month, region, gross_amount, refund_amount, net_amount, status "
                    f"FROM orders {where_sql} ORDER BY order_date DESC LIMIT 100"
                ),
                params=params,
                metric_column="net_amount",
                dimension_column="order_month",
                reasoning="Executed parameterized order lookup filtered by requested region/month.",
            )

        return NLQueryPlan(
            intent="regional_revenue_summary",
            target_tables=["orders"],
            sql=(
                "SELECT region, COUNT(order_id) AS order_count, SUM(gross_amount) AS gross_revenue, "
                "SUM(refund_amount) AS total_refunds, SUM(net_amount) AS net_revenue "
                "FROM orders GROUP BY region ORDER BY net_revenue DESC LIMIT 50"
            ),
            params=[],
            metric_column="net_revenue",
            dimension_column="region",
            reasoning="Aggregated gross revenue, refunds, and net revenue by region from `orders`.",
        )

    @staticmethod
    def deterministic_insights(
        question: str,
        rows: List[Dict[str, Any]],
        anomalies: List[AnomalyFinding],
        metric_column: Optional[str],
        dimension_column: Optional[str],
    ) -> Dict[str, Any]:
        if not rows:
            return {
                "executive_summary": f"No records matched the query for '{question}'.",
                "key_insights": ["Zero matching rows were returned under the active access policy."],
                "recommended_followups": ["Broaden date/region filters or call `discover_schema` to inspect available values."],
            }

        insights: List[str] = [f"Retrieved {len(rows)} row(s) answering '{question}'."]
        if metric_column and all(isinstance(r.get(metric_column), (int, float)) for r in rows):
            total = sum(float(r[metric_column]) for r in rows)
            avg = total / len(rows)
            top_row = max(rows, key=lambda r: float(r[metric_column]))
            top_dim = top_row.get(dimension_column or "", "top record")
            insights.append(
                f"Total {metric_column}: {total:,.2f} (average {avg:,.2f}); peak at {dimension_column or 'entry'}='{top_dim}' ({float(top_row[metric_column]):,.2f})."
            )

        if anomalies:
            top_anom = anomalies[0]
            insights.append(
                f"Detected {len(anomalies)} statistical anomaly/anomalies; highest-severity {top_anom.direction} ({top_anom.severity}): {top_anom.reason}"
            )
            exec_summary = (
                f"Analysis returned {len(rows)} record(s) and flagged {len(anomalies)} anomaly/anomalies, "
                f"led by a {top_anom.severity}-severity {top_anom.direction} at {top_anom.dimension_value}."
            )
            followups = [
                f"Investigate underlying transactions or support tickets around '{top_anom.dimension_value}'.",
                "Compare regional refund and churn drivers across adjacent months.",
            ]
        else:
            exec_summary = f"Analysis returned {len(rows)} record(s) with no statistical anomalies above the threshold."
            followups = [
                "Break down the metric by region or product segment to check sub-group variance.",
            ]

        return {
            "executive_summary": exec_summary,
            "key_insights": insights,
            "recommended_followups": followups,
        }
