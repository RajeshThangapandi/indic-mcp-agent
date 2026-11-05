from __future__ import annotations

import re
from typing import Dict, Set, Tuple

from enterprise_data_mcp.models import AccessPolicy, AccessRole

ROLE_POLICIES: Dict[AccessRole, AccessPolicy] = {
    AccessRole.ANALYST: AccessPolicy(
        role=AccessRole.ANALYST,
        allowed_tables=["customers", "products", "orders", "daily_metrics", "support_tickets"],
        blocked_columns=["email", "tax_id", "credit_limit_notes", "internal_ssn"],
        max_rows=200,
        statement_timeout_ms=5000,
    ),
    AccessRole.FINANCE_VIEWER: AccessPolicy(
        role=AccessRole.FINANCE_VIEWER,
        allowed_tables=["customers", "orders", "daily_metrics", "products"],
        blocked_columns=["internal_ssn", "credit_limit_notes"],
        max_rows=500,
        statement_timeout_ms=8000,
    ),
    AccessRole.SUPPORT_OPS: AccessPolicy(
        role=AccessRole.SUPPORT_OPS,
        allowed_tables=["customers", "support_tickets", "daily_metrics"],
        blocked_columns=["tax_id", "internal_ssn", "credit_limit_notes"],
        max_rows=200,
        statement_timeout_ms=5000,
    ),
    AccessRole.ADMIN_READONLY: AccessPolicy(
        role=AccessRole.ADMIN_READONLY,
        allowed_tables=["customers", "products", "orders", "daily_metrics", "support_tickets"],
        blocked_columns=["internal_ssn"],
        max_rows=500,
        statement_timeout_ms=10000,
    ),
}

FORBIDDEN_SQL_KEYWORDS: Tuple[str, ...] = (
    "insert",
    "update",
    "delete",
    "drop",
    "alter",
    "truncate",
    "create",
    "replace",
    "merge",
    "grant",
    "revoke",
    "copy",
    "call",
    "exec",
    "execute",
    "pragma",
    "attach",
    "detach",
    "vacuum",
    "reindex",
    "load_extension",
    "pg_sleep",
    "pg_read_file",
)

IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SecurityPolicyError(Exception):
    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message


def get_policy_for_role(role: AccessRole) -> AccessPolicy:
    return ROLE_POLICIES[role]


def validate_identifier(name: str, kind: str = "identifier") -> str:
    cleaned = name.strip()
    if not IDENTIFIER_RE.match(cleaned):
        raise SecurityPolicyError(
            "INVALID_IDENTIFIER",
            f"Unsafe {kind} '{name}': only alphanumeric and underscore identifiers are permitted.",
        )
    return cleaned


class SQLSafetyValidator:
    @staticmethod
    def _strip_quoted_strings(sql: str) -> str:
        return re.sub(r"'[^']*'", "''", sql)

    @classmethod
    def extract_referenced_tables(cls, sql: str) -> Set[str]:
        stripped = cls._strip_quoted_strings(sql)
        cte_names: Set[str] = {
            m.group(1).lower()
            for m in re.finditer(r"(?:with|,)\s+([A-Za-z_][A-Za-z0-9_]*)\s+as\s*\(", stripped, re.IGNORECASE)
        }
        table_refs: Set[str] = set()
        for m in re.finditer(r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_\.]*)", stripped, re.IGNORECASE):
            raw = m.group(1).lower().strip()
            if "." in raw:
                schema_part, tbl_part = raw.split(".", 1)
                if schema_part in ("pg_catalog", "information_schema", "sqlite_master"):
                    raise SecurityPolicyError(
                        "SYSTEM_CATALOG_FORBIDDEN",
                        f"Direct SQL access to system schema '{schema_part}' is prohibited; use `discover_schema` instead.",
                    )
                raw = tbl_part
            if raw not in cte_names:
                table_refs.add(raw)
        return table_refs

    @classmethod
    def validate_and_normalize_select(
        cls,
        sql: str,
        policy: AccessPolicy,
        requested_limit: int,
    ) -> Tuple[str, int]:
        raw_sql = sql.strip()
        if not raw_sql:
            raise SecurityPolicyError("EMPTY_SQL", "SQL query cannot be empty.")

        if "--" in raw_sql or "/*" in raw_sql or "*/" in raw_sql:
            raise SecurityPolicyError(
                "SQL_COMMENTS_FORBIDDEN",
                "SQL comments ('--' or '/* */') are rejected for security auditing.",
            )

        cleaned = raw_sql.rstrip(";").strip()
        if ";" in cleaned:
            raise SecurityPolicyError(
                "MULTI_STATEMENT_FORBIDDEN",
                "Multi-statement SQL queries are prohibited. Submit exactly one SELECT query.",
            )

        lowered = cls._strip_quoted_strings(cleaned).lower()
        if not (lowered.startswith("select ") or lowered.startswith("with ")):
            raise SecurityPolicyError(
                "READ_ONLY_VIOLATION",
                "Only read-only SELECT (or WITH ... SELECT) queries are permitted.",
            )

        for kw in FORBIDDEN_SQL_KEYWORDS:
            if re.search(rf"\b{re.escape(kw)}\b", lowered):
                raise SecurityPolicyError(
                    "FORBIDDEN_SQL_KEYWORD",
                    f"Forbidden SQL keyword '{kw.upper()}' detected. Only read-only analytics queries are allowed.",
                )

        if re.search(r"\binto\s+(?:outfile|dumpfile|temp|temporary)\b", lowered):
            raise SecurityPolicyError("FORBIDDEN_SQL_CLAUSE", "SELECT INTO clauses are prohibited.")

        tables = cls.extract_referenced_tables(cleaned)
        if not tables:
            raise SecurityPolicyError(
                "NO_TABLE_REFERENCED",
                "Query must reference at least one authorized enterprise table.",
            )

        allowed_set = {t.lower() for t in policy.allowed_tables}
        unauthorized = sorted(t for t in tables if t not in allowed_set)
        if unauthorized:
            raise SecurityPolicyError(
                "TABLE_ACCESS_DENIED",
                f"Role '{policy.role.value}' is not authorized to query table(s): {unauthorized}.",
            )

        for blocked_col in policy.blocked_columns:
            if re.search(rf"\b{re.escape(blocked_col.lower())}\b", lowered):
                raise SecurityPolicyError(
                    "SENSITIVE_COLUMN_DENIED",
                    f"Access to sensitive column '{blocked_col}' is restricted for role '{policy.role.value}'.",
                )

        effective_limit = min(requested_limit, policy.max_rows)
        limit_match = re.search(r"\blimit\s+(\d+)\s*$", lowered)
        if limit_match:
            existing_limit = int(limit_match.group(1))
            if existing_limit > policy.max_rows:
                cleaned = re.sub(
                    r"\blimit\s+\d+\s*$",
                    f"LIMIT {effective_limit}",
                    cleaned,
                    flags=re.IGNORECASE,
                )
        else:
            cleaned = f"{cleaned} LIMIT {effective_limit}"

        return cleaned, effective_limit
