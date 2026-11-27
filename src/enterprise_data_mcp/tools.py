from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from enterprise_data_mcp.analytics import detect_numeric_anomalies, summarize_rows
from enterprise_data_mcp.audit import AuditLogger
from enterprise_data_mcp.db import DatabaseBackend, create_default_backend
from enterprise_data_mcp.models import (
    AccessRole,
    AnomalyDetectionRequest,
    AnomalyDetectionResult,
    BusinessSummaryRequest,
    BusinessSummaryResult,
    FilterCondition,
    FilterOperator,
    ParameterizedSQLRequest,
    QueryExecutionResult,
    SchemaDiscoveryResult,
    StructuredQueryRequest,
)
from enterprise_data_mcp.security import (
    SecurityPolicyError,
    SQLSafetyValidator,
    get_policy_for_role,
    validate_identifier,
)


class EnterpriseDataToolSuite:
    def __init__(
        self,
        backend: Optional[DatabaseBackend] = None,
        audit_logger: Optional[AuditLogger] = None,
    ) -> None:
        self.backend = backend or create_default_backend()
        self.audit = audit_logger or AuditLogger()

    @staticmethod
    def _error_payload(error_code: str, message: str, suggestion: str = "") -> Dict[str, Any]:
        return {
            "status": "error",
            "error_code": error_code,
            "message": message,
            "suggestion": suggestion,
        }

    @staticmethod
    def _build_where_clause(
        filters: List[FilterCondition],
        blocked_columns: List[str],
    ) -> Tuple[str, List[Any]]:
        if not filters:
            return "", []
        blocked_set = {c.lower() for c in blocked_columns}
        clauses: List[str] = []
        params: List[Any] = []
        op_map = {
            FilterOperator.EQ: "=",
            FilterOperator.NEQ: "!=",
            FilterOperator.GT: ">",
            FilterOperator.GTE: ">=",
            FilterOperator.LT: "<",
            FilterOperator.LTE: "<=",
            FilterOperator.LIKE: "LIKE",
        }
        for flt in filters:
            col = validate_identifier(flt.column, "filter column")
            if col.lower() in blocked_set:
                raise SecurityPolicyError(
                    "SENSITIVE_COLUMN_DENIED",
                    f"Filtering on restricted column '{col}' is denied.",
                )
            if flt.operator == FilterOperator.IN:
                vals = flt.value if isinstance(flt.value, list) else [flt.value]
                if not vals:
                    continue
                placeholders = ", ".join(["%s"] * len(vals))
                clauses.append(f"{col} IN ({placeholders})")
                params.extend(vals)
            else:
                sql_op = op_map[flt.operator]
                clauses.append(f"{col} {sql_op} %s")
                params.append(flt.value)

        return ("WHERE " + " AND ".join(clauses)) if clauses else "", params

    def discover_schema(self, role: str = "analyst") -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            role_enum = AccessRole(role)
        except ValueError:
            return self._error_payload(
                "INVALID_ROLE",
                f"Unknown role '{role}'.",
                f"Use one of: {[r.value for r in AccessRole]}.",
            )

        policy = get_policy_for_role(role_enum)
        try:
            tables, omitted = self.backend.discover_tables(policy)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            evt = self.audit.log_event(
                actor_role=role_enum,
                tool_name="discover_schema",
                backend=self.backend.backend_name,
                sql_or_op="DISCOVER_SCHEMA",
                params={"role": role_enum.value},
                row_count=len(tables),
                status="ok",
                latency_ms=latency_ms,
            )
            res = SchemaDiscoveryResult(
                backend=self.backend.backend_name,
                role=role_enum,
                table_count=len(tables),
                tables=tables,
                blocked_tables_omitted=omitted,
            )
            payload = res.model_dump()
            payload["audit_event_id"] = evt.event_id
            return payload
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self.audit.log_event(
                actor_role=role_enum,
                tool_name="discover_schema",
                backend=self.backend.backend_name,
                sql_or_op="DISCOVER_SCHEMA",
                status="error",
                error_code="SCHEMA_DISCOVERY_ERROR",
                error_message=str(exc),
                latency_ms=latency_ms,
            )
            return self._error_payload("SCHEMA_DISCOVERY_ERROR", str(exc))

    def retrieve_structured_data(self, **raw_args: Any) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            req = StructuredQueryRequest(**raw_args)
        except ValidationError as exc:
            return self._error_payload("VALIDATION_ERROR", str(exc), "Check structured query parameters.")

        policy = get_policy_for_role(req.role)
        try:
            table_name = validate_identifier(req.table, "table")
            if table_name.lower() not in {t.lower() for t in policy.allowed_tables}:
                raise SecurityPolicyError(
                    "TABLE_ACCESS_DENIED",
                    f"Role '{req.role.value}' is not permitted to read table '{table_name}'.",
                )

            tables_meta, _ = self.backend.discover_tables(policy)
            table_schema = next((t for t in tables_meta if t.table_name.lower() == table_name.lower()), None)
            if table_schema is None:
                return self._error_payload("TABLE_NOT_FOUND", f"Table '{table_name}' does not exist.")

            blocked_set = {c.lower() for c in policy.blocked_columns}
            valid_cols = {c.name.lower(): c.name for c in table_schema.columns}

            if req.columns:
                selected_cols: List[str] = []
                for c in req.columns:
                    c_clean = validate_identifier(c, "column")
                    if c_clean.lower() in blocked_set:
                        raise SecurityPolicyError(
                            "SENSITIVE_COLUMN_DENIED",
                            f"Column '{c_clean}' is blocked for role '{req.role.value}'.",
                        )
                    if c_clean.lower() not in valid_cols:
                        return self._error_payload(
                            "UNKNOWN_COLUMN",
                            f"Column '{c_clean}' does not exist on table '{table_name}'.",
                        )
                    selected_cols.append(valid_cols[c_clean.lower()])
            else:
                selected_cols = [c.name for c in table_schema.columns if c.name.lower() not in blocked_set]

            where_sql, params = self._build_where_clause(req.filters, policy.blocked_columns)
            order_sql = ""
            if req.order_by:
                ord_col = validate_identifier(req.order_by, "order_by column")
                if ord_col.lower() in blocked_set:
                    raise SecurityPolicyError("SENSITIVE_COLUMN_DENIED", f"Cannot sort by blocked column '{ord_col}'.")
                direction = "DESC" if req.order_desc else "ASC"
                order_sql = f" ORDER BY {ord_col} {direction}"

            eff_limit = min(req.limit, policy.max_rows)
            col_list_sql = ", ".join(selected_cols)
            sql = f"SELECT {col_list_sql} FROM {table_name} {where_sql}{order_sql} LIMIT {eff_limit}".strip()
            cols, rows = self.backend.execute_readonly_query(sql, params, policy)

            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            evt = self.audit.log_event(
                actor_role=req.role,
                tool_name="retrieve_structured_data",
                backend=self.backend.backend_name,
                sql_or_op=sql,
                params=params,
                row_count=len(rows),
                status="ok",
                latency_ms=latency_ms,
            )
            res = QueryExecutionResult(
                backend=self.backend.backend_name,
                sql_executed=sql,
                row_count=len(rows),
                columns=cols,
                rows=rows,
                redacted_columns=[c.name for c in table_schema.columns if c.is_sensitive_blocked],
                truncated=(len(rows) >= eff_limit),
                latency_ms=latency_ms,
                audit_event_id=evt.event_id,
            )
            return res.model_dump()
        except SecurityPolicyError as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self.audit.log_event(
                actor_role=req.role,
                tool_name="retrieve_structured_data",
                backend=self.backend.backend_name,
                sql_or_op=f"STRUCTURED:{req.table}",
                params=[f.model_dump() for f in req.filters],
                status="denied",
                error_code=exc.error_code,
                error_message=exc.message,
                latency_ms=latency_ms,
            )
            return self._error_payload(exc.error_code, exc.message, "Use `discover_schema` to check allowed tables/columns.")
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self.audit.log_event(
                actor_role=req.role,
                tool_name="retrieve_structured_data",
                backend=self.backend.backend_name,
                sql_or_op=f"STRUCTURED:{req.table}",
                status="error",
                error_code="QUERY_EXECUTION_ERROR",
                error_message=str(exc),
                latency_ms=latency_ms,
            )
            return self._error_payload("QUERY_EXECUTION_ERROR", str(exc))

    def run_parameterized_sql(self, **raw_args: Any) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            req = ParameterizedSQLRequest(**raw_args)
        except ValidationError as exc:
            return self._error_payload("VALIDATION_ERROR", str(exc), "Provide valid `sql`, `params`, and `role`.")

        policy = get_policy_for_role(req.role)
        try:
            normalized_sql, eff_limit = SQLSafetyValidator.validate_and_normalize_select(
                req.sql,
                policy=policy,
                requested_limit=req.limit,
            )
            cols, rows = self.backend.execute_readonly_query(normalized_sql, req.params, policy)

            blocked_set = {c.lower() for c in policy.blocked_columns}
            redacted_cols = [c for c in cols if c.lower() in blocked_set]
            if redacted_cols:
                safe_cols = [c for c in cols if c.lower() not in blocked_set]
                rows = [{k: v for k, v in r.items() if k.lower() not in blocked_set} for r in rows]
                cols = safe_cols

            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            evt = self.audit.log_event(
                actor_role=req.role,
                tool_name="run_parameterized_sql",
                backend=self.backend.backend_name,
                sql_or_op=normalized_sql,
                params=req.params,
                row_count=len(rows),
                status="ok",
                latency_ms=latency_ms,
            )
            res = QueryExecutionResult(
                backend=self.backend.backend_name,
                sql_executed=normalized_sql,
                row_count=len(rows),
                columns=cols,
                rows=rows,
                redacted_columns=redacted_cols,
                truncated=(len(rows) >= eff_limit),
                latency_ms=latency_ms,
                audit_event_id=evt.event_id,
            )
            return res.model_dump()
        except SecurityPolicyError as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self.audit.log_event(
                actor_role=req.role,
                tool_name="run_parameterized_sql",
                backend=self.backend.backend_name,
                sql_or_op=req.sql,
                params=req.params,
                status="denied",
                error_code=exc.error_code,
                error_message=exc.message,
                latency_ms=latency_ms,
            )
            return self._error_payload(
                exc.error_code,
                exc.message,
                "Only single read-only parameterized SELECT queries against allowed tables/columns are permitted.",
            )
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            self.audit.log_event(
                actor_role=req.role,
                tool_name="run_parameterized_sql",
                backend=self.backend.backend_name,
                sql_or_op=req.sql,
                params=req.params,
                status="error",
                error_code="SQL_EXECUTION_ERROR",
                error_message=str(exc),
                latency_ms=latency_ms,
            )
            return self._error_payload("SQL_EXECUTION_ERROR", str(exc))

    def summarize_business_data(self, **raw_args: Any) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            req = BusinessSummaryRequest(**raw_args)
        except ValidationError as exc:
            return self._error_payload("VALIDATION_ERROR", str(exc))

        select_cols = list(dict.fromkeys(([req.group_by] if req.group_by else []) + req.metric_columns))
        ret = self.retrieve_structured_data(
            table=req.table,
            columns=select_cols,
            filters=[f.model_dump() for f in req.filters],
            order_by=req.group_by or req.metric_columns[0],
            order_desc=True,
            limit=500,
            role=req.role.value,
        )
        if ret.get("status") != "ok":
            return ret

        rows = ret["rows"]
        totals, groups = summarize_rows(rows, metric_columns=req.metric_columns, group_by=req.group_by)
        groups = groups[: req.limit]
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        evt = self.audit.log_event(
            actor_role=req.role,
            tool_name="summarize_business_data",
            backend=self.backend.backend_name,
            sql_or_op=f"SUMMARIZE:{req.table} BY {req.group_by or 'ALL'}",
            params={"metrics": req.metric_columns},
            row_count=len(rows),
            status="ok",
            latency_ms=latency_ms,
        )
        res = BusinessSummaryResult(
            table=req.table,
            group_by=req.group_by,
            total_rows_matched=len(rows),
            overall_totals=totals,
            groups=groups,
            latency_ms=latency_ms,
            audit_event_id=evt.event_id,
        )
        return res.model_dump()

    def detect_data_anomalies(self, **raw_args: Any) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            req = AnomalyDetectionRequest(**raw_args)
        except ValidationError as exc:
            return self._error_payload("VALIDATION_ERROR", str(exc))

        rows = req.rows
        if rows is None:
            if not req.table:
                return self._error_payload(
                    "MISSING_INPUT",
                    "Either `table` or `rows` must be provided for anomaly detection.",
                )
            ret = self.retrieve_structured_data(
                table=req.table,
                columns=[req.dimension_column, req.metric_column],
                filters=[f.model_dump() for f in req.filters],
                order_by=req.dimension_column,
                order_desc=False,
                limit=500,
                role=req.role.value,
            )
            if ret.get("status") != "ok":
                return ret
            rows = ret["rows"]

        findings, stats = detect_numeric_anomalies(
            rows=rows,
            metric_column=req.metric_column,
            dimension_column=req.dimension_column,
            z_threshold=req.z_threshold,
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        evt = self.audit.log_event(
            actor_role=req.role,
            tool_name="detect_data_anomalies",
            backend=self.backend.backend_name,
            sql_or_op=f"ANOMALY:{req.table or 'inline_rows'}:{req.metric_column}",
            params={"dimension": req.dimension_column, "z_threshold": req.z_threshold},
            row_count=len(rows),
            status="ok",
            latency_ms=latency_ms,
        )
        res = AnomalyDetectionResult(
            metric_column=req.metric_column,
            dimension_column=req.dimension_column,
            points_analyzed=len(rows),
            anomalies_found=len(findings),
            findings=findings,
            baseline_stats=stats,
            audit_event_id=evt.event_id,
        )
        return res.model_dump()
