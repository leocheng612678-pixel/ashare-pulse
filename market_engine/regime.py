from __future__ import annotations

from typing import Any


def _ad_direction_vote(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    required = int(config["regime"].get("ad_direction_days", 5))
    rows = [row for row in daily if row.get("up") is not None]
    if len(rows) < required:
        return {
            "key": "ad_direction",
            "passed": False,
            "available": False,
            "value": len(rows),
            "reason": f"AD方向需要连续{required}日样本，目前仅{len(rows)}日。",
        }
    signs = [
        1 if row["up"] > row["down"] else (-1 if row["down"] > row["up"] else 0)
        for row in rows[-required:]
    ]
    last = signs[-1]
    count = 0
    for sign in reversed(signs):
        if sign != last:
            break
        count += 1
    passed = last != 0 and count >= required
    word = "上涨家数占优" if last > 0 else ("下跌家数占优" if last < 0 else "持平")
    return {
        "key": "ad_direction",
        "passed": passed,
        "available": True,
        "value": count,
        "reason": f"AD线连续{count}日{word}，阈值{required}日。",
    }


def _index_amplitude_vote(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    lookback = int(config["regime"].get("lookback_days", 20))
    rows = [row for row in daily if row.get("index_close") is not None]
    minimum_sample = int(
        config["regime"].get("minimum_vote_sample_days", 5)
    )
    required = min(lookback, minimum_sample)
    if len(rows) < required:
        return {
            "key": "index_amplitude",
            "passed": False,
            "available": False,
            "value": None,
            "reason": f"指数累计幅度需要至少{required}日样本。",
        }
    sample = rows[-lookback:]
    cumulative = (sample[-1]["index_close"] / sample[0]["index_close"] - 1) * 100
    threshold = float(
        config["regime"].get("index_cumulative_return_pct", 6.0)
    )
    passed = abs(cumulative) >= threshold
    return {
        "key": "index_amplitude",
        "passed": passed,
        "available": True,
        "value": round(cumulative, 4),
        "reason": f"指数近{len(sample)}日累计{cumulative:+.2f}%，"
        f"阈值±{threshold:.2f}%。",
    }


def _breadth_decay_vote(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    lookback = int(config["regime"].get("breadth_decay_lookback_days", 20))
    rows = [row for row in daily if row.get("advance_ratio") is not None]
    minimum_sample = int(
        config["regime"].get("minimum_vote_sample_days", 5)
    )
    required = min(lookback, minimum_sample)
    if len(rows) < required:
        return {
            "key": "breadth_decay",
            "passed": False,
            "available": False,
            "value": None,
            "reason": f"宽广度衰减需要至少{required}日样本。",
        }
    sample = rows[-lookback:]
    peak = max(float(row["advance_ratio"]) for row in sample)
    current = float(sample[-1]["advance_ratio"])
    decay = max(0.0, (peak - current) * 100)
    threshold = float(config["regime"].get("breadth_decay_points", 15.0))
    return {
        "key": "breadth_decay",
        "passed": decay >= threshold,
        "available": True,
        "value": round(decay, 4),
        "reason": f"上涨占比较阶段高点回落{decay:.1f}个百分点，"
        f"阈值{threshold:.1f}个百分点。",
    }


def classify_regime(
    canonical: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any]:
    daily = canonical["daily"]
    votes = [
        _ad_direction_vote(daily, config),
        _index_amplitude_vote(daily, config),
        _breadth_decay_vote(daily, config),
    ]
    vote_count = sum(1 for vote in votes if vote["passed"])
    available = sum(1 for vote in votes if vote.get("available", True))
    minimum = int(config["regime"].get("minimum_votes", 2))
    late_votes = int(config["regime"].get("late_stage_votes", 3))
    if vote_count < minimum:
        stage = "early"
        stage_name = "早期阶段"
    elif vote_count >= late_votes:
        stage = "late"
        stage_name = "中后段"
    else:
        stage = "middle"
        stage_name = "中段"
    short_term_enabled = stage in ("middle", "late")
    reasons = [vote["reason"] for vote in votes]
    reasons.append(
        f"三票中命中{vote_count}票，"
        f"{'启用' if short_term_enabled else '屏蔽'}短线指标。"
    )
    return {
        "stage": stage,
        "stage_name": stage_name,
        "vote_count": vote_count,
        "available_votes": available,
        "required_votes": minimum,
        "short_term_enabled": short_term_enabled,
        "votes": votes,
        "reasons": reasons,
    }
