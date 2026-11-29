from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .config import load_config
from .data_adapter import build_canonical_data
from .indicators import calculate_indicators
from .regime import classify_regime
from .signals import build_signal
from .validation import (
    apply_auto_stop,
    compare_stage_filter,
    load_cached_snapshot,
    node_validation,
    persist_snapshot,
    validate_payload,
)


def _load_yearly_backtest(
    base_dir: Path, config: dict[str, Any]
) -> tuple[dict[str, Any] | None, str]:
    path = base_dir / "data" / "backtest" / "yearly_backtest.json"
    if not path.is_file():
        return None, ""
    try:
        raw = path.read_text(encoding="utf-8")
        report = json.loads(raw)
    except (OSError, ValueError, TypeError):
        return None, ""
    if report.get("config_hash") != config["_config_hash"]:
        return None, hashlib.sha256(raw.encode("utf-8")).hexdigest()
    comparison = report.get("comparison") or {}
    gated = comparison.get("gated") or {}
    ungated = comparison.get("ungated") or {}
    summary = {
        "period": report.get("period"),
        "coverage": report.get("coverage"),
        "baseline_index_return_pct": report.get(
            "baseline_index_return_pct"
        ),
        "filter_status": comparison.get("status"),
        "filter_gain_pct": comparison.get("filter_gain_pct"),
        "gated": {
            key: gated.get(key)
            for key in (
                "total_return_pct",
                "max_drawdown_pct",
                "hit_rate_pct",
                "samples",
                "decided_samples",
            )
        },
        "ungated": {
            key: ungated.get(key)
            for key in (
                "total_return_pct",
                "max_drawdown_pct",
                "hit_rate_pct",
                "samples",
                "decided_samples",
            )
        },
        "notice": report.get("notice"),
        "generated_at": report.get("generated_at"),
    }
    return summary, hashlib.sha256(raw.encode("utf-8")).hexdigest()


def run_market_engine(
    snapshot: dict[str, Any],
    history: list[dict[str, Any]],
    *,
    base_dir: Path,
) -> dict[str, Any]:
    config = load_config(base_dir)
    canonical = build_canonical_data(snapshot, history, config)
    yearly_backtest, yearly_hash = _load_yearly_backtest(
        base_dir, config
    )
    if yearly_hash:
        canonical["input_hash"] = hashlib.sha256(
            f"{canonical['input_hash']}:{yearly_hash}".encode("ascii")
        ).hexdigest()
    cached = load_cached_snapshot(base_dir, canonical, config)
    if cached:
        cached["cache_hit"] = True
        return cached

    indicators = calculate_indicators(canonical, config)
    regime = classify_regime(canonical, config)
    signal = build_signal(
        canonical,
        indicators,
        regime,
        config,
        apply_stage_gate=True,
    )
    apply_auto_stop(base_dir, canonical, config, signal)
    nodes = node_validation(base_dir, config)
    backtest = compare_stage_filter(canonical, config)
    if nodes.get("gate_status") != "pass":
        backtest["status"] = "blocked_by_node_validation"
        backtest["interpretation"] = (
            "节点命中测试尚未通过；先检查数据口径，"
            "暂不把全样本回测结果用于调参。"
        )
    payload = {
        "ok": True,
        "engine_version": config["version"],
        "config_hash": canonical["config_hash"],
        "input_hash": canonical["input_hash"],
        "trade_date": canonical["trade_date"],
        "generated_at": canonical.get("generated_at"),
        "data_quality": canonical["data_quality"],
        "regime": regime,
        "indicators": indicators,
        "signal": signal,
        "constraints": signal["constraints"],
        "backtest": backtest,
        "yearly_backtest": yearly_backtest,
        "node_validation": nodes,
        "qualitative_references": config.get(
            "qualitative_references", {}
        ),
        "lineage": {
            "config_path": "config/market_engine.json",
            "module_order": config["modules"],
            "data_rows": len(canonical["daily"]),
        },
        "cache_hit": False,
    }
    validate_payload(payload, config)
    persist_snapshot(base_dir, payload)
    return payload


__all__ = ["run_market_engine"]
