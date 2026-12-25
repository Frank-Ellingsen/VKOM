"""Regelbaserte tiltak på kort og lang sikt. All beregning skjer her, også for AI-forslagene."""

from datetime import date

from src.okonomi.config import load_tiltak

TALLFESTET_KORT = ("variabel_lonn", "innkjop", "vakanse")
TALLFESTET_LANG = ("variabel_lonn", "innkjop", "bemanningsplan")


def forste_tiltaksmaaned(aar: int, siste_maaned: int, i_dag: date) -> int:
    """Første hele måned et tiltak kan virke. 13 betyr at året i praksis er over."""
    if i_dag.year > aar:
        return 13
    if i_dag.year < aar:
        return siste_maaned + 1
    naa = i_dag.month if i_dag.day <= 15 else i_dag.month + 1
    return max(naa, siste_maaned + 1)


def fordel(enheter: list[dict], behov: dict[str, float], typer: tuple[str, ...], satser: dict[str, float],
           maaneder: int) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    """Dekk behovet per enhet i fast rekkefølge, hvert tiltak opp til taket. Returnerer beløp og udekket rest."""
    belop: dict[str, dict[str, float]] = {t: {} for t in typer}
    rest = dict(behov)
    for e in enheter:
        for t in typer:
            kutt = min(rest[e["kode"]], e["base"][t] * satser[t] * maaneder)
            if kutt > 0.5:
                belop[t][e["kode"]] = kutt
                rest[e["kode"]] -= kutt
    return belop, rest


def anbefaling(type_: str, horisont: str, kilde: str, belop: dict[str, float] | None, enheter: list[dict],
               maaneder: int = 0, **ekstra) -> dict:
    regel = load_tiltak()["typer"][type_]
    navn = {e["kode"]: e for e in enheter}
    linjer = [{"kode": k, "navn": navn[k]["navn"], "belop": round(b, 2),
               "andel": round(b / (navn[k]["base"][type_] * maaneder), 4)
               if type_ in navn[k]["base"] and maaneder and navn[k]["base"][type_] else None}
              for k, b in (belop or {}).items()]
    grunnlag = sum(navn[x["kode"]]["base"].get(type_, 0) for x in linjer) * maaneder
    total = sum(x["belop"] for x in linjer)
    return {"type": type_, "horisont": horisont, "kilde": kilde, "tittel": regel["tittel"], "tekst": regel["tekst"],
            "enheter": linjer, "belop": round(total, 2) if linjer else None,
            "andel": round(total / grunnlag, 4) if linjer and grunnlag else None, "merknader": [], **ekstra}


def tiltaksbelop(type_: str, horisont: str, onsket: float, valgt: list[dict], tak: float, maaneder: int,
                 brukt: dict[tuple[str, str, str], float]) -> dict[str, float]:
    """Beløp per enhet for ønsket andel, begrenset av det som er igjen av taket. Oppdaterer brukt."""
    belop: dict[str, float] = {}
    for e in valgt:
        nokkel = (horisont, type_, e["kode"])
        andel = max(0.0, min(onsket, tak - brukt.get(nokkel, 0.0)))
        brukt[nokkel] = brukt.get(nokkel, 0.0) + andel
        kutt = andel * e["base"][type_] * maaneder
        if kutt > 0.5:
            belop[e["kode"]] = kutt
    return belop


def balanse(enheter: list[dict], rest: dict[str, float], inndekning_aar: int, tiltak: list[dict]) -> dict:
    """Behov mot effekt av tiltakene. Effekten teller bare opp til behovet i hver enhet."""
    behov_per = {"kort": {e["kode"]: e["behov"] for e in enheter},
                 "lang": {e["kode"]: e["behov"] + rest[e["kode"]] / inndekning_aar for e in enheter}}
    ut = {}
    for h, behov in behov_per.items():
        effekt = dict.fromkeys(behov, 0.0)
        for a in tiltak:
            if a["horisont"] == h:
                for x in a["enheter"]:
                    effekt[x["kode"]] += x["belop"]
        total = sum(behov.values())
        dekket = sum(min(effekt[k], behov[k]) for k in behov)
        ut[h] = {"behov": round(total, 2), "dekket": round(dekket, 2), "udekket": round(total - dekket, 2)}
    return ut


