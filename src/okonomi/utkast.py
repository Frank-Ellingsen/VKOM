"""Lagrede AI-utkast. Eneste forbindelse mellom AI-delen og rapportene.

AI-delen (src/agents/lag_utkast.py) skriver filen. Rapportene (src/reporting/) leser den og kaller aldri en modell.
Fingeravtrykket gjør at et utkast ikke vises når tallene eller reglene er endret etter at det ble laget.
"""

import hashlib
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from src.okonomi.config import ROOT, load_llm, load_tiltak
from src.okonomi.laerernorm import les_laerernorm, load_regler
from src.okonomi.rapport import Okonomidata

VERSJON = 1
# Øk når beregningen av tiltak endres i koden, slik at gamle utkast blir avvist.
# 2: måneder igjen av året regnes fra siste avsluttede regnskapsmåned, ikke fra dagens dato.
REGELVERSJON = 2


class UtkastFeil(Exception):
    """Utkastet mangler, er utdatert eller kan ikke brukes i denne rapporten."""


def fingeravtrykk(d: Okonomidata, maaned: int) -> str:
    grunnlag = [{k: round(v, 2) if isinstance(v, float) else v for k, v in e.items() if k != "base"}
                | {"base": {k: round(v, 2) for k, v in e["base"].items()}} for e in d.grunnlag(None, maaned)]
    deler = [REGELVERSJON, d.aar, maaned, grunnlag, load_tiltak()]
    # Bare når lærertimene finnes, slik at utkast laget uten dem fortsatt er gyldige.
    if norm := les_laerernorm(d):
        deler += [load_regler(), [asdict(t) for t in norm.trinn]]
    tekst = json.dumps(deler, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(tekst.encode("utf-8")).hexdigest()


def utkastfil(d: Okonomidata, enhet: str | None, maaned: int, modell: str, mappe: Path | None = None) -> Path:
    mappe = mappe or ROOT / load_llm()["resultater"] / "excel"
    return mappe / f"utkast_{d.aar}_{maaned:02d}_{enhet or 'samlet'}_{modell}.json"


def skriv_utkast(d: Okonomidata, enhet: str | None, maaned: int, modell: str, resultat: dict,
                 mappe: Path | None = None) -> Path:
    fil = utkastfil(d, enhet, maaned, modell, mappe)
    fil.parent.mkdir(parents=True, exist_ok=True)
    innhold = {"versjon": VERSJON, "enhet": enhet, "maaned": maaned, "aar": d.aar,
               "laget": datetime.now().isoformat(timespec="seconds"), "fingeravtrykk": fingeravtrykk(d, maaned),
               "resultat": resultat}
    kladd = fil.with_suffix(".tmp")
    kladd.write_text(json.dumps(innhold, ensure_ascii=False, indent=1), encoding="utf-8")
    kladd.replace(fil)  # en avbrutt kjøring etterlater aldri en halv fil
    return fil


def les_utkast(d: Okonomidata, enhet: str | None, maaned: int, modell: str, mappe: Path | None = None) -> dict:
    fil = utkastfil(d, enhet, maaned, modell, mappe)
    try:
        u = json.loads(fil.read_text(encoding="utf-8"))
        tiltak = u["resultat"]["tiltak"]
        gyldig = (u["versjon"], u["enhet"], u["maaned"], u["aar"]) == (VERSJON, enhet, maaned, d.aar)
        gjelder = {k for a in tiltak for k in a["gjelder"]}
    except FileNotFoundError as exc:
        raise UtkastFeil("Det finnes ikke noe AI-utkast for denne rapporten.") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise UtkastFeil("AI-utkastet kan ikke leses.") from exc
    if not gyldig or (enhet and gjelder - {enhet}):
        raise UtkastFeil("AI-utkastet gjelder en annen enhet eller periode.")
    if u["fingeravtrykk"] != fingeravtrykk(d, maaned):
        raise UtkastFeil("AI-utkastet er utdatert. Tallene eller reglene er endret etter at det ble laget.")
    return u
