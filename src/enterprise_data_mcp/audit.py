from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from enterprise_data_mcp.models import AccessRole, AuditLogEvent

SENSITIVE_PARAM_KEYS = ("password", "secret", "token", "ssn", "tax_id", "api_key", "credit_card")


def redact_parameters(params: Any) -> Any:
    if isinstance(params, dict):
        redacted: Dict[str, Any] = {}
        for k, v in params.items():
            if any(s in str(k).lower() for s in SENSITIVE_PARAM_KEYS):
                redacted[k] = "***REDACTED***"
            else:
                redacted[k] = redact_parameters(v)
        return redacted
    if isinstance(params, list):
        return [redact_parameters(item) for item in params]
    return params


class AuditLogger:
    def __init__(self, log_path: Optional[Path] = None) -> None:
        self.log_path = Path(log_path or Path("./out/enterprise_audit.jsonl"))
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._events: List[AuditLogEvent] = []

    @staticmethod
    def compute_query_hash(sql_or_op: str) -> str:
        normalized = " ".join(sql_or_op.strip().split())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]

    def log_event(
        self,
        actor_role: AccessRole,
        tool_name: str,
        backend: str,
        sql_or_op: str,
        params: Any = None,
        row_count: int = 0,
        status: str = "ok",
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        latency_ms: float = 0.0,
    ) -> AuditLogEvent:
        evt = AuditLogEvent(
            event_id=f"evt_{uuid.uuid4().hex[:12]}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            actor_role=actor_role,
            tool_name=tool_name,
            backend=backend,
            query_hash=self.compute_query_hash(sql_or_op),
            sql_preview=sql_or_op[:300] if sql_or_op else None,
            parameters_redacted=redact_parameters(params),
            row_count=row_count,
            status=status,  # type: ignore[arg-type]
            error_code=error_code,
            error_message=error_message,
            latency_ms=round(latency_ms, 2),
        )
        line = evt.model_dump_json()
        with self._lock:
            self._events.append(evt)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return evt

    def get_summary(self, limit: int = 20) -> Dict[str, Any]:
        with self._lock:
            recent = [e.model_dump() for e in self._events[-limit:]]
            total = len(self._events)
            denied_count = sum(1 for e in self._events if e.status == "denied")
            error_count = sum(1 for e in self._events if e.status == "error")
            by_tool: Dict[str, int] = {}
            for e in self._events:
                by_tool[e.tool_name] = by_tool.get(e.tool_name, 0) + 1
            return {
                "log_path": str(self.log_path),
                "total_events": total,
                "denied_events": denied_count,
                "error_events": error_count,
                "events_by_tool": by_tool,
                "recent_events": json.loads(json.dumps(recent)),
            }
