"""Innholdet i hver fane. Alle tall kommer ferdig beregnet fra src/okonomi."""

from datetime import datetime
from urllib.parse import quote

import pandas as pd
import streamlit as st

from src.dashboard import figurer
from src.dashboard.tekst import MAANED, MND, RAG, etikett, funn, kr, prosent, ren
from src.okonomi.arsak import MONSTER, kontrollsporsmal
from src.okonomi.prognose import HOVEDMETODE, INTERVALLMETODE
from src.okonomi.tiltak import TALLFESTET_KORT, nodvendig_andel, simuler

STATUSIKON = {"administrativ": ":material/check_circle:", "vilkar": ":material/rule:", "politisk": ":material/gavel:",
              "avklar": ":material/help:", "stanset": ":material/block:"}
TYPENAVN = {"variabel_lonn": "Variabel lønn", "innkjop": "Innkjøp", "vakanse": "Vakante stillinger",
            "bemanningsplan": "Bemanningsplan"}


def farger() -> figurer.Farger:
    return figurer.MORK if st.context.theme.type == "dark" else figurer.LYS


def _hoyde(rader: int) -> int:
    return 70 + 34 * rader


def _tabell(df: pd.DataFrame, alt: str, **kolonner) -> None:
    st.dataframe(df, hide_index=True, alt=alt, height="content", column_config=kolonner or None)


def nokkeltall(analyse: dict) -> None:
    t, k = analyse["rapport"]["total"], analyse["prognose"]["kontroll"]
    ikon, status = RAG[t["rag"]]
    st.markdown(f"{ikon} **{status}**")
    with st.container(horizontal=True):
        st.metric("Avvik hittil i år", kr(t["avvik"], True), f"{prosent(t['avvik_andel'], True)} av budsjettet",
                  delta_color="inverse", border=True)
        st.metric("Prognose for årsavvik", kr(t["arsavvik"], True),
                  f"{prosent(t['arsavvik'] / t['arsbudsjett'], True)} av årsbudsjettet", delta_color="inverse",
                  border=True, help="Lineær framskriving, samme metode som i Power BI og Excel.")
        st.metric("Avvik i en normal måned", kr(k["snitt"], True), "Snitt uten juni og juli", delta_color="off",
                  delta_arrow="off", border=True)


def enhetsoversikt(analyse: dict) -> None:
    st.subheader("Alle enheter")
    arsak = {x["kode"]: x for x in analyse["arsak"]["per_enhet"]}
    _tabell(pd.DataFrame([{
        "Enhet": f"/?enhet={quote(etikett(x))}#{etikett(x)}", "Avvik": x["avvik"],
        "Andel": x["avvik_andel"], "Årsavvik": x["arsavvik"], "Status": RAG[x["rag"]][1],
        "Per måned": list(arsak[x["kode"]]["per_maaned"].values())} for x in analyse["rapport"]["per_enhet"]]),
        "Avvik, prognose og status per enhet, størst merforbruk øverst",
        Enhet=st.column_config.LinkColumn("Enhet", display_text=r"#(.+)$", width="medium"),
        Avvik=st.column_config.NumberColumn("Avvik hittil, kr", format="localized", step=1),
        Andel=st.column_config.NumberColumn("Av budsjettet", format="percent"),
        Årsavvik=st.column_config.NumberColumn("Prognose årsavvik, kr", format="localized", step=1),
        **{"Per måned": st.column_config.BarChartColumn(f"Avvik jan–{MND[analyse['arsak']['maaned']]}")})


def oversikt(analyse: dict, enhet: dict | None) -> None:
    a, p, f = analyse["arsak"], analyse["prognose"], farger()
    nokkeltall(analyse)
    if enhet is None:
        enhetsoversikt(analyse)
    st.subheader("Hvorfor avviket oppstår")
    for navn, tekst in funn(a, p):
        st.markdown(f"**{navn}:** {ren(tekst)}")
    venstre, hoyre = st.columns(2)
    with venstre.card("Avvik per måned", caption="Tusen kroner. Stiplet: snitt i normale måneder og grenser for tilfeldig variasjon"):
        st.echarts_chart(figurer.kontrolldiagram(p["avvik"], p["kontroll"], f), height=340, key="kontroll",
                         alt=signaltekst(p["kontroll"]))
        st.caption(signaltekst(p["kontroll"]))
    with hoyre.card("Fra null til samlet avvik", caption="Tusen kroner per konto"):
        st.echarts_chart(figurer.fossefall([(x["navn"], x["avvik"]) for x in a["per_konto"]], "Samlet avvik", f),
                         height=340, key="foss", alt=f"{a['per_konto'][0]['navn']} trekker avviket mest opp")


