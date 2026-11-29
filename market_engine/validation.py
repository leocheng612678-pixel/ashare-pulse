from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .indicators import calculate_indicators
from .regime import classify_regime
from .signals import build_signal


def _engine_dir(base_dir: Path) -> Path:
    path = base_dir / "data" / "market_engine"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _snapshot_path(
    base_dir: Path, trade_date: str, config_hash: str
) -> Path:
    return (
        _engine_dir(base_dir)
        / "snapshots"
        / f"{trade_date}__{config_hash[:12]}.json"
    )


def load_cached_snapshot(
    base_dir: Path,
    canonical: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any] | None:
    trade_date = canonical.get("trade_date")
    if not trade_date:
        return None
    path = _snapshot_path(
        base_dir, trade_date, config["_config_hash"]
    )
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        payload.get("input_hash") == canonical.get("input_hash")
        and payload.get("config_hash") == config["_config_hash"]
    ):
        return payload
    return None


def _node_snapshot(
    base_dir: Path, trade_date: str, config_hash: str
) -> dict[str, Any] | None:
    direct = _snapshot_path(base_dir, trade_date, config_hash)
    if direct.is_file():
        try:
            return json.loads(direct.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    candidates = sorted(
        (_engine_dir(base_dir) / "snapshots").glob(
            f"{trade_date}__*.json"
        )
    )
    for path in reversed(candidates):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if payload.get("config_hash") == config_hash:
            return payload
    return None


def node_validation(
    base_dir: Path, config: dict[str, Any]
) -> dict[str, Any]:
    validation = config["validation"]
    node_dates = list(validation.get("node_dates") or [])
    expected_map = validation.get("node_expected") or {}
    results: list[dict[str, Any]] = []
    hits = 0
    evaluated = 0
    for trade_date in node_dates:
        expected = expected_map.get(trade_date) or {}
        expected_stage = expected.get("stage")
        expected_direction = expected.get("direction")
        snapshot = _node_snapshot(
            base_dir, trade_date, config["_config_hash"]
        )
        if not snapshot:
            results.append(
                {
                    "trade_date": trade_date,
                    "status": "missing",
                    "hit": None,
                    "expected": expected,
                    "message": "尚无该节点的时点快照，不能用未来数据补算。",
                }
            )
            continue
        actual_stage = (snapshot.get("regime") or {}).get("stage")
        actual_direction = (snapshot.get("signal") or {}).get(
            "direction"
        )
        if expected_stage is None and expected_direction is None:
            results.append(
                {
                    "trade_date": trade_date,
                    "status": "pending_expected",
                    "hit": None,
                    "expected": expected,
                    "actual": {
                        "stage": actual_stage,
                        "direction": actual_direction,
                    },
                    "message": "快照已存在，等待在配置中填写人工确认的预期。",
                }
            )
            continue
        evaluated += 1
        stage_hit = (
            expected_stage is None or expected_stage == actual_stage
        )
        direction_hit = (
            expected_direction is None
            or expected_direction == actual_direction
        )
        hit = stage_hit and direction_hit
        hits += int(hit)
        results.append(
            {
                "trade_date": trade_date,
                "status": "evaluated",
                "hit": hit,
                "expected": expected,
                "actual": {
                    "stage": actual_stage,
                    "direction": actual_direction,
                },
                "message": "命中" if hit else "未命中",
            }
        )
    minimum = int(validation.get("minimum_node_hits", 3))
    if evaluated == 0:
        gate_status = "not_evaluated"
    else:
        gate_status = "pass" if hits >= minimum else "fail"
    return {
        "gate_status": gate_status,
        "minimum_hits": minimum,
        "evaluated": evaluated,
        "hits": hits,
        "missing": sum(
            item["status"] == "missing" for item in results
        ),
        "pending_expected": sum(
            item["status"] == "pending_expected" for item in results
        ),
        "nodes": results,
        "instruction": (
            "命中少于阈值时先检查数据口径；配置预期为空时不得回填未来数据。"
        ),
    }


def _max_drawdown(returns: list[float]) -> float:
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for daily_return in returns:
        equity *= 1 + daily_return / 100
        peak = max(peak, equity)
        drawdown = (equity / peak - 1) * 100
        worst = min(worst, drawdown)
    return worst


def apply_auto_stop(
    base_dir: Path,
    canonical: dict[str, Any],
    config: dict[str, Any],
    signal: dict[str, Any],
) -> None:
    history_path = _engine_dir(base_dir) / "signals.json"
    try:
        rows = json.loads(history_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    rows = [
        row
        for row in rows
        if row.get("config_hash") == config["_config_hash"]
        and row.get("trade_date") != canonical.get("trade_date")
    ]
    rows.sort(key=lambda row: row.get("trade_date") or "")
    closes = {
        row["date"]: row.get("index_close")
        for row in canonical["daily"]
        if row.get("index_close") is not None
    }
    dates = sorted(closes)
    threshold = float(
        config["validation"].get("hit_return_threshold_pct", 0.01)
    )
    neutral_band = float(
        config["validation"].get("neutral_band_pct", 0.5)
    )
    invalid_streak = 0
    for row in reversed(rows):
        trade_date = row.get("trade_date")
        if trade_date not in dates:
            break
        position = dates.index(trade_date)
        if position + 1 >= len(dates):
            break
        current_close = closes[dates[position]]
        next_close = closes[dates[position + 1]]
        next_return = (next_close / current_close - 1) * 100
        direction = row.get("direction")
        invalid = (
            (direction == "risk_on" and next_return < -threshold)
            or (direction == "risk_off" and next_return > threshold)
            or (
                direction == "neutral"
                and abs(next_return) > neutral_band
            )
        )
        if not invalid:
            break
        invalid_streak += 1
    limit = int(
        config["constraints"].get("auto_stop_after_invalidations", 3)
    )
    triggered = invalid_streak >= limit
    signal["constraints"]["auto_stop"].update(
        {
            "invalid_streak": invalid_streak,
            "triggered": triggered,
        }
    )
    if triggered:
        signal["constraints"]["max_position_pct"] = 0
        signal["constraints"]["hard_stop"] = True
        signal["reasons"].append(
            f"连续{invalid_streak}次信号在实际下一交易日失效，"
            "按固定规则暂停仓位输出。"
        )


def _track_returns(
    canonical: dict[str, Any],
    config: dict[str, Any],
    *,
    apply_stage_gate: bool,
) -> dict[str, Any]:
    daily = canonical["daily"]
    minimum_rows = int(
        config["validation"].get("minimum_backtest_days", 30)
    )
    if len(daily) <= minimum_rows:
        return {
            "available": False,
            "reason": f"需要至少{minimum_rows + 1}日样本，目前{len(daily)}日。",
            "total_return_pct": None,
            "max_drawdown_pct": None,
            "hit_rate_pct": None,
            "samples": max(0, len(daily) - 1),
        }
    returns: list[float] = []
    equity_curve: list[dict[str, Any]] = []
    equity = 1.0
    hits = 0
    samples = 0
    decided_samples = 0
    start = min(minimum_rows - 1, len(daily) - 2)
    hit_threshold = float(
        config["validation"].get("hit_return_threshold_pct", 0.01)
    )
    neutral_band = float(
        config["validation"].get("neutral_band_pct", 0.5)
    )
    for index in range(start, len(daily) - 1):
        prefix = {**canonical, "daily": daily[: index + 1]}
        indicators = calculate_indicators(prefix, config)
        regime = classify_regime(prefix, config)
        signal = build_signal(
            prefix,
            indicators,
            regime,
            config,
            apply_stage_gate=apply_stage_gate,
        )
        current_close = daily[index].get("index_close")
        next_close = daily[index + 1].get("index_close")
        if not current_close or not next_close:
            continue
        next_return = (next_close / current_close - 1) * 100
        exposure = (
            float(signal["constraints"]["max_position_pct"]) / 100
        )
        daily_return = next_return * exposure
        returns.append(daily_return)
        equity *= 1 + daily_return / 100
        equity_curve.append(
            {
                "date": daily[index]["date"],
                "next_date": daily[index + 1]["date"],
                "equity": round(equity, 6),
                "daily_return_pct": round(daily_return, 4),
                "exposure_pct": round(exposure * 100, 2),
                "direction": signal["direction"],
                "stage": regime["stage"],
                "score": signal["score"],
            }
        )
        direction = signal["direction"]
        if direction != "unknown":
            decided_samples += 1
            if direction == "risk_on":
                hits += int(next_return > hit_threshold)
            elif direction == "risk_off":
                hits += int(next_return < -hit_threshold)
            else:
                hits += int(abs(next_return) <= neutral_band)
        samples += 1
    total_return = 1.0
    for item in returns:
        total_return *= 1 + item / 100
    return {
        "available": samples > 0,
        "reason": None if samples else "指数收盘序列不足。",
        "total_return_pct": round((total_return - 1) * 100, 3),
        "max_drawdown_pct": round(_max_drawdown(returns), 3),
        "hit_rate_pct": (
            round(hits / decided_samples * 100, 2)
            if decided_samples
            else None
        ),
        "samples": samples,
        "decided_samples": decided_samples,
        "equity_curve": equity_curve,
    }


def compare_stage_filter(
    canonical: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any]:
    gated = _track_returns(
        canonical, config, apply_stage_gate=True
    )
    ungated = _track_returns(
        canonical, config, apply_stage_gate=False
    )
    enabled = bool(
        config["validation"].get("antifragility_enabled", True)
    )
    status = "not_evaluated"
    filter_gain = None
    if gated.get("available") and ungated.get("available"):
        filter_gain = round(
            float(gated["total_return_pct"])
            - float(ungated["total_return_pct"]),
            3,
        )
        if not enabled:
            status = "disabled"
        elif filter_gain >= 0:
            status = "pass"
        else:
            status = "fail"
    return {
        "status": status,
        "antifragility_enabled": enabled,
        "filter_gain_pct": filter_gain,
        "gated": gated,
        "ungated": ungated,
        "interpretation": (
            "关闭阶段过滤器后收益反而更高，过滤器没有证明实际作用。"
            if status == "fail"
            else (
                "启用阶段过滤器后收益不劣于关闭状态。"
                if status == "pass"
                else "历史样本不足，等待积累后自动评估。"
            )
        ),
    }


def validate_payload(
    payload: dict[str, Any], config: dict[str, Any]
) -> None:
    for key in (
        "trade_date",
        "config_hash",
        "input_hash",
        "regime",
        "indicators",
        "signal",
        "constraints",
        "backtest",
    ):
        if key not in payload:
            raise ValueError(f"信号输出缺少字段：{key}")
    signal = payload["signal"]
    if signal.get("direction") not in (
        "risk_on",
        "neutral",
        "risk_off",
        "unknown",
    ):
        raise ValueError("信号方向不在允许枚举内")
    minimum_reasons = int(config["signal"].get("minimum_reason_count", 2))
    if len(signal.get("reasons") or []) < minimum_reasons:
        raise ValueError("信号缺少足够归因，拒绝输出")
    if len(payload.get("indicators") or []) != 8:
        raise ValueError("指标层必须输出8个指标")


def persist_snapshot(
    base_dir: Path, payload: dict[str, Any]
) -> None:
    engine_dir = _engine_dir(base_dir)
    snapshot_path = _snapshot_path(
        base_dir,
        str(payload["trade_date"]),
        str(payload["config_hash"]),
    )
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    )
    snapshot_path.write_text(serialized, encoding="utf-8")
    (engine_dir / "latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    history_path = engine_dir / "signals.json"
    try:
        rows = json.loads(history_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    rows = [
        row
        for row in rows
        if not (
            row.get("trade_date") == payload["trade_date"]
            and row.get("config_hash") == payload["config_hash"]
        )
    ]
    rows.append(
        {
            "trade_date": payload["trade_date"],
            "config_hash": payload["config_hash"],
            "input_hash": payload["input_hash"],
            "stage": payload["regime"]["stage"],
            "direction": payload["signal"]["direction"],
            "score": payload["signal"]["score"],
            "confidence": payload["signal"]["confidence"],
            "max_position_pct": payload["constraints"]["max_position_pct"],
            "reasons": payload["signal"]["reasons"],
        }
    )
    history_path.write_text(
        json.dumps(rows[-500:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    storage_name = "json"
    try:
        import duckdb  # type: ignore

        connection = duckdb.connect(
            str(engine_dir / "market_engine.duckdb")
        )
        try:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS engine_snapshots (
                    trade_date VARCHAR,
                    config_hash VARCHAR,
                    input_hash VARCHAR,
                    generated_at VARCHAR,
                    payload_json VARCHAR,
                    PRIMARY KEY (trade_date, config_hash)
                )
                """
            )
            connection.execute(
                "DELETE FROM engine_snapshots "
                "WHERE trade_date=? AND config_hash=?",
                [payload["trade_date"], payload["config_hash"]],
            )
            connection.execute(
                "INSERT INTO engine_snapshots VALUES (?, ?, ?, ?, ?)",
                [
                    payload["trade_date"],
                    payload["config_hash"],
                    payload["input_hash"],
                    payload.get("generated_at"),
                    serialized,
                ],
            )
            storage_name = "json+duckdb"
        finally:
            connection.close()
    except Exception:
        pass
    payload["storage"] = storage_name
