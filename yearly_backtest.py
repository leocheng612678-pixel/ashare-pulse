from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import market_data  # noqa: E402
from market_engine.config import load_config  # noqa: E402
from market_engine.validation import compare_stage_filter  # noqa: E402


OUTPUT_DIR = ROOT / "data" / "backtest"


def _all_market_items() -> tuple[list[dict[str, Any]], int]:
    _, total, first = market_data._fetch_stock_page(1)
    if not first or total <= 0:
        raise RuntimeError("无法获取当前全市场股票列表")
    pages = math.ceil(total / 100)
    rows = list(first)
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {
            executor.submit(market_data._fetch_stock_page, page): page
            for page in range(2, pages + 1)
        }
        for future in as_completed(futures):
            try:
                _, _, page_rows = future.result()
                rows.extend(page_rows)
            except Exception:
                continue
    unique: dict[str, dict[str, Any]] = {}
    for item in rows:
        code = str(item.get("f12") or "")
        raw_market = item.get("f13")
        market = "" if raw_market is None else str(raw_market)
        if len(code) == 6:
            unique[f"{market}.{code}"] = item
    return list(unique.values()), len(unique)


def _sample_items(
    items: list[dict[str, Any]], sample_size: int
) -> list[dict[str, Any]]:
    eligible = []
    for item in items:
        name = str(item.get("f14") or "")
        close = market_data._number(item.get("f2"))
        if (
            not name
            or name.upper().startswith(("ST", "*ST"))
            or close is None
            or close <= 0
        ):
            continue
        eligible.append(item)
    eligible.sort(
        key=lambda item: hashlib.sha256(
            (
                f"{item.get('f13')}.{item.get('f12')}"
                if item.get("f13") is not None
                else f".{item.get('f12')}"
            ).encode("ascii")
        ).digest()
    )
    return eligible[:sample_size]


def _load_stock_history(
    item: dict[str, Any], limit: int
) -> tuple[str, str, list[dict[str, Any]]]:
    code = str(item.get("f12") or "")
    raw_market = item.get("f13")
    market = "" if raw_market is None else str(raw_market)
    name = str(item.get("f14") or "")
    rows = market_data._fetch_index_klines(
        f"{market}.{code}", limit=limit, fqt=1
    )
    return code, name, rows


