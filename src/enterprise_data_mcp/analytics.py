from __future__ import annotations

import math
import statistics
from typing import Any, Dict, List, Optional, Tuple

from enterprise_data_mcp.models import AnomalyFinding, GroupMetric


def summarize_rows(
    rows: List[Dict[str, Any]],
    metric_columns: List[str],
    group_by: Optional[str] = None,
) -> Tuple[Dict[str, float], List[GroupMetric]]:
    overall_totals: Dict[str, float] = {m: 0.0 for m in metric_columns}
    grouped: Dict[str, List[Dict[str, Any]]] = {}

    for row in rows:
        g_key = str(row.get(group_by, "ALL")) if group_by else "ALL"
        grouped.setdefault(g_key, []).append(row)
        for m in metric_columns:
            val = row.get(m)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                overall_totals[m] = round(overall_totals[m] + float(val), 4)

    group_metrics: List[GroupMetric] = []
    for g_val, g_rows in grouped.items():
        aggs: Dict[str, Dict[str, float]] = {}
        for m in metric_columns:
            nums = [
                float(r[m])
                for r in g_rows
                if isinstance(r.get(m), (int, float)) and not isinstance(r.get(m), bool)
            ]
            if nums:
                aggs[m] = {
                    "sum": round(sum(nums), 4),
                    "avg": round(sum(nums) / len(nums), 4),
                    "min": round(min(nums), 4),
                    "max": round(max(nums), 4),
                }
        group_metrics.append(
            GroupMetric(
                group_value=g_val,
                row_count=len(g_rows),
                aggregates=aggs,
            )
        )

    if metric_columns:
        first_m = metric_columns[0]
        group_metrics.sort(
            key=lambda gm: gm.aggregates.get(first_m, {}).get("sum", 0.0),
            reverse=True,
        )

    return overall_totals, group_metrics


def detect_numeric_anomalies(
    rows: List[Dict[str, Any]],
    metric_column: str,
    dimension_column: str,
    z_threshold: float = 1.8,
) -> Tuple[List[AnomalyFinding], Dict[str, float]]:
    series: List[Tuple[str, float]] = []
    for row in rows:
        raw_val = row.get(metric_column)
        if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
            dim_val = str(row.get(dimension_column, f"row_{len(series)}"))
            series.append((dim_val, float(raw_val)))

    if len(series) < 3:
        return [], {
            "count": float(len(series)),
            "mean": round(series[0][1], 4) if series else 0.0,
            "median": round(series[0][1], 4) if series else 0.0,
            "stdev": 0.0,
        }

    values = [v for _, v in series]
    mean_val = statistics.mean(values)
    median_val = statistics.median(values)
    stdev_val = statistics.stdev(values) if len(values) > 1 else 0.0

    abs_devs = [abs(v - median_val) for v in values]
    mad = statistics.median(abs_devs)

    sorted_vals = sorted(values)
    q1 = sorted_vals[len(sorted_vals) // 4]
    q3 = sorted_vals[(3 * len(sorted_vals)) // 4]
    iqr = max(0.0, q3 - q1)
    lower_fence = q1 - 1.5 * iqr
    upper_fence = q3 + 1.5 * iqr

    findings: List[AnomalyFinding] = []
    for idx, (dim_val, obs) in enumerate(series):
        if mad > 1e-9:
            mod_z = 0.6745 * (obs - median_val) / mad
        elif stdev_val > 1e-9:
            mod_z = (obs - mean_val) / stdev_val
        else:
            mod_z = 0.0

        std_z = ((obs - mean_val) / stdev_val) if stdev_val > 1e-9 else 0.0
        effective_z = mod_z if abs(mod_z) >= abs(std_z) else std_z

        pct_prev: Optional[float] = None
        if idx > 0 and abs(series[idx - 1][1]) > 1e-9:
            pct_prev = round(((obs - series[idx - 1][1]) / abs(series[idx - 1][1])) * 100.0, 2)

        is_iqr_outlier = iqr > 0 and (obs < lower_fence or obs > upper_fence)
        is_z_outlier = abs(effective_z) >= z_threshold

        if is_z_outlier or is_iqr_outlier:
            direction = "spike" if obs >= median_val else "drop"
            abs_z = abs(effective_z)
            if abs_z >= 3.5 or (pct_prev is not None and abs(pct_prev) >= 150.0):
                severity = "high"
            elif abs_z >= 2.2:
                severity = "medium"
            else:
                severity = "low"

            prev_note = f", {pct_prev:+.1f}% vs prior point" if pct_prev is not None else ""
            reason = (
                f"{metric_column} at {dimension_column}='{dim_val}' is {obs:,.2f} "
                f"(median {median_val:,.2f}, z={effective_z:+.2f}{prev_note})."
            )
            findings.append(
                AnomalyFinding(
                    dimension_value=dim_val,
                    metric_column=metric_column,
                    observed_value=round(obs, 4),
                    baseline_mean=round(mean_val, 4),
                    baseline_median=round(median_val, 4),
                    z_score=round(effective_z, 3),
                    pct_change_from_prev=pct_prev,
                    direction=direction,
                    severity=severity,  # type: ignore[arg-type]
                    reason=reason,
                )
            )

    findings.sort(key=lambda f: math.fabs(f.z_score), reverse=True)
    baseline_stats = {
        "count": float(len(values)),
        "mean": round(mean_val, 4),
        "median": round(median_val, 4),
        "stdev": round(stdev_val, 4),
        "iqr_lower": round(lower_fence, 4),
        "iqr_upper": round(upper_fence, 4),
    }
    return findings, baseline_stats