def kort_sikt(enheter: list[dict], alle: list[dict], maaneder: int, satser: dict[str, float]) -> dict:
    behov = {e["kode"]: e["behov"] for e in enheter}
    belop, rest = fordel(enheter, behov, TALLFESTET_KORT, satser, maaneder)
    tiltak = [anbefaling(t, "kort", "regel", belop[t], enheter, maaneder) for t in TALLFESTET_KORT if belop[t]]
    sum_behov, udekket = sum(behov.values()), sum(rest.values())
    valgt = {e["kode"] for e in enheter}
    ledig = sum(e["ledig"] for e in alle)
    if sum_behov > 0.5:
        tiltak.append(anbefaling("refusjonskontroll", "kort", "regel", None, enheter))
    if udekket > 0.5:
        if ledig > 0.5:
            giver = ", ".join(e["navn"] for e in alle if e["ledig"] > 0.5 and e["kode"] not in valgt) or "enheter i utvalget"
            a = anbefaling("omdisponering", "kort", "regel", None, enheter)
            a["belop"] = round(min(udekket, ledig), 2)
            a["tekst"] += f" Ledig ramme finnes hos: {giver}."
            tiltak.append(a)
        tiltak.append(anbefaling("enhetsfond", "kort", "regel", None, enheter))
        a = anbefaling("budsjettendring", "kort", "regel", None, enheter)
        a["belop"] = round(udekket, 2)
        tiltak.append(a)
    return {"maaneder": maaneder, "behov": round(sum_behov, 2), "dekket": round(sum_behov - udekket, 2),
            "udekket": round(udekket, 2), "ledig": round(ledig, 2), "rest": rest, "tiltak": tiltak}


def lang_sikt(enheter: list[dict], rest_i_aar: dict[str, float], inndekning_aar: int) -> dict:
    """Behov neste år = driftsnivået som ligger over rammen + årlig inndekning av årets udekkede underskudd."""
    if not 1 <= inndekning_aar <= 3:
        raise ValueError("Inndekning må være 1 til 3 år, jf. økonomireglementet kap. 7")
    cfg = load_tiltak()
    strukturelt = sum(e["behov"] for e in enheter)
    inndekning = sum(rest_i_aar.values()) / inndekning_aar
    behov = {e["kode"]: e["behov"] + rest_i_aar[e["kode"]] / inndekning_aar for e in enheter}
    belop, rest = fordel(enheter, behov, TALLFESTET_LANG, cfg["satser"]["lang"], 12)
    udekket = sum(rest.values())
    tiltak = [anbefaling(t, "lang", "regel", belop[t], enheter, 12) for t in TALLFESTET_LANG if belop[t]]
    if inndekning > 0.5:
        a = anbefaling("inndekningsavtale", "lang", "regel", None, enheter)
        a["belop"] = round(sum(rest_i_aar.values()), 2)
        tiltak.append(a)
    if udekket > 0.5:
        a = anbefaling("rammeendring", "lang", "regel", None, enheter)
        a["belop"] = round(udekket, 2)
        tiltak.append(a)
    b = cfg["budsjettforslag"]
    for p in b["tiltak"]:
        berort = [e for e in enheter if p["gjelder"] == e["kode"] or (p["gjelder"] in ("skole", "barnehage") and e[p["gjelder"]])]
        if berort:
            tiltak.append(anbefaling(
                p["type"], "lang", "budsjettforslag", None, berort,
                **{"budsjett": {"belop": p["belop"], "side": p["side"], "sitat": p["sitat"], "fil": b["fil"],
                                "vedtatt": b["vedtatt"]}}) | {"tittel": p["tittel"], "gjelder": [e["kode"] for e in berort]})
    return {"strukturelt": round(strukturelt, 2), "inndekning": round(inndekning, 2), "inndekning_aar": inndekning_aar,
            "behov": round(sum(behov.values()), 2), "dekket": round(sum(behov.values()) - udekket, 2),
            "udekket": round(udekket, 2),
            "generelt_krav": round(sum(e["arsbudsjett"] for e in enheter) * b["forutsetninger"]["generelt_krav"], 2),
            "forslag_vedtatt": b["vedtatt"], "behandling": str(b["behandling"]), "tiltak": tiltak}


def simuler(enheter: list[dict], maaneder: int, andeler: dict[str, float]) -> dict:
    """Skyveknappene: innsparing med valgt reduksjon, uten hensyn til behovet i den enkelte enhet."""
    deler = {t: round(sum(e["base"][t] for e in enheter) * andeler.get(t, 0) * maaneder, 2) for t in TALLFESTET_KORT}
    uten = sum(e["arsavvik"] for e in enheter)
    return {"uten": round(uten, 2), "deler": deler, "innsparing": round(sum(deler.values()), 2),
            "med": round(uten - sum(deler.values()), 2)}


def nodvendig_andel(enheter: list[dict], behov: float, maaneder: int = 12) -> dict[str, float | None]:
    """Hvor stor reduksjon hvert tiltak alene måtte gi for å dekke behovet. Over 1 betyr at det ikke er mulig."""
    ut = {}
    for t in TALLFESTET_LANG:
        grunnlag = sum(e["base"][t] for e in enheter) * maaneder
        ut[t] = round(behov / grunnlag, 4) if grunnlag else None
    return ut
