"""Oppslag i regnskapstallene fra vanlig tekst, med faste regler og uten språkmodell.

Spørsmålet tolkes til enhet, funksjon, konto, måned og rangering. Tolkningen følger alltid med svaret, så brukeren kan
se hva tallene gjelder. Avvik = regnskap - budsjett. Positivt avvik er merforbruk.
"""

import re

from src.okonomi.rapport import DIMENSJONER, Okonomidata, _linje

MAANEDER = ("januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
            "november", "desember")
TYPER = {"school": ("Skoler", r"skole(ne|r)"), "kindergarten": ("Barnehager", r"barnehage(ne|r)")}
KATEGORIER = {
    "Lønn og sosiale utgifter": r"lønn|lønns\w*|lønnen|personalkostnad\w*",
    "Kjøp av varer og tjenester": r"innkjøp\w*|varekjøp\w*|varer",
}
MAAL = (  # rekkefølgen betyr noe: «årsavvik» må prøves før «avvik», og «årsbudsjett» før «budsjett»
    ("arsavvik", r"prognose\w*|årsavvik\w*|årsprognose\w*|årsslutt|forventet"),
    ("avvik", r"avvik\w*|merforbruk\w*|mindreforbruk\w*|overforbruk\w*|overskridelse\w*|underforbruk\w*"),
    ("arsbudsjett", r"årsbudsjett\w*"),
    ("regnskap", r"regnskap\w*|forbruk\w*|brukt|bruker|brukte|kostnad\w*|utgift\w*|koster|kostet"),
    ("budsjett", r"budsjett\w*"),
)
# Ord i navnene som ikke skiller mellom enheter, funksjoner eller kontoer.
VANLIGE_ORD = {"enhet", "seksjon", "for", "barn", "og", "fra", "skole", "barnehage", "tjeneste", "tjenester", "lønn",
               "annen", "ordinære", "kjøp", "kommuner", "fellesordningen", "grunnskole"}
ORD = re.compile(r"[a-zæøåéü0-9]+")
STORST = r"størst\w*|mest|høyest\w*|topp|verst\w*"
MINST = r"minst\w*|lavest\w*|best"
OM_REGLER = re.compile(r"§|\b(hvem|må|lov|loven|lovlig|regel\w*|regler|krav\w*|frist\w*|kapittel|hvordan|reglement\w*|"
                       r"forskrift\w*|betyr|definisjon\w*|vedta\w*|myndighet|fullmakt\w*)\b")
OM_TALL = re.compile(r"\b(hvor mye|hvor stor\w*|status|totalt|hittil|sum|per|ligger an)\b")


def _har(monster: str, tekst: str) -> bool:
    return re.search(rf"\b(?:{monster})\b", tekst) is not None


def _navnetreff(valg: dict[str, str], ord_: list[str]) -> list[str]:
    """Koder der et ord i spørsmålet passer med et ord som bare finnes i det ene navnet."""
    deler = {kode: {o for o in ORD.findall(navn.lower()) if len(o) >= 3 and o not in VANLIGE_ORD}
             for kode, navn in valg.items()}
    alle = [o for d in deler.values() for o in d]
    return [kode for kode, d in deler.items() if any(
        alle.count(n) == 1 and (o == n or (len(o) >= 5 and n.startswith(o)) or (len(n) >= 5 and o.startswith(n)))
        for n in d for o in ord_)]


def anonymiser(d: Okonomidata, tekst: str) -> tuple[str, dict[str, str]]:
    """Bytt ut navn og koder på enheter med E1, E2 ... Returnerer også nøkkelen tilbake til navnene."""
    enheter = d.enheter()
    nokler = {e["kode"]: f"E{i}" for i, e in enumerate(enheter, 1)}
    for e in sorted(enheter, key=lambda x: -len(x["navn"])):
        navn = e["navn"]
        for form in (navn, navn.removesuffix(" og SFO"), navn.removeprefix("Enhet for "), e["kode"]):
            tekst = re.sub(rf"\b{re.escape(form)}(?:n|en|s)?\b", nokler[e["kode"]], tekst, flags=re.IGNORECASE)
    navn = {e["kode"]: e["navn"] for e in enheter}

    def ett_ord(m: re.Match) -> str:
        treff = _navnetreff(navn, [m[0].lower()])
        return nokler[treff[0]] if treff else m[0]
    return re.sub(r"[A-Za-zÆØÅæøåÉéÜü]+", ett_ord, tekst), {nokler[k]: n for k, n in navn.items()}


