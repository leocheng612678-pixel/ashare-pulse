from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


CONFIG_RELATIVE_PATH = Path("config") / "market_engine.json"
REQUIRED_SECTIONS = {
    "version",
    "modules",
    "data_rules",
    "status_thresholds",
    "regime",
    "indicators",
    "signal",
    "constraints",
    "validation",
}


def config_hash(config: dict[str, Any]) -> str:
    canonical = json.dumps(
        config, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_config(base_dir: Path) -> dict[str, Any]:
    path = base_dir / CONFIG_RELATIVE_PATH
    config = json.loads(path.read_text(encoding="utf-8"))
    missing = REQUIRED_SECTIONS.difference(config)
    if missing:
        raise ValueError(
            "市场引擎配置缺少字段：" + "、".join(sorted(missing))
        )
    config["_config_hash"] = config_hash(
        {key: value for key, value in config.items() if not key.startswith("_")}
    )
    return config
