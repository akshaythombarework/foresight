"""Configuration helpers for loading and saving ForeSight YAML files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
SAMPLE_DIR = DATA_DIR / "sample"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"


def load_yaml(filename: str) -> dict[str, Any]:
    """Load a YAML file from the config directory."""
    path = CONFIG_DIR / filename
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    return data or {}


def save_yaml(filename: str, data: dict[str, Any]) -> Path:
    """Save a dictionary as YAML inside the config directory."""
    path = CONFIG_DIR / filename
    with path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(data, handle, sort_keys=False, default_flow_style=False)
    return path


def load_corridors() -> dict[str, Any]:
    """Load corridor definitions from config/corridors.yaml."""
    return load_yaml("corridors.yaml")


def save_corridors(data: dict[str, Any]) -> Path:
    """Save updated corridor definitions to config/corridors.yaml."""
    return save_yaml("corridors.yaml", data)


def load_speed_limits() -> dict[str, Any]:
    """Load legal speed limit rules from config/speed_limits.yaml."""
    return load_yaml("speed_limits.yaml")


def load_scoring() -> dict[str, Any]:
    """Load scoring parameters from config/scoring.yaml."""
    return load_yaml("scoring.yaml")