def signaltekst(k: dict) -> str:
    if k["nedre"] is None:
        return "For få måneder til å beregne grenser."
    if not k["signaler"]:
        return "Ingen måned ligger utenfor grensene for tilfeldig variasjon."
    return ("Utenfor grensene for tilfeldig variasjon: " + ", ".join(MAANED[m] for m in k["signaler"])
            + ". Disse månedene har trolig en egen årsak.")


def arsaker(analyse: dict, enhet: dict | None) -> None:
    a, f = analyse["arsak"], farger()
    with st.card("Kontoene forklart", caption="Nivå er snittet av normale måneder. Juni og juli er avviket fra det nivået"):
        _tabell(pd.DataFrame([{
            "Konto": f"{x['kode']} {x['navn']}", "Avvik": x["avvik"], "Nivå": x["niva"], "Juni og juli": x["periodisering"],
            "Andel": x["andel"], "Kommunen": x["kommunen_andel"], "Mønster": MONSTER[x["monster"]],
            "Treff": f"{x['treff']} av {x['normale']}"} for x in a["per_konto"]]),
            "Avvik per konto delt i varig nivå og utslag i juni og juli",
            **{n: st.column_config.NumberColumn(f"{n}, kr", format="localized", step=1)
               for n in ("Avvik", "Nivå", "Juni og juli")},
            Andel=st.column_config.NumberColumn("Av budsjettet", format="percent"),
            Kommunen=st.column_config.NumberColumn("Kommunen samlet", format="percent"),
            Treff=st.column_config.TextColumn("Måneder med merforbruk"))
    if enhet is None:
        with st.card("Hvor avviket er størst i forhold til budsjettet", caption="Prosent av budsjettet per enhet og konto"):
            st.echarts_chart(figurer.varmekart(a["kart"], f, andel=True), height=_hoyde(11), key="kart",
                             alt="Annen lønn har høyest avviksprosent i alle enheter"
                             if a["per_konto"][0]["enheter_over"] == a["antall_enheter"] else "Avviksprosent per enhet og konto")
        with st.card("Felles eller eget", caption="Felles nivå er enhetens budsjett ganger kommunens avviksprosent per konto"):
            st.echarts_chart(figurer.felles_eget(a["felles_eget"], f), height=_hoyde(len(a["felles_eget"])), key="felles",
                             alt="Det meste av avviket i hver enhet følger kommunens felles nivå")
    else:
        with st.card("Når avviket oppstår på hver konto", caption="Tusen kroner"):
            st.echarts_chart(figurer.varmekart(
                [(x["navn"], MND[m], v) for x in a["per_konto"] for m, v in x["per_maaned"].items()], f, andel=False),
                height=_hoyde(len(a["per_konto"])), key="kart", alt="Avvik per konto og måned")
        fe = a["felles_eget"][0]
        with st.container(horizontal=True):
            st.metric("Felles nivå", kr(fe["felles"], True), border=True,
                      help="Avviket enheten ville hatt med samme avviksprosent som kommunen på hver konto.")
            st.metric("Enhetens eget avvik", kr(fe["eget"], True), border=True,
                      help="Resten. Negativt betyr at enheten ligger bedre an enn kommunen samlet.")
    with st.card("Avvik per tjeneste", caption="Tusen kroner"):
        st.echarts_chart(figurer.rangering([(x["navn"], x["avvik"]) for x in a["per_funksjon"]], f),
                         height=_hoyde(len(a["per_funksjon"])), key="funksjon",
                         alt=f"{a['per_funksjon'][0]['navn']} har størst avvik")
    if a["total"]["avvik"] > 0:
        with st.card("Må avklares av enheten", icon=":material/quiz:"):
            st.markdown("Tallene viser hvor og når avviket oppstår, men ikke hvorfor. Antall årsverk, timer og fravær er "
                        f"ikke med i datagrunnlaget. Spørsmål om {ren(a['per_konto'][0]['navn'])}:")
            st.markdown("\n".join(f"- {ren(s)}" for s in kontrollsporsmal(a["per_konto"][0]["kode"])))


