"""ECharts-spesifikasjoner. Rene funksjoner som får ferdige tall, slik at figurene kan testes uten Streamlit.

Rødt er merforbruk og blått er mindreforbruk i alle figurer. Retning, etikett og forklaring sier det samme som fargen.
Figurtypene er valgt etter Financial Times «Visual Vocabulary» og Andy Kriebel «60 Ways to Visualize Time».
"""

from dataclasses import dataclass

import pandas as pd

from src.dashboard.tekst import MND, kr, prosent, tall

OVER, UNDER = "Merforbruk", "Mindreforbruk"


@dataclass(frozen=True)
class Farger:
    over: str
    under: str
    midt: str
    felles: str
    eget: str
    tekst: str
    svak: str
    flate: str


LYS = Farger("#ec4647", "#257de0", "#efefef", "#00b894", "#f47230", "#191919", "#666666", "#ffffff")
MORK = Farger("#eb6263", "#338ced", "#383838", "#00a888", "#e76624", "#efefef", "#9c9c9c", "#191919")


def _stolper(df: pd.DataFrame, kategori: str, f: Farger, liggende: bool) -> dict:
    """Divergerende stolper: én serie per fortegn, så forklaringen navngir fargene."""
    kat, verdi = ("yAxis", "xAxis") if liggende else ("xAxis", "yAxis")
    k, v = ("y", "x") if liggende else ("x", "y")
    etikett = {"show": True, "formatter": "{@etikett}", "color": f.tekst, "fontSize": 11}
    return {
        "legend": {"data": [OVER, UNDER], "top": 0, "left": 0},
        "grid": {"left": 8, "right": 56 if liggende else 12, "top": 36, "bottom": 8, "containLabel": True},
        "tooltip": {"trigger": "item", "formatter": "{b}: {@tekst}"},
        "dataset": {"source": df},
        kat: {"type": "category", "inverse": liggende, "axisTick": {"show": False},
              "axisLabel": {"width": 190, "overflow": "truncate"} if liggende else {}},
        verdi: {"type": "value", "axisLabel": {"formatter": "compact"}, "splitNumber": 4},
        "series": [
            {"type": "bar", "name": navn, "stack": "a", "barMaxWidth": 24, "itemStyle": {"color": farge},
             "encode": {k: kategori, v: navn}, "label": etikett | {"position": plass}}
            for navn, farge, plass in ((OVER, f.over, "right" if liggende else "top"),
                                       (UNDER, f.under, "left" if liggende else "bottom"))]}


def _delt(rader: list[tuple[str, float]], kategori: str) -> pd.DataFrame:
    """Kolonnene som stolpene trenger. Etiketten er i hele tusen, hele beløpet står i verktøytipset."""
    return pd.DataFrame({
        kategori: [n for n, _ in rader],
        OVER: [round(v) if v > 0 else None for _, v in rader],
        UNDER: [round(v) if v <= 0 else None for _, v in rader],
        "etikett": [tall(v / 1000, True) for _, v in rader],
        "tekst": [kr(v, True) for _, v in rader]})


def rangering(rader: list[tuple[str, float]], f: Farger) -> dict:
    """Divergerende stolper sortert etter avvik."""
    return _stolper(_delt(sorted(rader, key=lambda r: -r[1]), "navn"), "navn", f, liggende=True)


def kontrolldiagram(avvik: dict[int, float], grenser: dict, f: Farger) -> dict:
    """Avvik per måned med snitt og grenser for tilfeldig variasjon (XmR)."""
    df = _delt([(MND[m], v) for m, v in avvik.items()], "måned")
    # Bare månedene utenfor grensene får etikett. De andre beløpene står i verktøytipset og i varmekartet.
    df["etikett"] = [t if m in grenser["signaler"] else "" for m, t in zip(avvik, df["etikett"])]
    spek = _stolper(df, "måned", f, liggende=False)
    spek["grid"]["right"] = 84
    linjer = [{"yAxis": grenser[n], "name": navn, "label": {"formatter": navn, "position": "end", "color": f.svak}}
              for n, navn in (("ovre", "Øvre grense"), ("snitt", "Snitt"), ("nedre", "Nedre grense"))
              if grenser[n] is not None]
    spek["series"][0]["markLine"] = {
        "symbol": "none", "silent": True, "data": linjer,
        "lineStyle": {"type": "dashed", "width": 1.5, "color": f.svak}}
    return spek