def _index_series(
    start_date: str,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    csi = market_data._fetch_index_klines("1.000300", 300, 0)
    sh = market_data._fetch_index_klines("1.000001", 300, 0)
    sz = market_data._fetch_index_klines("0.399001", 300, 0)
    csi = [row for row in csi if row["date"] >= start_date]
    sh_amount = {row["date"]: row.get("amount") or 0 for row in sh}
    sz_amount = {row["date"]: row.get("amount") or 0 for row in sz}
    turnover = {
        day: sh_amount[day] + sz_amount[day]
        for day in set(sh_amount).intersection(sz_amount)
    }
    return csi, turnover


def _build_daily(
    stock_histories: list[tuple[str, str, list[dict[str, Any]]]],
    index_rows: list[dict[str, Any]],
    turnover_by_date: dict[str, float],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    by_date: dict[str, dict[str, Any]] = {}
    for code, name, rows in stock_histories:
        for row in rows:
            day = row["date"]
            change = market_data._number(row.get("change_pct"))
            volume = market_data._number(row.get("volume"), 0.0) or 0.0
            if change is None:
                continue
            bucket = by_date.setdefault(
                day,
                {
                    "coverage": 0,
                    "up": 0,
                    "down": 0,
                    "flat": 0,
                    "up_volume": 0.0,
                    "down_volume": 0.0,
                    "limit_up": 0,
                    "limit_down": 0,
                },
            )
            bucket["coverage"] += 1
            if change > 0.001:
                bucket["up"] += 1
                bucket["up_volume"] += volume
            elif change < -0.001:
                bucket["down"] += 1
                bucket["down_volume"] += volume
            else:
                bucket["flat"] += 1
            if market_data._is_limit_up(code, name, change):
                bucket["limit_up"] += 1
            if market_data._is_limit_down(code, name, change):
                bucket["limit_down"] += 1

    closes = [float(row["close"]) for row in index_rows]
    turnover_values = [
        float(turnover_by_date.get(row["date"], 0) or 0)
        for row in index_rows
    ]
    result: list[dict[str, Any]] = []
    flat_threshold = float(
        config["data_rules"].get("flat_return_threshold_pct", 0.01)
    )
    for position, row in enumerate(index_rows):
        day = row["date"]
        bucket = by_date.get(day)
        if not bucket or not bucket["coverage"]:
            continue
        up = bucket["up"]
        down = bucket["down"]
        flat = bucket["flat"]
        advance_ratio = up / (up + down) if up + down else None
        arms = None
        if (
            up
            and down
            and bucket["up_volume"] > 0
            and bucket["down_volume"] > 0
        ):
            arms = (up / down) / (
                bucket["up_volume"] / bucket["down_volume"]
            )
        ma20 = (
            sum(closes[position - 19 : position + 1]) / 20
            if position >= 19
            else None
        )
        ma60 = (
            sum(closes[position - 59 : position + 1]) / 60
            if position >= 59
            else None
        )
        return20 = (
            (closes[position] / closes[position - 20] - 1) * 100
            if position >= 20
            else None
        )
        amount = turnover_values[position]
        prior = [
            value for value in turnover_values[max(0, position - 20) : position]
            if value
        ]
        average_amount = sum(prior) / len(prior) if prior else None
        result.append(
            {
                "date": day,
                "index_code": "000300",
                "index_close": closes[position],
                "index_change_pct": row.get("change_pct"),
                "ma20": ma20,
                "ma60": ma60,
                "return_20d": return20,
                "up": up,
                "down": down,
                "flat": flat,
                "advance_ratio": advance_ratio,
                "limit_up": bucket["limit_up"],
                "limit_down": bucket["limit_down"],
                "trin": arms,
                "turnover": amount or None,
                "turnover_vs_20d": (
                    amount / average_amount
                    if amount and average_amount
                    else None
                ),
                "main_net": None,
                "if_basis_pct": None,
                "sample_coverage": bucket["coverage"],
                "flat_threshold_pct": flat_threshold,
            }
        )
    return result


def run() -> dict[str, Any]:
    config = load_config(ROOT)
    sample_size = int(
        config["data_rules"].get("backtest_sample_size", 300)
    )
    minimum_coverage = int(
        config["data_rules"].get("backtest_minimum_coverage", 220)
    )
    lookback_days = int(
        config["data_rules"].get("backtest_lookback_days", 370)
    )
    items, total = _all_market_items()
    sample = _sample_items(items, sample_size)
    if len(sample) < minimum_coverage:
        raise RuntimeError("可用股票样本不足")

    histories: list[tuple[str, str, list[dict[str, Any]]]] = []
    failures: list[str] = []
    failed_items: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {
            executor.submit(_load_stock_history, item, 260): item
            for item in sample
        }
        for future in as_completed(futures):
            item = futures[future]
            try:
                histories.append(future.result())
            except Exception as exc:
                failures.append(
                    f"{item.get('f12')}:{type(exc).__name__}"
                )
                failed_items.append(item)
    for _ in range(3):
        if len(histories) >= minimum_coverage or not failed_items:
            break
        time.sleep(3)
        pending = failed_items
        failed_items = []
        with ThreadPoolExecutor(max_workers=1) as executor:
            futures = {
                executor.submit(_load_stock_history, item, 260): item
                for item in pending
            }
            for future in as_completed(futures):
                item = futures[future]
                try:
                    histories.append(future.result())
                except Exception:
                    failed_items.append(item)
        failures.extend(
            f"{item.get('f12')}:retry_failed" for item in failed_items
        )
    if len(histories) < minimum_coverage:
        raise RuntimeError(
            f"有效历史样本仅{len(histories)}只，低于{minimum_coverage}只；"
            "失败样例：" + "、".join(failures[:20])
        )

    latest_date = max(
        row["date"] for _, _, rows in histories for row in rows
    )
    cutoff = (
        datetime.fromisoformat(latest_date) - timedelta(days=lookback_days)
    ).date().isoformat()
    index_rows, turnover = _index_series(cutoff)
    daily = _build_daily(histories, index_rows, turnover, config)
    if not daily:
        raise RuntimeError("历史聚合后没有可回测交易日")
    field_counts = {
        "index": sum(row["index_close"] is not None for row in daily),
        "breadth": sum(row["up"] is not None for row in daily),
        "trin": sum(row["trin"] is not None for row in daily),
        "capital": 0,
        "turnover": sum(row["turnover"] is not None for row in daily),
        "basis": 0,
    }
    required = config["data_rules"].get("required_fields") or []
    canonical = {
        "trade_date": daily[-1]["date"],
        "generated_at": datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
        "daily": daily,
        "data_quality": {
            "ok": all(field_counts[key] > 0 for key in required),
            "row_count": len(daily),
            "minimum_rows": int(
                config["data_rules"].get("minimum_history_rows", 20)
            ),
            "history_ready": len(daily) >= 30,
            "field_counts": field_counts,
            "required_fields": required,
            "missing": [
                key
                for key in required
                if field_counts.get(key, 0) == 0
            ],
        },
        "config_hash": config["_config_hash"],
        "input_hash": hashlib.sha256(
            json.dumps(
                daily,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest(),
        "data_rules": config["data_rules"],
    }
    comparison = compare_stage_filter(canonical, config)
    first_close = next(
        (row["index_close"] for row in daily if row["index_close"]),
        None,
    )
    last_close = daily[-1]["index_close"]
    baseline_return = (
        (last_close / first_close - 1) * 100
        if first_close and last_close
        else None
    )
    report = {
        "generated_at": canonical["generated_at"],
        "period": {
            "start": daily[0]["date"],
            "end": daily[-1]["date"],
            "trading_days": len(daily),
        },
        "coverage": {
            "market_universe": total,
            "requested_sample": sample_size,
            "valid_sample": len(histories),
            "failed_requests": len(failures),
            "average_daily_coverage": round(
                sum(row["sample_coverage"] for row in daily) / len(daily),
                1,
            ),
            "sample_method": "按证券代码稳定哈希抽样的当前上市股票",
            "survivorship_bias": True,
            "missing_for_full_year": ["大单资金历史", "IF基差历史"],
        },
        "baseline_index_return_pct": (
            round(baseline_return, 3)
            if baseline_return is not None
            else None
        ),
        "comparison": comparison,
        "config_hash": config["_config_hash"],
        "notice": (
            "这是基于固定股票样本的候选模拟回测，不是节点验收通过后的正式结果。"
        ),
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIR / "yearly_backtest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with (OUTPUT_DIR / "yearly_equity.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "date",
                "next_date",
                "equity",
                "daily_return_pct",
                "exposure_pct",
                "direction",
                "stage",
                "score",
            ]
        )
        for report_row in (
            comparison.get("gated", {}).get("equity_curve", [])
        ):
            writer.writerow(
                [
                    report_row["date"],
                    report_row["next_date"],
                    report_row["equity"],
                    report_row["daily_return_pct"],
                    report_row["exposure_pct"],
                    report_row["direction"],
                    report_row["stage"],
                    report_row["score"],
                ]
            )
    return report


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