def prognose(analyse: dict) -> None:
    p, slutt = analyse["prognose"], analyse["prognose"]["kurve"][-1]
    with st.card("Akkumulert avvik gjennom året", caption=f"Kroner. Prognosen bruker metoden «{INTERVALLMETODE}»"):
        st.echarts_chart(figurer.vifte(p["kurve"], farger()), height=380, key="vifte",
                         alt=f"Avviket går mot {kr(slutt['avvik'], True)} ved årets slutt")
        if slutt["nedre"] is not None:
            st.markdown(f"Ventet årsavvik er **{kr(slutt['avvik'], True)}**, med 80 % intervall fra "
                        f"{kr(slutt['nedre'], True)} til {kr(slutt['ovre'], True)}.")
    with st.card("Metodene sammenlignet", caption="Ettertesten lar hver metode spå kjente måneder uten å se dem"):
        beste = min((m["feil"] for m in p["metoder"] if m["feil"] is not None), default=None)
        _tabell(pd.DataFrame([{
            "Metode": m["navn"], "Årsavvik": m["arsavvik"], "Feil": m["feil"],
            "Merknad": ", ".join(t for t, vis in (("Brukes i tiltakene", m["navn"] == HOVEDMETODE),
                                                  ("Lavest feil i ettertesten", m["feil"] is not None and m["feil"] == beste))
                                 if vis)} for m in p["metoder"]]),
            "Årsavvik og ettertestet feil for hver prognosemetode",
            Årsavvik=st.column_config.NumberColumn("Årsavvik, kr", format="localized", step=1),
            Feil=st.column_config.NumberColumn("Snittfeil per måned, kr", format="localized", step=1))
    st.info(f"Prognosen bygger på {p['maaned']} måneder i ett år, og intervallet på {p['antall_normale']} normale måneder. "
            "Sesong over flere år kan ikke beregnes. Intervallet dekker vanlig variasjon mellom måneder, men ikke "
            "lønnsoppgjør, refusjoner eller posteringer i årsavslutningen.", title="Hva prognosen ikke fanger opp",
            icon=":material/info:")


def _kilder(k: dict) -> None:
    for g in k["begrunnelse"]:
        st.markdown(f"- {ren(g)}")
    for h in k["hjemler"]:
        sted = f"{h['dokument']} {h['sted']}" + (f", side {h['side']}" if h["side"] else "")
        ikon = ":material/verified:" if h["bekreftet"] else ":material/help:"
        merke = "Ordrett i kilden" if h["bekreftet"] else "Ikke bekreftet i kilden"
        st.markdown(f"{ikon} **{ren(sted)}** ({merke}): «{ren(h['sitat'])}»"
                    + (f" {ren(h['advarsel'])}" if h["advarsel"] else ""))


def _tiltak(a: dict, ai: bool) -> None:
    k = a["kontroll"]
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            st.markdown(f"**{ren(a['tittel'])}**")
            st.markdown(f"**{kr(a['belop'])}**")
        st.markdown(ren(a["tekst"]))
        if ai and a.get("risiko"):
            st.markdown(f"Risiko: {ren(a['risiko'])}")
        st.markdown(f"{STATUSIKON[k['status']]} {k['etikett']}. Beslutter: {ren(k['organ'])}.")
        with st.expander("Hjemmel og begrunnelse"):
            _kilder(k)


INGEN_MAANEDER = "Regnskapet er avsluttet for hele året. Tiltak på kort sikt gir derfor ingen beregnet innsparing."


def _igjen(maaneder: int) -> str:
    """Perioden tiltak på kort sikt virker i, regnet fra siste avsluttede regnskapsmåned."""
    if maaneder <= 0:
        return "uten måneder igjen av året"
    if maaneder == 1:
        return "for 1 måned: desember"
    return f"for {maaneder} måneder: {MAANED[13 - maaneder]} til desember"


