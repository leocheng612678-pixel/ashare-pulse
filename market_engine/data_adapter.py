from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _number(value: Any) -> float | None:
    try:
        result = float(value)
        if math.isnan(result) or math.isinf(result):
            return None
        return result
    except (TypeError, ValueError):
        return None


def _last_capital(snapshot: dict[str, Any]) -> dict[str, Any]:
    rows = (snapshot.get("capital") or {}).get("history") or []
    return rows[-1] if rows else {}


def _if_future(snapshot: dict[str, Any]) -> dict[str, Any]:
    return next(
        (
            item
            for item in snapshot.get("futures") or []
            if item.get("code") == "IF"
        ),
        {},
    )


def _canonical_row(snapshot: dict[str, Any]) -> dict[str, Any]:
    trade_date = str(snapshot.get("trade_date") or "")
    trend = (snapshot.get("technicals") or {}).get("trend") or {}
    breadth = snapshot.get("breadth") or {}
    capital = _last_capital(snapshot)
    future = _if_future(snapshot)
    strategy_metrics = (snapshot.get("strategy") or {}).get("metrics") or {}
    up = _number(breadth.get("up"))
    down = _number(breadth.get("down"))
    total_breadth = (
        (up or 0) + (down or 0) + (_number(breadth.get("flat")) or 0)
    )
    advance_ratio = (
        (up or 0) / total_breadth if total_breadth > 0 else None
    )
    return {
        "date": trade_date,
        "index_code": trend.get("code") or "000300",
        "index_close": _number(trend.get("close")),
        "index_change_pct": _number(trend.get("change_pct")),
        "ma20": _number(trend.get("ma20")),
        "ma60": _number(trend.get("ma60")),
        "return_20d": _number(trend.get("return_20d")),
        "up": int(up) if up is not None else None,
        "down": int(down) if down is not None else None,
        "flat": int(_number(breadth.get("flat")) or 0),
        "advance_ratio": advance_ratio,
        "limit_up": int(_number(breadth.get("limit_up")) or 0),
        "limit_down": int(_number(breadth.get("limit_down")) or 0),
        "trin": _number(breadth.get("arms")),
        "turnover": _number((snapshot.get("technicals") or {}).get("turnover"))
        or _number(breadth.get("total_amount")),
        "turnover_vs_20d": _number(strategy_metrics.get("turnover_vs_20d")),
        "main_net": _number(capital.get("main")),
        "if_basis_pct": _number(future.get("basis_pct")),
    }


def build_canonical_data(
    snapshot: dict[str, Any],
    history: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    rows_by_date: dict[str, dict[str, Any]] = {}
    for item in [*history, snapshot]:
        if not isinstance(item, dict) or not item.get("trade_date"):
            continue
        row = _canonical_row(item)
        rows_by_date[row["date"]] = row
    daily = [rows_by_date[key] for key in sorted(rows_by_date)]
    minimum_rows = int(
        (config.get("data_rules") or {}).get("minimum_history_rows", 20)
    )
    field_counts = {
        "index": sum(row["index_close"] is not None for row in daily),
        "breadth": sum(row["up"] is not None for row in daily),
        "trin": sum(row["trin"] is not None for row in daily),
        "capital": sum(row["main_net"] is not None for row in daily),
        "turnover": sum(row["turnover"] is not None for row in daily),
        "basis": sum(row["if_basis_pct"] is not None for row in daily),
    }
    required_fields = (
        config.get("data_rules", {}).get("required_fields")
        or list(field_counts)
    )
    data_quality = {
        "ok": all(
            field_counts.get(key, 0) > 0 for key in required_fields
        ),
        "row_count": len(daily),
        "minimum_rows": minimum_rows,
        "history_ready": len(daily) >= minimum_rows,
        "field_counts": field_counts,
        "required_fields": required_fields,
        "missing": [
            key
            for key, count in field_counts.items()
            if count == 0 and key in required_fields
        ],
    }
    serialized = json.dumps(
        daily, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return {
        "trade_date": daily[-1]["date"] if daily else None,
        "generated_at": snapshot.get("generated_at"),
        "daily": daily,
        "data_quality": data_quality,
        "config_hash": config["_config_hash"],
        "input_hash": hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
        "data_rules": config.get("data_rules") or {},
    }
