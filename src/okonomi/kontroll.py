"""Lovlighetskontroll: hvem kan beslutte tiltaket, og hvilke regler må være oppfylt?

Status settes av faste regler i config/tiltak.yaml. Hver hjemmel slås opp ordrett i regelverksindeksen, og søket
(ord + embedding) henter i tillegg beslektede bestemmelser. En språkmodell kan bare skjerpe statusen.
"""

import logging
import re

from src.okonomi.config import load_tiltak
from src.okonomi.laerernorm import Laerernorm
from src.vector_search.search import Regelverkssok, Treff

logger = logging.getLogger(__name__)

STATUS = {
    "administrativ": "Kan besluttes administrativt",
    "vilkar": "Administrativt, men lovkrav må dokumenteres",
    "politisk": "Krever politisk vedtak",
    "avklar": "Må avklares",
    "stanset": "Stanset",
}
ORGAN = {
    "administrativ": "Kommunedirektøren, eller enhetsleder med skriftlig videredelegering",
    "omdisponering": "Kommunedirektøren i ikke-prinsipielle saker, ellers formannskapet",
    "levekar": "Levekårsutvalget, og kommunestyret når vedtekter eller rammer endres",
    "kommunestyre": "Kommunestyret, etter innstilling fra formannskapet",
}
KUTTSTAMME = r"(?:kutt|reduser|fjern|avvikl|stans|stopp|senk|innskrenk|spar|begrens|halver|avslutt|nedlegg)"
# «Reduser skoleskyssen»: kuttordet står foran rettigheten.
KUTT_FORAN = rf"(?:{KUTTSTAMME}\w*|legge?s? ned)"
# «Skoleskyssen reduseres»: bare passiv og partisipp, ellers treffer «behold skoleskyssen og reduser innkjøp».
KUTT_BAK = rf"(?:{KUTTSTAMME}(?:es|et|t)|legges ned|lagt ned|nedlagt)"
NEKTELSE = r"uten å|uten at|ikke(?! (?:bare|kun)\b)|unngå|aldri"
UNNTAK_FORAN = re.compile(rf"\b(?:{NEKTELSE})\b|\bmot\s*$", re.IGNORECASE)
UNNTAK_I = re.compile(rf"\b(?:{NEKTELSE}|(?:skjerm|bevar|behold|ivareta|oppretthold|oppfyll)\w*|innenfor)\b",
                      re.IGNORECASE)


def normaliser(tekst: str) -> str:
    """Fjern linjeskift, myke bindestreker og kulepunkter som stammer fra PDF-en."""
    return re.sub(r"[\s•]+", " ", tekst.replace("\xad", "")).strip().lower()


def _foreslar_kutt(setning: str, monster: str) -> bool:
    """Sann når setningen foreslår kutt i rettigheten, uansett ordstilling. Nektelser i samme ledd er unntak."""
    # Lookahead gir overlappende treff, så hvert kuttord i setningen vurderes for seg.
    for uttrykk in (rf"(?=(\b{KUTT_FORAN}\b.{{0,70}}?(?:{monster})))", rf"(?=((?:{monster}).{{0,70}}?\b{KUTT_BAK}\b))"):
        for treff in re.finditer(uttrykk, setning, re.IGNORECASE):
            foran = setning[:treff.start()].rsplit(",", 1)[-1][-25:]
            ikke_etter = re.match(r"\s+(?:ikke|aldri)\b(?! (?:bare|kun)\b)", setning[treff.end(1):], re.IGNORECASE)
            if not (UNNTAK_FORAN.search(foran) or UNNTAK_I.search(treff[1]) or ikke_etter):
                return True
    return False


def vernede_rettigheter(tekst: str) -> tuple[list[dict], list[dict]]:
    """Returner (foreslått kuttet, bare omtalt) blant rettighetene i config."""
    kuttes, omtales = [], []
    for vern in load_tiltak()["vern"]:
        if not re.search(vern["monster"], tekst, re.IGNORECASE):
            continue
        kutt = any(_foreslar_kutt(setning, vern["monster"]) for setning in re.split(r"(?<=[.!?])\s+", tekst))
        (kuttes if kutt else omtales).append(vern)
    return kuttes, omtales