def fossefall(rader: list[tuple[str, float]], slutt: str, f: Farger, start: str | None = None) -> dict:
    """Fossefall. Med start er første rad en egen sum, ellers bygger bidragene opp fra null."""
    kum, ut = 0.0, []
    for i, (navn, v) in enumerate(rader):
        fra, kum = kum, kum + v
        ut.append((navn, fra, kum, v, "sum" if start and i == 0 else OVER if v > 0 else UNDER))
    ut.append((slutt, 0.0, kum, kum, "sum"))
    # Usynlig stolpe løfter bidraget. Krysser et bidrag null, deles det i en del over og en del under.
    df = pd.DataFrame([{
        "navn": n,
        "løft": round(min(a, b) if min(a, b) > 0 else max(a, b) if max(a, b) < 0 else 0),
        **{serie: round(max(a, b, 0) - max(min(a, b), 0)) if type_ == serie else None for serie in (OVER, UNDER, "sum")},
        **{f"{serie} under": round(min(a, b, 0) - min(max(a, b), 0)) if type_ == serie else None
           for serie in (OVER, UNDER, "sum")},
        # Krysser bidraget null, står etiketten bare på delen over null.
        "etikett": tall(v / 1000, True) if max(a, b) > 0 else "",
        "etikett under": tall(v / 1000, True) if max(a, b) <= 0 else "",
        "tekst": kr(v, True)} for n, a, b, v, type_ in ut])
    serier = [{"type": "bar", "stack": "f", "silent": True, "itemStyle": {"color": "transparent"}, "barMaxWidth": 24,
               "encode": {"y": "navn", "x": "løft"}, "tooltip": {"show": False}}]
    for serie, navn, farge in ((OVER, OVER, f.over), (UNDER, UNDER, f.under), ("sum", "Sum", f.svak)):
        for kol in (serie, f"{serie} under"):
            if df[kol].fillna(0).any():
                under = kol.endswith(" under")
                etikett = {"show": True, "formatter": "{@etikett under}" if under else "{@etikett}", "color": f.tekst,
                           "fontSize": 11, "position": "left" if under else "right"}
                serier.append({"type": "bar", "stack": "f", "name": navn, "itemStyle": {"color": farge},
                               "barMaxWidth": 24, "encode": {"y": "navn", "x": kol}, "label": etikett})
    return {"legend": {"data": list(dict.fromkeys(s["name"] for s in serier[1:])), "top": 0, "left": 0},
            "grid": {"left": 48, "right": 56, "top": 36, "bottom": 8, "containLabel": True},
            "tooltip": {"trigger": "item", "formatter": "{b}: {@tekst}"}, "dataset": {"source": df},
            "yAxis": {"type": "category", "inverse": True, "axisTick": {"show": False},
                      "axisLabel": {"width": 190, "overflow": "truncate"}},
            "xAxis": {"type": "value", "axisLabel": {"formatter": "compact"}, "splitNumber": 4}, "series": serier}


def varmekart(rader: list[tuple[str, str, float | None]], f: Farger, andel: bool) -> dict:
    """Varmekart med felles, symmetrisk skala rundt null. Verdien står i ruten, så fargen er aldri alene."""
    vis = (lambda v: prosent(v, True)) if andel else (lambda v: kr(v, True))
    kort = (lambda v: tall(v * 100, True)) if andel else (lambda v: tall(v / 1000, True))
    df = pd.DataFrame([{"kolonne": k, "rad": r, "verdi": v, "etikett": kort(v), "tekst": vis(v)}
                       for r, k, v in rader if v is not None])
    topp = float(df["verdi"].abs().max()) or 1.0
    return {"grid": {"left": 8, "right": 8, "top": 8, "bottom": 8, "containLabel": True},
            "tooltip": {"trigger": "item", "formatter": "{@rad}, {@kolonne}: {@tekst}"}, "dataset": {"source": df},
            "xAxis": {"type": "category", "data": list(dict.fromkeys(df["kolonne"])), "axisTick": {"show": False},
                      "axisLabel": {"interval": 0, "width": 110, "overflow": "break"}, "splitLine": {"show": False}},
            "yAxis": {"type": "category", "inverse": True, "data": list(dict.fromkeys(df["rad"])),
                      "axisTick": {"show": False}, "axisLabel": {"width": 190, "overflow": "truncate"},
                      "splitLine": {"show": False}},
            "visualMap": {"show": False, "min": -topp, "max": topp, "dimension": "verdi",
                          "inRange": {"color": [f.under, f.midt, f.over]}},
            "series": [{"type": "heatmap", "encode": {"x": "kolonne", "y": "rad", "value": "verdi"},
                        "itemStyle": {"borderColor": f.flate, "borderWidth": 2},
                        "label": {"show": True, "formatter": "{@etikett}", "color": f.tekst}}]}


