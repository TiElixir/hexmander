import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(os.environ.get("HEXMANDER_ROOT", "/app"))
ENV_PREFIX = "HEXMANDER_"


@dataclass(frozen=True)
class StateSpec:
    code: str
    name: str
    shape_iso: str
    ac_state_name: str
    acs: int
    pcs: int


@dataclass(frozen=True)
class Settings:
    h3_resolution: int
    island_min_hexes: int
    database_url: str
    redis_url: str
    states: dict[str, StateSpec]
    data_dir: Path
    config_dir: Path
    migrations_dir: Path


def _override(raw: dict[str, Any]) -> dict[str, Any]:
    """Apply HEXMANDER_<KEY> environment overrides to top-level scalars, keeping the YAML type."""
    merged = dict(raw)
    for key, value in raw.items():
        if isinstance(value, dict):
            continue
        env = os.environ.get(ENV_PREFIX + key.upper())
        if env:
            merged[key] = type(value)(env)
    return merged


@lru_cache
def get_settings() -> Settings:
    path = Path(os.environ.get("HEXMANDER_CONFIG", ROOT / "config" / "app.yaml"))
    raw = _override(yaml.safe_load(path.read_text()))
    return Settings(
        h3_resolution=raw["h3_resolution"],
        island_min_hexes=raw["island_min_hexes"],
        database_url=raw["database_url"],
        redis_url=raw["redis_url"],
        states={code: StateSpec(code, s["name"], s["shape_iso"], s["ac_state_name"], s["acs"], s["pcs"]) for code, s in raw["states"].items()},
        data_dir=Path(os.environ.get("HEXMANDER_DATA_DIR", ROOT / "data")),
        config_dir=path.parent,
        migrations_dir=ROOT / "backend" / "migrations",
    )
