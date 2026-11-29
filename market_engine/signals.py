from __future__ import annotations

from typing import Any


def _direction_from_score(
    score: float, config: dict[str, Any]
) -> tuple[str, str]:
    signal_config = config["signal"]
    if score >= float(signal_config.get("risk_on_threshold", 0.22)):
        return "risk_on", "偏多"
    if score <= float(signal_config.get("risk_off_threshold", -0.22)):
        return "risk_off", "偏空"
    return "neutral", "中性"


def build_signal(
    canonical: dict[str, Any],
    indicators: list[dict[str, Any]],
    regime: dict[str, Any],
    config: dict[str, Any],
    *,
    apply_stage_gate: bool,
) -> dict[str, Any]:
    gate_active = bool(
        apply_stage_gate and not regime.get("short_term_enabled", False)
    )
    weighted: list[dict[str, Any]] = []
    filtered_short_term: list[str] = []
    for item in indicators:
        if not item.get("available") or item.get("score") is None:
            continue
        if gate_active and item.get("short_term"):
            filtered_short_term.append(item["name"])
            continue
        weight = float(item.get("weight") or 0)
        if weight <= 0:
            continue
        contribution = float(item["score"]) * weight
        weighted.append(
            {
                "key": item["key"],
                "name": item["name"],
                "score": item["score"],
                "weight": weight,
                "contribution": contribution,
                "reason": item["reason"],
            }
        )

    total_weight = sum(item["weight"] for item in weighted)
    score = (
        sum(item["contribution"] for item in weighted) / total_weight
        if total_weight
        else 0.0
    )
    available_count = len(weighted)
    required_count = int(
        config["signal"].get("minimum_available_indicators", 5)
    )
    data_quality = canonical.get("data_quality") or {}
    if available_count < required_count or not data_quality.get("ok", False):
        direction, direction_name = "unknown", "数据不足"
    else:
        direction, direction_name = _direction_from_score(score, config)

    weighted.sort(key=lambda item: abs(item["contribution"]), reverse=True)
    reason_limit = int(config["signal"].get("max_primary_reasons", 5))
    reasons = [item["reason"] for item in weighted[:reason_limit]]
    reasons.extend(regime.get("reasons", [])[:2])
    if gate_active:
        reasons.append(
            "趋势阶段票数不足，"
            + (
                f"暂不使用{'、'.join(filtered_short_term)}等短线指标。"
                if filtered_short_term
                else "短线指标权重已屏蔽。"
            )
        )
    if not reasons:
        reasons.append("所有可用指标均接近中性，且历史样本不足。")

    positive_weight = sum(
        item["weight"] for item in weighted if item["score"] > 0
    )
    negative_weight = sum(
        item["weight"] for item in weighted if item["score"] < 0
    )
    agreement = (
        max(positive_weight, negative_weight) / total_weight
        if total_weight
        else 0.0
    )
    data_completeness = min(
        1.0, available_count / max(1, len(indicators))
    )
    confidence = round(
        100
        * (
            data_completeness
            * float(config["signal"].get("confidence_data_weight", 0.55))
            + agreement
            * float(config["signal"].get("confidence_agreement_weight", 0.45))
        )
    )
    if not data_quality.get("history_ready", False):
        confidence = min(
            confidence,
            int(
                config["signal"].get(
                    "confidence_cap_history_not_ready", 45
                )
            ),
        )
    if int(regime.get("available_votes", 3)) < 3:
        confidence = min(
            confidence,
            int(
                config["signal"].get(
                    "confidence_cap_regime_incomplete", 35
                )
            ),
        )
    if regime.get("stage") == "early":
        confidence = min(
            confidence,
            int(
                config["signal"].get(
                    "confidence_cap_early_stage", 55
                )
            ),
        )
    if direction == "unknown":
        confidence = min(confidence, 35)

    status_by_key = {item["key"]: item["status"] for item in indicators}
    trend_positive = status_by_key.get("index_trend") == "positive"
    trend_negative = status_by_key.get("index_trend") == "negative"
    flow_positive = any(
        status_by_key.get(key) == "positive"
        for key in ("main_flow_intensity", "advance_decline_balance")
    )
    flow_negative = any(
        status_by_key.get(key) == "negative"
        for key in ("main_flow_intensity", "advance_decline_balance")
    )
    divergence = (trend_positive and flow_negative) or (
        trend_negative and flow_positive
    )

    cap_map = config["constraints"].get("position_cap_pct") or {}
    cap = float(cap_map.get(direction, 0))
    divergence_multiplier = float(
        config["constraints"].get("divergence_position_multiplier", 0.5)
    )
    divergence_halved = bool(divergence and direction != "unknown")
    if divergence_halved:
        cap *= divergence_multiplier
        reasons.append(
            f"指数趋势与资金/广度方向背离，仓位上限减半至{cap:.0f}%。"
        )
    if direction == "unknown":
        cap = 0
        reasons.append("数据质量或可用指标不达标，暂停输出仓位信号。")

    minimum_reasons = int(config["signal"].get("minimum_reason_count", 2))
    if len(reasons) < minimum_reasons:
        raise ValueError("信号缺少足够归因，拒绝输出。")

    return {
        "direction": direction,
        "direction_name": direction_name,
        "score": round(score, 4),
        "confidence": confidence,
        "reasons": reasons,
        "attribution": weighted,
        "filtered_short_term": filtered_short_term,
        "stage_gate_applied": apply_stage_gate,
        "constraints": {
            "max_position_pct": round(max(0, cap), 1),
            "divergence_detected": divergence,
            "divergence_halved": divergence_halved,
            "hard_stop": direction == "unknown",
            "auto_stop": {
                "enabled": True,
                "limit": int(
                    config["constraints"].get(
                        "auto_stop_after_invalidations", 3
                    )
                ),
                "invalid_streak": 0,
                "triggered": False,
            },
        },
    }
