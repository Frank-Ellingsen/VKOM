"""Regelbasert plan: behov, kort sikt og lang sikt. Felles for webappen og AI-utkastene. Bruker ingen språkmodell."""

from src.okonomi.config import load_tiltak
from src.okonomi.rapport import Okonomidata
from src.okonomi.tiltak import kort_sikt, lang_sikt


def lag_plan(d: Okonomidata, enhet: str | None = None, maaned: int | None = None, fra_maaned: int | None = None,
             niva: str = "tak", inndekning_aar: int = 1) -> tuple[list[dict], dict, dict, dict[str, float]]:
    """Enheter, plan på kort sikt, plan på lang sikt og satsene som er brukt.

    Tiltak virker fra måneden etter siste avsluttede regnskapsmåned når ikke noe annet er valgt, som i Power BI.
    Dagens dato brukes aldri, så samme regnskap gir samme plan uansett når den lages.
    """
    maaned = d.kontroller_valg(enhet or None, maaned)
    satser = load_tiltak()["satser"]
    if niva not in ("tak", "realistisk"):
        raise ValueError("Nivå må være tak eller realistisk")
    fra = fra_maaned or maaned + 1
    if not maaned < fra <= 13:
        raise ValueError(f"Tiltak kan tidligst virke fra måned {maaned + 1}")
    alle = d.grunnlag(None, maaned)
    enheter = [e for e in alle if not enhet or e["kode"] == enhet]
    kort = kort_sikt(enheter, alle, 13 - fra, satser[niva]) | {"fra_maaned": fra}
    return enheter, kort, lang_sikt(enheter, kort["rest"], inndekning_aar), satser[niva]
