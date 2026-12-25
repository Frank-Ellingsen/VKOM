"""Årsaksanalyse av avviket: hvilken konto, hvilken tjeneste, når, og felles eller eget. Ingen språkmodell.

Alle oppdelinger summerer nøyaktig til avviket i rapporten. Avvik = regnskap - budsjett. Positivt avvik er merforbruk.
"""

from collections import defaultdict
from functools import lru_cache
from statistics import mean

import yaml

from src.okonomi.config import ROOT, load_tiltak
from src.okonomi.prognose import normale
from src.okonomi.rapport import FERIEMAANEDER, Okonomidata

MONSTER = {
    "nar": "Nær budsjett",
    "varig": "Varig nivå",
    "enkelt": "Enkeltmåned",
    "varierende": "Varierende",
}


@lru_cache(maxsize=1)
def load_analyse() -> dict:
    return yaml.safe_load((ROOT / "config" / "analyse.yaml").read_text(encoding="utf-8"))


def monster(avvik: dict[int, float], budsjett: float) -> str:
    """Hvordan avviket fordeler seg over tid."""
    total, n = sum(avvik.values()), normale(avvik)
    if not n or abs(total) <= load_tiltak()["toleranse"]["prosent"] * abs(budsjett):
        return "nar"
    cfg = load_analyse()
    if sum(v * total > 0 for v in n.values()) / len(n) >= cfg["varig_andel"]:
        return "varig"
    if max(abs(v) for v in n.values()) >= cfg["enkelt_andel"] * sum(abs(v) for v in n.values()):
        return "enkelt"
    return "varierende"


def _post(navn: str, avvik: dict[int, float], budsjett: float) -> dict:
    n = normale(avvik)
    total = sum(avvik.values())
    # Nivå: snittet av normalmånedene i alle månedene. Resten er det juni og juli avviker fra dette nivået.
    niva = mean(n.values()) * len(avvik) if n else total
    return {"navn": navn, "avvik": round(total, 2), "budsjett": round(budsjett, 2),
            "andel": round(total / abs(budsjett), 4) if budsjett else None,
            "niva": round(niva, 2), "periodisering": round(total - niva, 2),
            "per_maaned": {m: round(v, 2) for m, v in sorted(avvik.items())},
            "treff": sum(v > 0 for v in n.values()), "normale": len(n), "monster": monster(avvik, budsjett)}