def _kr(v: float) -> str:
    return f"{abs(round(v)):,}".replace(",", " ") + " kr"


def tolk(d: Okonomidata, sporsmal: str) -> dict | None:
    """Tolk spørsmålet. None betyr at det ikke spør om tall."""
    tekst = " ".join(sporsmal.lower().split())
    antall_ord = len(ORD.findall(tekst))
    enheter = {e["kode"]: e for e in d.enheter()}
    funksjoner = dict(d._sporr("SELECT DISTINCT Funksjon, KOSTRA_Funksjon_Navn FROM f", []))
    kontoer = dict(d._sporr("SELECT DISTINCT Konto, Kontonavn FROM f", []))
    arter = d._sporr("SELECT DISTINCT art, Konto FROM f", [])
    merknader: list[str] = []

    # Enheter: hele navnet først, så «Vennesla skole» ikke forveksles med «Vennesla ungdomsskole».
    rest, valgte = tekst, []
    for kode, e in sorted(enheter.items(), key=lambda x: -len(x[1]["navn"])):
        navn = e["navn"].lower()
        for form in (navn, navn.removesuffix(" og sfo"), navn.removeprefix("enhet for ")):
            if re.search(rf"\b{re.escape(form)}(?:n|en|s)?\b", rest):
                rest = re.sub(rf"\b{re.escape(form)}(?:n|en|s)?\b", " ", rest)
                valgte.append(kode)
                break
    tall = re.findall(r"(?<![\d§.,-])(?<!§ )\b\d+\b(?![.,-]\d)", rest)
    valgte += [t for t in tall if t in enheter]
    valgte += _navnetreff({k: e["navn"] for k, e in enheter.items()}, ORD.findall(rest))
    valgte = sorted(set(valgte))
    sikker = bool(valgte)
    enhetstype = None
    if not valgte:
        enhetstype = next((t for t, (_, m) in TYPER.items() if _har(m, rest)), None)
        if enhetstype:
            valgte = [k for k, e in enheter.items() if e["type"] == enhetstype]

    if not enhetstype and not valgte and (m := re.search(r"hvilken (skole|barnehage)\b", rest)):
        enhetstype = "school" if m[1] == "skole" else "kindergarten"
        valgte = [k for k, e in enheter.items() if e["type"] == enhetstype]

    # Funksjon og konto. Ordet som ga enhetstypen, skal ikke også gi funksjonen «Barnehager».
    ord_ = [o for o in ORD.findall(rest) if not (enhetstype and _har(r"skole\w*|barnehage\w*", o))]
    nevnt_funksjon = re.findall(r"\bfunksjon(?:en)? (\d{3})\b", rest)
    funksjon = [t for t in nevnt_funksjon if t in funksjoner]
    if not funksjon and antall_ord <= 2 and not _har("art", rest):
        funksjon = [t for t in tall if t in funksjoner]
    merknader += [f"Tallene har ingen funksjon {t}." for t in nevnt_funksjon if t not in funksjoner]
    konto = [t for t in tall if t in kontoer]
    konto += [k for a, k in arter if re.search(rf"\b(?:art|konto) {a}\b", rest)]
    merknader += [f"Tallene har ingen konto {t}." for t in tall if len(t) == 6 and t not in kontoer]
    sikker = sikker or bool(funksjon or konto)
    if not funksjon:
        funksjon = _navnetreff(funksjoner, ord_)
    if not konto:
        konto = _navnetreff(kontoer, ord_)
    kategori = None if konto else next((k for k, m in KATEGORIER.items() if _har(m, rest)), None)

    # Måned og år
    maaned, bare_maaned = d.siste_maaned, False
    nevnt = [i for i, m in enumerate(MAANEDER, 1) if _har(m, rest)]
    if nevnt and nevnt[-1] <= d.siste_maaned:
        maaned, bare_maaned = nevnt[-1], True
    elif nevnt:
        merknader.append(f"Regnskapet for {MAANEDER[nevnt[-1] - 1]} er ikke avsluttet. "
                         f"Viser tall til og med {MAANEDER[maaned - 1]}.")
    if len(nevnt) > 1:
        merknader.append(f"Du nevnte flere måneder. Viser {MAANEDER[maaned - 1]}.")
    merknader += [f"Tallene gjelder bare {d.aar}, ikke {t}." for t in tall
                  if re.fullmatch(r"20[0-4]\d", t) and int(t) != d.aar]

    # Mål, rangering og gruppering
    nevnt_maal = next((m for m, monster in MAAL if _har(monster, rest)), None)
    maal = nevnt_maal or "avvik"
    stigende = _har(MINST, rest) or (maal == "avvik" and _har(r"mindreforbruk\w*|underforbruk\w*", rest))
    rangert = _har(STORST, rest) or _har(MINST, rest)
    topp = re.search(r"\btopp (\d{1,2})\b", rest)
    dimensjon = next((x for x, m in (("funksjon", r"(?:per|hvilken|hvilke) funksjon\w*|funksjoner|funksjonene"),
                                     ("konto", r"(?:per|hvilken|hvilke) konto\w*|kontoer|kontoene"),
                                     ("enhet", r"(?:per|hvilken|hvilke) (?:enhet\w*|skole\w*|barnehage\w*)|"
                                               r"enheter|enhetene")) if _har(m, rest)), None)

    # Er dette et spørsmål om tall? Koder og enhetsnavn er sikre tegn. Ellers må resten av spørsmålet tyde på det.
    filter_ = bool(valgte or funksjon or konto or kategori)
    om_tall = bool(OM_TALL.search(rest) or rangert or dimensjon or nevnt or antall_ord <= 3)
    if not sikker and (OM_REGLER.search(tekst) or not ((nevnt_maal and om_tall) or (filter_ and om_tall))):
        return None

    if dimensjon is None:
        dimensjon = "enhet" if len(valgte) != 1 else "funksjon" if konto else "konto"
    return {"enheter": valgte, "enhetstype": enhetstype, "funksjoner": sorted(set(funksjon)),
            "kontoer": sorted(set(konto)), "kategori": kategori, "maaned": maaned, "bare_maaned": bare_maaned,
            "maal": maal, "stigende": stigende, "topp": int(topp[1]) if topp and int(topp[1]) else None,
            "rangert": rangert, "dimensjon": dimensjon, "merknader": merknader,
            "navn": {"enheter": {k: e["navn"] for k, e in enheter.items()}, "funksjoner": funksjoner,
                     "kontoer": kontoer}}