class Kontroll:
    laerernorm: Laerernorm | None = None  # uten lærertimer er kontrollen som før

    def __init__(self, sok: Regelverkssok | None, laerernorm: Laerernorm | None = None) -> None:
        self.sok = sok
        self.laerernorm = laerernorm
        self.cfg = load_tiltak()
        self._buffer: dict[str, dict] = {}

    def hjemmel(self, navn: str) -> dict:
        if navn in self._buffer:
            return self._buffer[navn]
        h = self.cfg["hjemler"][navn]
        ut = {"id": navn, "dokument": h["dok"], "sted": f"§ {h['paragraf']}" if "paragraf" in h else h["sted"],
              "sitat": h["sitat"], "bekreftet": False, "side": None, "versjon": None, "advarsel": None}
        if self.sok is not None:
            rader = self.sok.con.execute(
                "SELECT k.tittel, t.tekst, t.side_fra, k.versjon, k.advarsel FROM tekstbiter t "
                "JOIN kilder k USING (dok_id) WHERE t.dok_id = ? AND k.status = 'gjeldende' "
                "AND (?::VARCHAR IS NULL OR t.paragraf = ?) ORDER BY t.nr",
                [h["dok"], h.get("paragraf"), h.get("paragraf")]).fetchall()
            for tittel, tekst, side, versjon, advarsel in rader:
                ut["dokument"] = tittel
                if normaliser(h["sitat"]) in normaliser(tekst):
                    ut |= {"bekreftet": True, "side": side or None, "versjon": versjon, "advarsel": advarsel}
                    break
        if not ut["bekreftet"]:
            logger.warning("Hjemmel %s er ikke bekreftet i indeksen", navn)
        self._buffer[navn] = ut
        return ut

    def relaterte(self, tekst: str, type_: str, berort: list[dict], antall: int = 2) -> list[Treff]:
        """Åpent søk i kildene som er relevante for tiltakstypen og enhetene. Ett treff per bestemmelse."""
        if self.sok is None:
            return []
        kilder = self.cfg["regelsok"]
        dok = list(kilder["alltid"])
        if self.cfg["typer"][type_].get("bemanning"):
            dok += kilder["bemanning"]
        if type_ == "innkjop":
            dok += kilder["innkjop"]
        for felt in ("skole", "barnehage"):
            if any(e[felt] for e in berort):
                dok += kilder[felt]
        unike = {(t.dok_id, t.seksjon): t for t in reversed(self.sok.search(tekst, k=antall * 3, dok_ider=dok).treff)}
        return list(reversed(unike.values()))[:antall]

    def vurder(self, a: dict, enheter: list[dict]) -> dict:
        regel = self.cfg["typer"][a["type"]]
        koder = {x["kode"] for x in a["enheter"]} or set(a.get("gjelder", [])) or {e["kode"] for e in enheter}
        berort = [e for e in enheter if e["kode"] in koder]
        navn, grunner = list(regel["hjemler"]), []
        organ = regel["organ"]

        if a["horisont"] not in regel["horisonter"]:
            return self._svar("stanset", organ, ["Tiltaket kan ikke få virkning i den valgte perioden."], navn)
        fritekst = f"{a['tittel']}. {a['tekst']}" if a["kilde"] == "ai" else ""
        kuttes, omtales = vernede_rettigheter(fritekst)
        if kuttes:
            navn = [h for v in kuttes for h in v["hjemler"]]
            return self._svar("stanset", organ, [
                "Teksten foreslår kutt i " + ", ".join(v["navn"] for v in kuttes) + ", som er lovfestet."], navn)

        if a["kilde"] == "budsjettforslag":
            organ, status = "kommunestyre", "politisk"
            navn = list(dict.fromkeys(["koml_14_2", "del_4_1b", *navn]))
            grunner.append("Tiltaket ligger i kommunedirektørens budsjettforslag. " + (
                "Budsjettet er registrert som vedtatt." if self.cfg["budsjettforslag"]["vedtatt"]
                else "Vedtaket er ikke registrert i appen. Kontroller protokollen."))
        elif organ in ("kommunestyre", "levekar"):
            status = "politisk"
            grunner.append("Saken er prinsipiell eller endrer vedtatte rammer, vedtekter eller forskrift.")
        elif organ == "omdisponering":
            status = "vilkar"
            grunner.append("Kommunedirektøren kan flytte budsjett mellom enheter når saken ikke er prinsipiell og ikke "
                           "strider mot budsjettvedtaket. Ellers avgjør formannskapet.")
        else:
            status = "administrativ"
            grunner.append("Driftstiltak innenfor vedtatt ramme.")

        if regel.get("bemanning"):
            if any(e["barnehage"] for e in berort):
                navn.append("bhl_26")
                grunner.append("Barnehage: grunnbemanningen må være oppfylt etter tiltaket.")
            if any(e["skole"] for e in berort):
                navn.append("oppl_14_2")
                grunner.append("Skole: gruppestørrelsen må være trygg og pedagogisk forsvarlig.")
            if status == "administrativ" and any(e["barnehage"] or e["skole"] for e in berort):
                status = "vilkar"
        if a["type"] in ("vakanse", "bemanningsplan"):
            grunner.append("Drøfting med tillitsvalgte og stillingsvern må vurderes særskilt. Arbeidsmiljøloven må "
                           "kontrolleres utenfor appen.")
        if self.laerernorm:
            linjer, brudd = self.laerernorm.vurder(a, berort)
            grunner += linjer
            if brudd and status in ("administrativ", "vilkar"):
                status = "avklar"
        for v in omtales:
            navn += v["hjemler"]
            grunner.append(f"Teksten omtaler {v['navn']}. Kontroller at rettigheten ikke blir svekket.")
            status = "vilkar" if status == "administrativ" else status
        return self._svar(status, organ, grunner, navn)

    def _svar(self, status: str, organ: str, grunner: list[str], navn: list[str]) -> dict:
        hjemler = [self.hjemmel(n) for n in dict.fromkeys(navn)]
        mangler = [h for h in hjemler if not h["bekreftet"]]
        if mangler and status != "stanset":
            status = "avklar"
            grunner = grunner + ["Ikke bekreftet i regelverksindeksen: "
                                 + ", ".join(f"{h['dokument']} {h['sted']}" for h in mangler) + "."]
        return {"status": status, "etikett": STATUS[status], "organ": ORGAN[organ], "begrunnelse": grunner,
                "hjemler": hjemler, "relaterte": []}


def skjerp(kontroll: dict, grunn: str) -> None:
    """Innvending fra språkmodellen. Kan bare gjøre vurderingen strengere."""
    if kontroll["status"] in ("administrativ", "vilkar"):
        kontroll["status"], kontroll["etikett"] = "avklar", STATUS["avklar"]
    kontroll["begrunnelse"].append(f"Innvending fra AI-gjennomgangen: {grunn}")