def arsaker(d: Okonomidata, enhet: str | None = None, maaned: int | None = None) -> dict:
    """Avviket delt opp på konto, funksjon, tid og felles eller eget nivå."""
    maaned = d.kontroller_valg(enhet, maaned)
    avvik: dict = defaultdict(lambda: defaultdict(float))
    budsjett: dict = defaultdict(float)
    navn: dict = {}
    flatt = True
    forrige: dict[tuple, float] = {}
    # Alle enheter leses også når én er valgt: kommunens samlede nivå er sammenligningen.
    for ansvar, enhetsnavn, funk, funknavn, konto, kontonavn, m, b, r in d.maanedslinjer():
        streng = (ansvar, funk, konto)
        flatt = flatt and abs(forrige.setdefault(streng, b) - b) <= 1
        if m > maaned:
            continue
        navn |= {("enhet", ansvar): enhetsnavn, ("funksjon", funk): funknavn, ("konto", konto): kontonavn}
        for n in (("alle", konto), ("enhet_konto", ansvar, konto), ("celle", ansvar, funk, konto)):
            avvik[n][m] += r - b
            budsjett[n] += b

    def samle(del_: int, dimensjon: str) -> list[dict]:
        serier: dict = defaultdict(lambda: defaultdict(float))
        rammer: dict = defaultdict(float)
        for n in [n for n in avvik if n[0] == "celle" and (enhet is None or n[1] == enhet)]:
            rammer[n[del_]] += budsjett[n]
            for m, v in avvik[n].items():
                serier[n[del_]][m] += v
        poster = [{"kode": k, **_post(navn[dimensjon, k], v, rammer[k])} for k, v in serier.items()]
        return sorted(poster, key=lambda p: -p["avvik"])

    # Felles del: enhetens budsjett ganger kommunens avviksprosent på samme konto. Resten er enhetens eget avvik.
    sats = {n[1]: sum(avvik[n].values()) / budsjett[n] if budsjett[n] else 0.0 for n in avvik if n[0] == "alle"}
    felles: dict = defaultdict(float)
    egne: dict = defaultdict(float)
    for n in [n for n in avvik if n[0] == "enhet_konto"]:
        del_ = budsjett[n] * sats[n[2]]
        felles[n[1]] += del_
        egne[n[1]] += sum(avvik[n].values()) - del_
    per_konto = samle(3, "konto")
    for p in per_konto:
        over = [n for n in avvik if n[0] == "enhet_konto" and n[2] == p["kode"] and sum(avvik[n].values()) > 0]
        p |= {"enheter_over": len(over), "kommunen_andel": round(sats[p["kode"]], 4)}
    valgte = [enhet] if enhet else sorted(felles)
    total: dict = defaultdict(float)
    for p in per_konto:
        for m, v in p["per_maaned"].items():
            total[m] += v
    return {"maaned": maaned, "enhet": enhet, "flatt_budsjett": flatt, "antall_enheter": len(felles),
            "total": _post("Samlet", total, sum(p["budsjett"] for p in per_konto)),
            "per_konto": per_konto, "per_funksjon": samle(2, "funksjon"), "per_enhet": samle(1, "enhet"),
            "kart": [(navn["enhet", n[1]], navn["konto", n[2]], sum(avvik[n].values()) / budsjett[n] if budsjett[n] else None)
                     for n in avvik if n[0] == "enhet_konto" and enhet in (None, n[1])],
            "felles_eget": [{"kode": k, "navn": navn["enhet", k], "felles": round(felles[k], 2),
                             "eget": round(egne[k], 2)} for k in valgte]}


def kontrollsporsmal(konto: str) -> list[str]:
    cfg = load_analyse()
    return cfg["kontrollsporsmal"].get(konto[:4], []) + cfg["generelt"]


def feriemaaneder_med(maaned: int) -> bool:
    """Sann når både juni og juli er med, slik at periodiseringen mellom dem kan vurderes."""
    return maaned >= max(FERIEMAANEDER)


def celler(d: Okonomidata, maaned: int | None = None) -> list[dict]:
    """Avviket per enhet, funksjon og konto, delt på varig nivå, juni og juli, felles og eget.

    Alle beløpene kan summeres på tvers, slik at Power BI kan filtrere fritt og få samme tall som arsaker().
    """
    maaned = d.kontroller_valg(None, maaned)
    avvik: dict = defaultdict(dict)
    budsjett: dict = defaultdict(float)
    arsbudsjett: dict = defaultdict(float)
    for ansvar, _, funk, _, konto, _, m, b, r in d.maanedslinjer():
        celle = (ansvar, funk, konto)
        arsbudsjett[celle] += b
        if m <= maaned:
            avvik[celle][m] = avvik[celle].get(m, 0.0) + r - b
            budsjett[celle] += b
    sum_avvik: dict = defaultdict(float)
    sum_budsjett: dict = defaultdict(float)
    for celle, v in avvik.items():
        sum_avvik[celle[2]] += sum(v.values())
        sum_budsjett[celle[2]] += budsjett[celle]
    ut = []
    for celle, v in sorted(avvik.items()):
        p, konto = _post("", v, budsjett[celle]), celle[2]
        felles = round(budsjett[celle] * sum_avvik[konto] / sum_budsjett[konto], 2) if sum_budsjett[konto] else 0.0
        ut.append({"ansvar": celle[0], "funksjon": celle[1], "konto": konto, "arsbudsjett": round(arsbudsjett[celle], 2),
                   "avvik": p["avvik"], "niva": p["niva"], "periodisering": round(p["avvik"] - p["niva"], 2),
                   "felles": felles, "eget": round(p["avvik"] - felles, 2)})
    return ut
