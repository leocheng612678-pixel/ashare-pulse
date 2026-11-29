from __future__ import annotations

import math
from typing import Any, Callable


def _clip(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _status(
    score: float | None,
    positive: float,
    negative: float,
) -> str:
    if score is None:
        return "unavailable"
    if score >= positive:
        return "positive"
    if score <= negative:
        return "negative"
    return "neutral"


def _indicator(
    key: str,
    name: str,
    value: float | None,
    score: float | None,
    reason: str,
    config: dict[str, Any],
    *,
    display: str | None = None,
    available: bool = True,
) -> dict[str, Any]:
    item_config = (config.get("indicators") or {}).get(key) or {}
    return {
        "key": key,
        "name": name,
        "value": None if value is None else round(value, 6),
        "display": display if display is not None else "--",
        "score": None if score is None else round(_clip(score), 4),
        "status": (
            "unavailable"
            if not available
            else _status(
                score,
                float(
                    (config.get("status_thresholds") or {}).get(
                        "positive", 0.12
                    )
                ),
                float(
                    (config.get("status_thresholds") or {}).get(
                        "negative", -0.12
                    )
                ),
            )
        ),
        "available": available,
        "required": not bool(item_config.get("short_term", False)),
        "short_term": bool(item_config.get("short_term", False)),
        "weight": float(item_config.get("weight", 0)),
        "reason": reason,
    }


def _ad_line(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    rows = [row for row in daily if row.get("up") is not None]
    days = int((config["indicators"]["ad_line"]).get("direction_days", 5))
    if len(rows) < 2:
        return _indicator(
            "ad_line",
            "AD线斜率",
            None,
            None,
            "历史涨跌家数不足，AD线无法计算。",
            config,
            available=False,
        )
    recent = rows[-days:]
    changes = [float(row["up"] - row["down"]) for row in recent]
    denominator = sum(float(row["up"] + row["down"]) for row in recent)
    delta = sum(changes)
    ratio = delta / denominator if denominator else 0.0
    scale = float(
        config["indicators"]["ad_line"].get("normalization_scale", 0.035)
    )
    score = _clip(ratio / scale)
    direction = "走强" if delta > 0 else ("走弱" if delta < 0 else "走平")
    return _indicator(
        "ad_line",
        "AD线斜率",
        ratio,
        score,
        f"最近{len(recent)}个样本AD线累计变化{delta:+.0f}家，{direction}。",
        config,
        display=f"{delta:+.0f}家 / {len(recent)}日",
    )


def _trin(daily: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    value = daily[-1].get("trin") if daily else None
    if value is None:
        return _indicator(
            "trin",
            "TRIN/ARMS",
            None,
            None,
            "TRIN/ARMS缺失。",
            config,
            available=False,
        )
    item = config["indicators"]["trin"]
    neutral = float(item.get("neutral", 1.0))
    scale = float(item.get("normalization_scale", 0.45))
    score = _clip((neutral - float(value)) / scale)
    interpretation = (
        "上涨方向成交量效率更高"
        if value < float(item.get("bullish_below", 0.8))
        else (
            "下跌方向成交量效率更高"
            if value > float(item.get("bearish_above", 1.2))
            else "涨跌量能接近平衡"
        )
    )
    return _indicator(
        "trin",
        "TRIN/ARMS",
        float(value),
        score,
        f"TRIN/ARMS={float(value):.3f}，{interpretation}。",
        config,
        display=f"{float(value):.3f}",
    )


def _advance_balance(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    value = daily[-1].get("advance_ratio") if daily else None
    if value is None:
        return _indicator(
            "advance_decline_balance",
            "涨跌家数差",
            None,
            None,
            "涨跌家数缺失。",
            config,
            available=False,
        )
    balance = (float(value) - 0.5) * 2
    latest = daily[-1]
    return _indicator(
        "advance_decline_balance",
        "涨跌家数差",
        balance,
        balance,
        f"上涨{latest['up']}家、下跌{latest['down']}家，"
        f"上涨占比{float(value) * 100:.1f}%。",
        config,
        display=f"{float(value) * 100:.1f}%上涨",
    )


def _limit_balance(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    if not daily or daily[-1].get("limit_up") is None:
        return _indicator(
            "limit_balance",
            "涨跌停强弱",
            None,
            None,
            "涨跌停数据缺失。",
            config,
            available=False,
        )
    latest = daily[-1]
    up = float(latest["limit_up"])
    down = float(latest["limit_down"])
    denominator = up + down
    balance = (up - down) / denominator if denominator else 0.0
    scale = float(
        config["indicators"]["limit_balance"].get(
            "normalization_scale", 0.25
        )
    )
    return _indicator(
        "limit_balance",
        "涨跌停强弱",
        balance,
        _clip(balance / scale),
        f"涨停{int(up)}家、跌停{int(down)}家，"
        f"涨跌停净差{int(up - down):+d}家。",
        config,
        display=f"涨停{int(up)} / 跌停{int(down)}",
    )


def _index_trend(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    if not daily:
        return _indicator(
            "index_trend",
            "指数趋势",
            None,
            None,
            "指数数据缺失。",
            config,
            available=False,
        )
    latest = daily[-1]
    close = latest.get("index_close")
    ma20 = latest.get("ma20")
    if close is not None and ma20:
        distance = (float(close) / float(ma20) - 1) * 100
        basis = "20日线"
    else:
        distance = latest.get("return_20d")
        basis = "20日动量"
    if distance is None:
        return _indicator(
            "index_trend",
            "指数趋势",
            None,
            None,
            "指数趋势样本不足。",
            config,
            available=False,
        )
    scale = float(
        config["indicators"]["index_trend"].get(
            "normalization_scale_pct", 2.5
        )
    )
    direction = "上方" if distance >= 0 else "下方"
    return _indicator(
        "index_trend",
        "指数趋势",
        float(distance),
        _clip(float(distance) / scale),
        f"沪深300相对{basis}{direction}{abs(float(distance)):.2f}%。",
        config,
        display=f"{float(distance):+.2f}%",
    )


def _turnover_intensity(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    if not daily:
        return _indicator(
            "turnover_intensity",
            "成交活跃度",
            None,
            None,
            "成交额数据缺失。",
            config,
            available=False,
        )
    latest = daily[-1]
    ratio = latest.get("turnover_vs_20d")
    if ratio is None:
        values = [
            float(row["turnover"])
            for row in daily[-21:]
            if row.get("turnover") is not None
        ]
        ratio = (
            values[-1] / (sum(values) / len(values))
            if len(values) >= 2
            else None
        )
    if ratio is None:
        return _indicator(
            "turnover_intensity",
            "成交活跃度",
            None,
            None,
            "20日成交均值样本不足。",
            config,
            available=False,
        )
    item = config["indicators"]["turnover_intensity"]
    low = float(item.get("low_threshold", 0.75))
    high = float(item.get("high_threshold", 1.5))
    edge_penalty = float(item.get("edge_penalty", -0.1))
    score = edge_penalty if ratio < low or ratio > high else 0.0
    label = "偏冷" if ratio < low else ("偏热" if ratio > high else "正常")
    return _indicator(
        "turnover_intensity",
        "成交活跃度",
        float(ratio),
        score,
        f"成交额为20日均值的{float(ratio) * 100:.0f}%，活跃度{label}。",
        config,
        display=f"20日均值 × {float(ratio):.2f}",
    )


def _main_flow(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    rows = [
        row
        for row in daily[-5:]
        if row.get("main_net") is not None and row.get("turnover")
    ]
    if not rows:
        return _indicator(
            "main_flow_intensity",
            "大单资金强度",
            None,
            None,
            "大单资金数据缺失。",
            config,
            available=False,
        )
    total_main = sum(float(row["main_net"]) for row in rows)
    total_turnover = sum(float(row["turnover"]) for row in rows)
    intensity = total_main / total_turnover * 100 if total_turnover else 0.0
    scale = float(
        config["indicators"]["main_flow_intensity"].get(
            "normalization_scale_pct", 2.0
        )
    )
    direction = "净流入" if total_main >= 0 else "净流出"
    return _indicator(
        "main_flow_intensity",
        "大单资金强度",
        intensity,
        _clip(intensity / scale),
        f"近{len(rows)}日大单资金{direction}{abs(total_main) / 1e8:.1f}亿元，"
        f"占同期成交额{intensity:+.2f}%。",
        config,
        display=f"{intensity:+.2f}%",
    )


def _if_basis(
    daily: list[dict[str, Any]], config: dict[str, Any]
) -> dict[str, Any]:
    value = daily[-1].get("if_basis_pct") if daily else None
    if value is None:
        return _indicator(
            "if_basis",
            "IF基差",
            None,
            None,
            "IF基差数据缺失。",
            config,
            available=False,
        )
    scale = float(
        config["indicators"]["if_basis"].get(
            "normalization_scale_pct", 1.5
        )
    )
    word = "升水" if value >= 0 else "贴水"
    return _indicator(
        "if_basis",
        "IF基差",
        float(value),
        _clip(float(value) / scale),
        f"IF主连相对沪深300{word}{abs(float(value)):.2f}%。",
        config,
        display=f"{float(value):+.2f}%",
    )


def calculate_indicators(
    canonical: dict[str, Any], config: dict[str, Any]
) -> list[dict[str, Any]]:
    daily = canonical["daily"]
    builders: list[Callable[[], dict[str, Any]]] = [
        lambda: _ad_line(daily, config),
        lambda: _trin(daily, config),
        lambda: _advance_balance(daily, config),
        lambda: _limit_balance(daily, config),
        lambda: _index_trend(daily, config),
        lambda: _turnover_intensity(daily, config),
        lambda: _main_flow(daily, config),
        lambda: _if_basis(daily, config),
    ]
    return [builder() for builder in builders]