def _sum(d: Okonomidata, t: dict, maaned: int, dimensjon: str | None) -> list[tuple]:
    kode, navn = DIMENSJONER[dimensjon] if dimensjon else ("NULL", "NULL")
    vilkaar, verdier = ["maaned = ?"], [maaned]
    for kolonne, koder in (("Ansvar", t["enheter"]), ("Funksjon", t["funksjoner"]), ("Konto", t["kontoer"]),
                           ("kategori", [t["kategori"]] if t["kategori"] else [])):
        if koder:
            vilkaar.append(f"{kolonne} IN ({', '.join('?' * len(koder))})")
            verdier += koder
    return d._sporr(f"SELECT {kode}, {navn}, sum(regnskap), sum(budsjett), sum(arsbudsjett) FROM f "
                    f"WHERE {' AND '.join(vilkaar)} GROUP BY 1, 2", verdier)


def _gjelder(t: dict) -> str:
    n = t["navn"]
    if t["enhetstype"]:
        hvem = f"{TYPER[t['enhetstype']][0]} ({len(t['enheter'])} enheter)"
    else:
        hvem = " og ".join(n["enheter"][k] for k in t["enheter"]) or "Alle enheter"
    deler = [hvem] + [f"funksjon {k} {n['funksjoner'][k]}" for k in t["funksjoner"]]
    deler += [f"konto {k} {n['kontoer'][k]}" for k in t["kontoer"]]
    return ", ".join(deler + ([t["kategori"].lower()] if t["kategori"] else []))


