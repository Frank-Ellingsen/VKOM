"""Innstillinger for økonomimodulen."""

from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


@lru_cache
def load_tiltak() -> dict:
    return yaml.safe_load((ROOT / "config" / "tiltak.yaml").read_text(encoding="utf-8"))


@lru_cache
def load_llm() -> dict:
    return yaml.safe_load((ROOT / "config" / "llm_routing.yaml").read_text(encoding="utf-8"))
