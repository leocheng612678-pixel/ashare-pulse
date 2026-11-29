from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from market_engine.config import load_config  # noqa: E402
from market_engine.indicators import calculate_indicators  # noqa: E402
from market_engine.regime import classify_regime  # noqa: E402
from market_engine.signals import build_signal  # noqa: E402
from market_engine.validation import validate_payload  # noqa: E402


def make_canonical(days: int = 30) -> dict:
    daily = []
    for index in range(days):
        up = 3200 + index * 20
        daily.append(
            {
                "date": f"2026-01-{index + 1:02d}",
                "index_code": "000300",
                "index_close": 3500 + index * 20,
                "index_change_pct": 0.2,
                "ma20": 3500 + max(0, index - 5) * 20,
                "ma60": 3400 + index * 4,
                "return_20d": 2.0,
                "up": up,
                "down": 1500 - index * 5,
                "flat": 50,
                "advance_ratio": up / (up + 1500 - index * 5 + 50),
                "limit_up": 60 + index,
                "limit_down": 5,
                "trin": 0.85,
                "turnover": 1.1e12,
                "turnover_vs_20d": 1.05,
                "main_net": 30e8,
                "if_basis_pct": 0.4,
            }
        )
    return {
        "trade_date": daily[-1]["date"],
        "generated_at": "2026-01-30T16:00:00+08:00",
        "daily": daily,
        "data_quality": {
            "ok": True,
            "row_count": days,
            "minimum_rows": 20,
            "history_ready": days >= 20,
            "field_counts": {},
            "missing": [],
        },
        "config_hash": "a" * 64,
        "input_hash": "b" * 64,
        "data_rules": {},
    }


class MarketEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(ROOT)

    def test_eight_indicators_are_calculated(self) -> None:
        canonical = make_canonical()
        indicators = calculate_indicators(canonical, self.config)
        self.assertEqual(8, len(indicators))
        self.assertTrue(all(item["reason"] for item in indicators))

    def test_early_stage_blocks_short_term_indicators(self) -> None:
        canonical = make_canonical(days=3)
        indicators = calculate_indicators(canonical, self.config)
        regime = classify_regime(canonical, self.config)
        signal = build_signal(
            canonical,
            indicators,
            regime,
            self.config,
            apply_stage_gate=True,
        )
        self.assertEqual("early", regime["stage"])
        self.assertTrue(signal["stage_gate_applied"])
        self.assertIn("TRIN/ARMS", signal["filtered_short_term"])

    def test_mature_stage_enables_short_term_indicators(self) -> None:
        canonical = make_canonical()
        indicators = calculate_indicators(canonical, self.config)
        regime = classify_regime(canonical, self.config)
        signal = build_signal(
            canonical,
            indicators,
            regime,
            self.config,
            apply_stage_gate=True,
        )
        self.assertIn(regime["stage"], ("middle", "late"))
        self.assertTrue(regime["short_term_enabled"])
        self.assertEqual([], signal["filtered_short_term"])

    def test_schema_rejects_signal_without_reasons(self) -> None:
        canonical = make_canonical()
        indicators = calculate_indicators(canonical, self.config)
        regime = classify_regime(canonical, self.config)
        signal = build_signal(
            canonical,
            indicators,
            regime,
            self.config,
            apply_stage_gate=True,
        )
        payload = {
            "trade_date": canonical["trade_date"],
            "config_hash": canonical["config_hash"],
            "input_hash": canonical["input_hash"],
            "regime": regime,
            "indicators": indicators,
            "signal": copy.deepcopy(signal),
            "constraints": signal["constraints"],
            "backtest": {},
        }
        payload["signal"]["reasons"] = []
        with self.assertRaises(ValueError):
            validate_payload(payload, self.config)


if __name__ == "__main__":
    unittest.main()