def slaa_opp(d: Okonomidata, sporsmal: str) -> dict | None:
    t = tolk(d, sporsmal)
    if t is None:
        return None
    m = t["maaned"]
    svar = {"gjelder": _gjelder(t), "aar": d.aar, "maaned": m, "maal": t["maal"], "dimensjon": t["dimensjon"],
            "merknader": t["merknader"], "total": None, "maaned_alene": None, "linjer": [], "flere": 0}
    total = _sum(d, t, m, None)
    if not total:
        return svar | {"konklusjon": "Det er ikke ført budsjett eller regnskap på denne kombinasjonen."}
    r, b, a = total[0][2:]
    svar["total"] = _linje(r, b, a, m)
    if t["bare_maaned"]:
        # Beløpene er akkumulerte, så måneden alene er forskjellen fra måneden før.
        fr, fb = _sum(d, t, m - 1, None)[0][2:4] if m > 1 else (0.0, 0.0)
        svar["maaned_alene"] = {"regnskap": round(r - fr, 2), "budsjett": round(b - fb, 2),
                                "avvik": round((r - fr) - (b - fb), 2)}
    linjer = [{"kode": x[0], "navn": x[1], **_linje(x[2], x[3], x[4], m)} for x in _sum(d, t, m, t["dimensjon"])]
    linjer.sort(key=lambda x: x[t["maal"]], reverse=not t["stigende"])
    antall = t["topp"] or len(linjer)
    svar["linjer"], svar["flere"] = linjer[:antall], max(0, len(linjer) - antall)
    return svar | {"konklusjon": _konklusjon(svar, t)}


def _konklusjon(svar: dict, t: dict) -> str:
    tot, mnd = svar["total"], MAANEDER[svar["maaned"] - 1]
    if t["rangert"] and svar["linjer"]:
        x = svar["linjer"][0]
        belop = _kr(x[t["maal"]])
        if t["maal"] in ("avvik", "arsavvik"):
            hva = f"{belop} {'over' if x[t['maal']] > 0 else 'under'} budsjettet"
            naar = "i lineær årsprognose" if t["maal"] == "arsavvik" else f"til og med {mnd}"
        else:
            hva = f"{belop} i {'årsbudsjett' if t['maal'] == 'arsbudsjett' else t['maal']}"
            naar = f"for {svar['aar']}" if t["maal"] == "arsbudsjett" else f"til og med {mnd}"
        return f"{'Lavest' if t['stigende'] else 'Høyest'}: {x['navn']} med {hva} {naar}."
    if t["maal"] == "arsavvik":
        v = tot["arsavvik"]
        return (f"Lineær prognose for {svar['aar']} er {_kr(tot['prognose'])}. "
                f"Det er {_kr(v)} {'over' if v > 0 else 'under'} årsbudsjettet.")
    if t["maal"] == "arsbudsjett":
        return f"Årsbudsjettet for {svar['aar']} er {_kr(tot['arsbudsjett'])}."
    v = tot["avvik"]
    slutt = "Det er likt med budsjettet." if not round(v) else \
        f"Det er {_kr(v)} {'mer' if v > 0 else 'mindre'} enn budsjettet på {_kr(tot['budsjett'])}."
    return f"Regnskapet til og med {mnd} er {_kr(tot['regnskap'])}. {slutt}"
