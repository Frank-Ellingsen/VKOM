"""Tidsserieanalyse og prognose for resten av året. Faste formler, ingen språkmodell.

Datagrunnlaget er ett år med månedstall. Sesongmønster over flere år kan derfor ikke beregnes, og modeller som
ARIMA eller Prophet har for få punkter. Metodene her er enkle, kan etterregnes og testes mot kjente måneder.
Avvik = regnskap - budsjett. Positivt avvik er merforbruk.
"""

from collections.abc import Callable
from statistics import mean, median, stdev

from src.okonomi.rapport import FERIEMAANEDER, Okonomidata

# 90-prosentpunktet i t-fordelingen, som gir et tosidig 80-prosentintervall. Nøkkel: frihetsgrader.
T_80 = {1: 3.078, 2: 1.886, 3: 1.638, 4: 1.533, 5: 1.476, 6: 1.440, 7: 1.415, 8: 1.397, 9: 1.383}
XMR = 2.66  # fast faktor for kontrollgrenser i et XmR-diagram (3 / 1,128)

Serie = dict[int, float]


def normale(serie: Serie) -> Serie:
    """Månedene uten juni og juli, der feriepenger og ferietrekk gir andre beløp enn ellers."""
    return {m: v for m, v in serie.items() if m not in FERIEMAANEDER}


def _trend(historikk: Serie, budsjett: Serie, maaneder: list[int]) -> Serie:
    """Theil-Sen: medianen av alle stigninger mellom to måneder. Tåler enkeltmåneder som skiller seg ut."""
    punkter = sorted(normale(historikk).items())
    stigning = [(v2 - v1) / (m2 - m1) for i, (m1, v1) in enumerate(punkter) for m2, v2 in punkter[i + 1:]]
    b = median(stigning) if stigning else 0.0
    a = median(v - b * m for m, v in punkter)
    return {m: a + b * m for m in maaneder}


METODER: dict[str, Callable[[Serie, Serie, list[int]], Serie]] = {
    "Resten av året på budsjett": lambda h, b, mnd: {m: b[m] for m in mnd},
    "Lineær framskriving": lambda h, b, mnd: dict.fromkeys(mnd, mean(h.values())),
    "Normalmåneder uten juni og juli": lambda h, b, mnd: dict.fromkeys(mnd, mean(normale(h).values())),
    "Siste tre normalmåneder": lambda h, b, mnd: dict.fromkeys(mnd, mean(list(normale(h).values())[-3:])),
    "Trend (Theil-Sen)": _trend,
}
HOVEDMETODE = "Lineær framskriving"  # samme prognose som i Power BI, Excel og grunnlaget for tiltakene
INTERVALLMETODE = "Normalmåneder uten juni og juli"


def maanedsserier(d: Okonomidata, enhet: str | None = None, maaned: int | None = None,
                  kontoer: set[str] | None = None) -> tuple[Serie, Serie]:
    """Regnskap til og med valgt måned og budsjett for hele året, hver måned alene. Kan avgrenses til noen konti."""
    maaned = d.kontroller_valg(enhet, maaned)
    regnskap: Serie = {}
    budsjett: Serie = {}
    for *_, konto, _, m, b, r in d.maanedslinjer(enhet):
        if kontoer is not None and konto not in kontoer:
            continue
        budsjett[m] = budsjett.get(m, 0.0) + b
        if m <= maaned:
            regnskap[m] = regnskap.get(m, 0.0) + r
    return dict(sorted(regnskap.items())), dict(sorted(budsjett.items()))


def ettertest(regnskap: Serie, budsjett: Serie) -> dict[str, float | None]:
    """Gjennomsnittlig absolutt feil per måned når hver metode bare får se månedene før den som skal treffes.

    Bare normalmåneder testes, fordi resten av året består av normalmåneder.
    """
    maal = [m for m in normale(regnskap) if m >= 3]
    feil: dict[str, list[float]] = {n: [] for n in METODER}
    for m in maal:
        for siste in range(2, m):
            historikk = {k: v for k, v in regnskap.items() if k <= siste}
            for navn, metode in METODER.items():
                feil[navn].append(abs(metode(historikk, budsjett, [m])[m] - regnskap[m]))
    return {n: round(mean(f), 2) if f else None for n, f in feil.items()}


def kontrollgrenser(avvik: Serie) -> dict:
    """XmR-diagram: snittet av normalmånedene og grensene for tilfeldig variasjon. Måneder utenfor har en egen årsak."""
    n = list(normale(avvik).values())
    if len(n) < 3:
        return {"snitt": round(mean(n), 2) if n else None, "nedre": None, "ovre": None, "signaler": []}
    snitt = mean(n)
    utslag = XMR * mean(abs(b - a) for a, b in zip(n, n[1:]))
    return {"snitt": round(snitt, 2), "nedre": round(snitt - utslag, 2), "ovre": round(snitt + utslag, 2),
            "signaler": [m for m, v in avvik.items() if abs(v - snitt) > utslag]}


def prognose(d: Okonomidata, enhet: str | None = None, maaned: int | None = None,
             kontoer: set[str] | None = None) -> dict:
    """Årsavvik per metode med ettertest, og akkumulert avvik per måned med 80 % intervall."""
    return prognose_serie(*maanedsserier(d, enhet, maaned, kontoer))


def prognose_serie(regnskap: Serie, budsjett: Serie) -> dict:
    """Samme prognose for en vilkårlig månedsserie, for eksempel fra en annen kilde."""
    siste = max(regnskap)
    rest = [m for m in budsjett if m > siste]
    hittil = sum(regnskap.values()) - sum(budsjett[m] for m in regnskap)
    feil = ettertest(regnskap, budsjett)
    metoder = [{"navn": navn, "arsavvik": round(hittil + sum(v - budsjett[m] for m, v in f(regnskap, budsjett, rest).items()), 2),
                "feil": feil[navn]} for navn, f in METODER.items()]

    n = list(normale(regnskap).values())
    snitt, spredning = mean(n), stdev(n) if len(n) > 1 else None
    kurve, sum_avvik = [], 0.0
    for m in budsjett:
        sum_avvik += (regnskap[m] if m <= siste else snitt) - budsjett[m]
        h = m - siste
        # Usikkerhet i summen av h nye måneder pluss usikkerhet i selve snittet.
        slark = 0.0 if h <= 0 else None if spredning is None else (
            T_80[min(len(n) - 1, max(T_80))] * spredning * (h + h * h / len(n)) ** 0.5)
        kurve.append({"maaned": m, "avvik": round(sum_avvik, 2), "kjent": m <= siste,
                      "nedre": None if slark is None else round(sum_avvik - slark, 2),
                      "ovre": None if slark is None else round(sum_avvik + slark, 2)})
    avvik = {m: v - budsjett[m] for m, v in regnskap.items()}
    return {"maaned": siste, "metoder": metoder, "kurve": kurve, "avvik": {m: round(v, 2) for m, v in avvik.items()},
            "kontroll": kontrollgrenser(avvik), "antall_normale": len(n)}
