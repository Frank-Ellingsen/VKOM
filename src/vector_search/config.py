"""Leser config/rag.yaml, config/rag_kilder.yaml og config/rag_synonymer.yaml."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parents[2]
CONFIG_DIR = ROOT / "config"
TYPER = {"lov", "forskrift", "lokal", "veileder", "tariff"}
STATUSER = {"gjeldende", "ikke_i_kraft", "utgatt"}


class ConfigError(Exception):
    """Konfigurasjonen er ufullstendig eller selvmotsigende."""


@dataclass(frozen=True)
class Kilde:
    fil: str
    inkluder: bool
    id: str | None = None
    tittel: str | None = None
    type: str | None = None
    status: str = "gjeldende"
    jurisdiksjon: str = "Norge"
    versjon: str | None = None
    advarsel: str | None = None
    alias: tuple[str, ...] = field(default_factory=tuple)
    innledning: str | None = None
    grunn: str | None = None

    @property
    def fra_lovdata(self) -> bool:
        """XML fra hent_lovdata. Alle andre kilder er PDF-er i data/pdf."""
        return self.fil.endswith(".xml")


def _read(name: str) -> Any:
    with (CONFIG_DIR / name).open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def load_settings() -> dict[str, Any]:
    return _read("rag.yaml")


def load_synonyms() -> dict[str, list[str]]:
    return {k.lower(): [v.lower() for v in vs] for k, vs in _read("rag_synonymer.yaml")["synonymer"].items()}


def load_sources() -> list[Kilde]:
    sources = []
    for entry in _read("rag_kilder.yaml")["kilder"]:
        entry = dict(entry)
        entry["inkluder"] = entry.get("inkluder", True)
        entry["alias"] = tuple(a.lower() for a in entry.get("alias", []))
        if entry.get("versjon") is not None:
            entry["versjon"] = str(entry["versjon"])
        source = Kilde(**entry)
        if source.inkluder:
            missing = [name for name in ("id", "tittel", "type") if not getattr(source, name)]
            if missing:
                raise ConfigError(f"{source.fil}: mangler {', '.join(missing)}")
            if source.type not in TYPER or source.status not in STATUSER:
                raise ConfigError(f"{source.fil}: ugyldig type eller status")
        elif not source.grunn:
            raise ConfigError(f"{source.fil}: utelatt uten grunn")
        sources.append(source)
    ids = [s.id for s in sources if s.inkluder]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ConfigError(f"Dupliserte id-er: {', '.join(sorted(duplicates))}")
    return sources