def _simulator(enheter: list[dict], satser: dict[str, float], maaneder: int) -> None:
    if not maaneder:
        st.info(INGEN_MAANEDER)
        return
    with st.card("Regn på egne tiltak", icon=":material/tune:",
                 caption=f"Virkning i år, {_igjen(maaneder)}"):
        behov = sum(e["behov"] for e in enheter)
        krav = nodvendig_andel(enheter, behov, maaneder)
        if behov > 0:
            st.markdown("Reduksjonen som trengs hvis ett tiltak skal dekke hele merforbruket: " + ", ".join(
                f"{TYPENAVN[t].lower()} {prosent(v)}" for t, v in krav.items() if v is not None) + "."
                + (" Over 100 % betyr at tiltaket ikke er nok alene." if any((v or 0) > 1 for v in krav.values()) else ""))
        andeler = {}
        for t, kolonne in zip(TALLFESTET_KORT, st.columns(3)):
            topp = round(satser[t] * 100)
            andeler[t] = kolonne.slider(f"{TYPENAVN[t]}, reduksjon i prosent", 0, topp, 0, key=f"sim_{t}",
                                        help=f"Taket er {topp} %, satt i config/tiltak.yaml.") / 100
        s = simuler(enheter, maaneder, andeler)
        rader = [("Ventet årsavvik", s["uten"])] + [(TYPENAVN[t], -v) for t, v in s["deler"].items() if v]
        st.echarts_chart(figurer.fossefall(rader, "Etter tiltak", farger(), start="ja"), height=_hoyde(5), key="sim",
                         alt=f"Årsavviket går fra {kr(s['uten'], True)} til {kr(s['med'], True)}")
        st.markdown(f"Innsparing **{kr(s['innsparing'])}**. Årsavvik etter tiltak **{kr(s['med'], True)}**.")


def _regler(plan: dict) -> None:
    kort, lang = plan["kort"], plan["lang"]
    st.caption("Beløp, tak, status og hjemmel settes av faste regler. Sitatene slås opp ordrett i dokumentene i data/pdf.")
    if not plan["indeks"]:
        st.warning("Regelverksindeksen mangler, så ingen hjemmel er bekreftet. Alle tiltak må avklares.")
    if kort["behov"] <= 0:
        st.success("Prognosen viser ikke noe merforbruk, så det trengs ingen tiltak nå.")
    elif not kort["maaneder"]:
        st.info(INGEN_MAANEDER)
    for navn, del_, forklaring in (
            ("Kort sikt", kort, f"Behovet er ventet merforbruk i år. Tiltakene regnes {_igjen(kort['maaneder'])}."),
            ("Lang sikt", lang, "Behovet er merforbruket i driften neste år pluss inndekning av årets underskudd.")):
        if del_["tiltak"]:
            st.subheader(navn)
            st.markdown(f"Behov {kr(del_['behov'])}, dekket {kr(del_['dekket'])}, udekket {kr(del_['udekket'])}. {forklaring}")
            for a in sorted(del_["tiltak"], key=lambda a: a["type"] not in TYPENAVN):
                _tiltak(a, ai=False)


def _ai(utkast: dict[str, dict], grunn: str, enhet: dict | None) -> None:
    if not utkast:
        st.info(f"{grunn} Lag et utkast med kommandoen under.")
        st.code(f"python -m src.agents.lag_utkast --modell lokal --enhet {enhet['kode'] if enhet else 'samlet'}",
                language="powershell")
        return
    valg = next(iter(utkast))
    if len(utkast) > 1:
        valg = st.segmented_control("Modell", list(utkast), default=valg, required=True, key="modell")
    r = utkast[valg]["resultat"]
    st.caption(f"Skrevet av {ren(r['modell'])} {datetime.fromisoformat(utkast[valg]['laget']):%d.%m.%Y}. Modellen velger "
               "tiltak og skriver teksten. Faste regler setter beløp, status og hjemmel. En økonomirådgiver må godkjenne "
               "forslagene.")
    # Stansede forslag strider mot en lovfestet rettighet og vises aldri.
    synlige = [a for a in r["tiltak"] if a["kontroll"]["status"] != "stanset"]
    if not synlige:
        st.info("Ingen av forslagene besto kontrollen mot regelverket.")
    for a in synlige:
        _tiltak(a, ai=True)
    for m in r["merknader"]:
        st.caption(ren(m))


def tiltak(plan: dict, utkast: dict[str, dict], grunn: str, enhet: dict | None, satser: dict[str, float]) -> None:
    regler, simulator, ai = st.tabs(["Regelbaserte tiltak", "Regn på egne tiltak", "AI-forslag"])
    with regler:
        _regler(plan)
    with simulator:
        _simulator(plan["enheter"], satser, plan["kort"]["maaneder"])
    with ai:
        _ai(utkast, grunn, enhet)