def vifte(kurve: list[dict], f: Farger) -> dict:
    """Akkumulert avvik med prognose og 80 % intervall. Nullinjen er budsjettet."""
    siste = max(k["maaned"] for k in kurve if k["kjent"])
    # Båndet begynner i siste kjente måned, med bredde null, så prognosen henger sammen med regnskapet.
    df = pd.DataFrame([{
        "måned": MND[k["maaned"]], "Regnskap": k["avvik"] if k["kjent"] else None,
        "Prognose": k["avvik"] if k["maaned"] >= siste else None,
        "Nedre": k["nedre"] if k["maaned"] >= siste else None, "Øvre": k["ovre"] if k["maaned"] >= siste else None}
        for k in kurve]).astype({"Regnskap": float, "Prognose": float, "Nedre": float, "Øvre": float})
    df["bredde"] = df["Øvre"] - df["Nedre"]
    band = {"type": "line", "name": "80 % intervall", "stack": "band", "stackStrategy": "all", "showSymbol": False,
            "silent": True, "tooltip": {"show": False}, "lineStyle": {"width": 0}, "itemStyle": {"color": f.over}}
    linje = {"type": "line", "symbol": "circle", "symbolSize": 8, "itemStyle": {"color": f.over}}
    return {"legend": {"data": ["Regnskap", "Prognose", "80 % intervall"], "top": 0, "left": 0},
            "grid": {"left": 8, "right": 24, "top": 36, "bottom": 8, "containLabel": True},
            "tooltip": {"trigger": "axis", "valueFormatter": "localized"}, "dataset": {"source": df.round(0)},
            "xAxis": {"type": "category", "axisTick": {"show": False}},
            "yAxis": {"type": "value", "axisLabel": {"formatter": "compact"}, "splitNumber": 4},
            "series": [band | {"encode": {"x": "måned", "y": "Nedre"}},
                       band | {"encode": {"x": "måned", "y": "bredde"}, "areaStyle": {"opacity": 0.15}},
                       linje | {"name": "Prognose", "lineStyle": {"width": 2, "type": "dashed"},
                                "encode": {"x": "måned", "y": "Prognose", "tooltip": ["Øvre", "Prognose", "Nedre"]}},
                       linje | {"name": "Regnskap", "lineStyle": {"width": 2},
                                "encode": {"x": "måned", "y": "Regnskap", "tooltip": ["Regnskap"]},
                                "markLine": {"symbol": "none", "silent": True, "data": [{"yAxis": 0}],
                                             "label": {"formatter": "Budsjett", "position": "insideStartTop"},
                                             "lineStyle": {"type": "dashed", "width": 1.5, "color": f.svak}}}]}


def felles_eget(rader: list[dict], f: Farger) -> dict:
    """Stablede stolper: felles nivå for kommunen og enhetens eget avvik fra det."""
    df = pd.DataFrame([{"navn": r["navn"], "Felles nivå": round(r["felles"]), "Eget avvik": round(r["eget"])}
                       for r in sorted(rader, key=lambda r: -(r["felles"] + r["eget"]))])
    return {"legend": {"top": 0, "left": 0}, "dataset": {"source": df},
            "grid": {"left": 8, "right": 24, "top": 36, "bottom": 8, "containLabel": True},
            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}, "valueFormatter": "localized"},
            "yAxis": {"type": "category", "inverse": True, "axisTick": {"show": False},
                      "axisLabel": {"width": 190, "overflow": "truncate"}},
            "xAxis": {"type": "value", "axisLabel": {"formatter": "compact"}, "splitNumber": 4},
            "series": [{"type": "bar", "stack": "a", "name": n, "barMaxWidth": 24,
                        "itemStyle": {"color": farge, "borderColor": f.flate, "borderWidth": 1},
                        "encode": {"y": "navn", "x": n}}
                       for n, farge in (("Felles nivå", f.felles), ("Eget avvik", f.eget))]}
