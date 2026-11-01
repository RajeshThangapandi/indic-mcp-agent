from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator


class AccessRole(str, Enum):
    ANALYST = "analyst"
    FINANCE_VIEWER = "finance_viewer"
    SUPPORT_OPS = "support_ops"
    ADMIN_READONLY = "admin_readonly"


class AccessPolicy(BaseModel):
    role: AccessRole
    allowed_tables: List[str]
    blocked_columns: List[str] = Field(default_factory=list)
    max_rows: int = Field(default=200, ge=1, le=500)
    statement_timeout_ms: int = Field(default=5000, ge=100, le=30000)


class ColumnInfo(BaseModel):
    name: str
    data_type: str
    nullable: bool = True
    is_primary_key: bool = False
    is_sensitive_blocked: bool = False
    description: str = ""


class ForeignKeyInfo(BaseModel):
    column: str
    references_table: str
    references_column: str


class TableSchema(BaseModel):
    table_name: str
    row_count: int
    description: str = ""
    columns: List[ColumnInfo]
    foreign_keys: List[ForeignKeyInfo] = Field(default_factory=list)


class SchemaDiscoveryResult(BaseModel):
    status: Literal["ok", "error"] = "ok"
    backend: str
    role: AccessRole
    table_count: int
    tables: List[TableSchema]
    blocked_tables_omitted: List[str] = Field(default_factory=list)


class FilterOperator(str, Enum):
    EQ = "eq"
    NEQ = "neq"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    IN = "in"
    LIKE = "like"


ScalarValue = Union[str, int, float, bool]


class FilterCondition(BaseModel):
    column: str = Field(min_length=1, max_length=64)
    operator: FilterOperator = FilterOperator.EQ
    value: Union[ScalarValue, List[ScalarValue]]

    @field_validator("column")
    @classmethod
    def validate_column_identifier(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned.replace("_", "").isalnum():
            raise ValueError(f"Invalid column identifier: '{v}'")
        return cleaned


class StructuredQueryRequest(BaseModel):
    table: str = Field(min_length=1, max_length=64)
    columns: Optional[List[str]] = None
    filters: List[FilterCondition] = Field(default_factory=list)
    order_by: Optional[str] = None
    order_desc: bool = True
    limit: int = Field(default=50, ge=1, le=500)
    role: AccessRole = AccessRole.ANALYST


class ParameterizedSQLRequest(BaseModel):
    sql: str = Field(min_length=6, max_length=4000)
    params: Union[List[Any], Dict[str, Any]] = Field(default_factory=list)
    limit: int = Field(default=100, ge=1, le=500)
    role: AccessRole = AccessRole.ANALYST


class QueryExecutionResult(BaseModel):
    status: Literal["ok", "error"] = "ok"
    backend: str
    sql_executed: str
    row_count: int
    columns: List[str]
    rows: List[Dict[str, Any]]
    redacted_columns: List[str] = Field(default_factory=list)
    truncated: bool = False
    latency_ms: float = 0.0
    audit_event_id: str = ""


class BusinessSummaryRequest(BaseModel):
    table: str = Field(min_length=1, max_length=64)
    group_by: Optional[str] = None
    metric_columns: List[str] = Field(min_length=1)
    filters: List[FilterCondition] = Field(default_factory=list)
    limit: int = Field(default=25, ge=1, le=200)
    role: AccessRole = AccessRole.ANALYST


class GroupMetric(BaseModel):
    group_value: str
    row_count: int
    aggregates: Dict[str, Dict[str, float]]


class BusinessSummaryResult(BaseModel):
    status: Literal["ok", "error"] = "ok"
    table: str
    group_by: Optional[str] = None
    total_rows_matched: int
    overall_totals: Dict[str, float]
    groups: List[GroupMetric]
    latency_ms: float = 0.0
    audit_event_id: str = ""


class AnomalyDetectionRequest(BaseModel):
    table: Optional[str] = None
    metric_column: str = Field(min_length=1, max_length=64)
    dimension_column: str = Field(min_length=1, max_length=64)
    rows: Optional[List[Dict[str, Any]]] = None
    filters: List[FilterCondition] = Field(default_factory=list)
    z_threshold: float = Field(default=1.8, ge=1.0, le=5.0)
    role: AccessRole = AccessRole.ANALYST


class AnomalyFinding(BaseModel):
    dimension_value: str
    metric_column: str
    observed_value: float
    baseline_mean: float
    baseline_median: float
    z_score: float
    pct_change_from_prev: Optional[float] = None
    direction: Literal["spike", "drop"]
    severity: Literal["low", "medium", "high"]
    reason: str


class AnomalyDetectionResult(BaseModel):
    status: Literal["ok", "error"] = "ok"
    metric_column: str
    dimension_column: str
    points_analyzed: int
    anomalies_found: int
    findings: List[AnomalyFinding]
    baseline_stats: Dict[str, float]
    audit_event_id: str = ""


class NLQueryPlan(BaseModel):
    intent: str
    target_tables: List[str]
    sql: str
    params: Union[List[Any], Dict[str, Any]] = Field(default_factory=list)
    metric_column: Optional[str] = None
    dimension_column: Optional[str] = None
    reasoning: str = ""


class BusinessQuestionRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    role: AccessRole = AccessRole.ANALYST
    include_anomalies: bool = True
    limit: int = Field(default=100, ge=1, le=500)


class BusinessInsightReport(BaseModel):
    status: Literal["ok", "error"] = "ok"
    question: str
    role: AccessRole
    backend: str
    plan: NLQueryPlan
    row_count: int
    columns: List[str]
    rows_preview: List[Dict[str, Any]]
    anomalies: List[AnomalyFinding] = Field(default_factory=list)
    executive_summary: str
    key_insights: List[str]
    recommended_followups: List[str] = Field(default_factory=list)
    used_llm: bool = False
    latency_ms: float = 0.0
    audit_event_ids: List[str] = Field(default_factory=list)


class AuditLogEvent(BaseModel):
    event_id: str
    timestamp: str
    actor_role: AccessRole
    tool_name: str
    backend: str
    query_hash: str
    sql_preview: Optional[str] = None
    parameters_redacted: Any = None
    row_count: int = 0
    status: Literal["ok", "denied", "error"] = "ok"
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    latency_ms: float = 0.0
