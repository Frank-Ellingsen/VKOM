"""Avviksanalyse med én fane per budsjettansvar. Start: streamlit run streamlit_app.py

Bare lesing: appen viser tall fra src/okonomi og lagrede AI-utkast. Den kaller ingen språkmodell.
"""

import streamlit as st

from src.dashboard import grunnlag, visninger
from src.dashboard.delbar import lag_html
from src.dashboard.tekst import MAANED, etikett
from src.okonomi.config import load_tiltak
from src.okonomi.rapport import DataFeil

SAMLET = "Alle enheter"
VISNINGER = ["Oversikt", "Årsaker", "Prognose", "Tiltak"]

st.set_page_config(page_title="Avviksanalyse", page_icon=":material/monitoring:", layout="wide")
try:
    v = grunnlag.versjon()
    d = grunnlag.data(v)
except DataFeil as exc:
    st.error(f"{exc}. Lag demonstrasjonsdata med: python -m src.database.generate_pbi --out data/raw/PBI",
             title="Datagrunnlaget mangler")
    st.stop()

st.title("Avviksanalyse", anchor=False)
st.caption(f"Status per {MAANED[d.siste_maaned]} {d.aar}. Avvik er regnskap minus budsjett, og merforbruk er positivt. "
           "Uavhengig porteføljeprosjekt med demonstrasjonsdata, ikke laget for eller brukt av kommunen.")

enheter = {SAMLET: None} | {etikett(e): e for e in d.enheter()}
for fane, (navn, enhet) in zip(st.tabs(list(enheter), key="enhet", bind="query-params"), enheter.items()):
    if not fane.open:
        continue
    with fane:
        kode = enhet["kode"] if enhet else None
        analyse = grunnlag.analyse(v, kode)
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            visning = st.segmented_control("Visning", VISNINGER, default="Oversikt", required=True, key="visning",
                                           bind="query-params", label_visibility="collapsed")
            deling = st.popover("Del", icon=":material/share:")
        plan = grunnlag.plan(v, kode)
        utkast, grunn = grunnlag.ai_utkast(d, kode)
        with deling:
            st.markdown("Rapporten er én fil som åpnes i nettleseren. "
                        + ("Den inneholder bare tallene til denne enheten." if enhet else "**Den viser alle enheter.**"))
            st.download_button("Last ned rapport", lag_html(enhet, analyse, plan, next(iter(utkast.values()), None)),
                               f"statusrapport_{d.aar}_{d.siste_maaned:02d}_{kode or 'samlet'}.html", "text/html",
                               icon=":material/download:", on_click="ignore", key="rapport")
            st.caption("Adressen i nettleseren åpner samme fane og visning, men virker bare på denne maskinen.")
        if visning == "Oversikt":
            visninger.oversikt(analyse, enhet)
        elif visning == "Årsaker":
            visninger.arsaker(analyse, enhet)
        elif visning == "Prognose":
            visninger.prognose(analyse)
        else:
            visninger.tiltak(plan, utkast, grunn, enhet, load_tiltak()["satser"]["tak"])
