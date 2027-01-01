"""Leser lover og forskrifter i Lovdatas XML-format og deler dem i én eller flere tekstbiter per paragraf.

XML-en har ingen sider. Tekstbitene får derfor side 0, og visningene viser paragrafen i stedet.
Endringsnoter («Endret ved lov …»), fotnoter og opphevede paragrafer er ikke med.
"""

import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from src.vector_search.chunk import Tekstbit, normalize_paragraph, split_lines
from src.vector_search.extract import Line

logger = logging.getLogger(__name__)
UTEN_SIDE = 0
HOPP_OVER = {"changesToParent", "footnotes", "footnotereference"}
DATO = re.compile(r"\d{4}-\d{2}-\d{2}")
PARAGRAF = re.compile(r"(§|Artikkel|Art\.)\s*(\d+(?:-\d+)*(?:\s?[a-zæøå])?)", re.IGNORECASE)
BLOKKER = {"article", "p", "li", "ol", "ul", "table", "tr", "br", "div", "blockquote"}


class LovdataFormatfeil(Exception):
    """Filen har ikke strukturen parseren kjenner."""


def _klasser(el: ET.Element) -> set[str]:
    return set((el.get("class") or "").split())


def _linjer(el: ET.Element) -> list[str]:
    """Én linje per ledd og listepunkt. Listemerket, som «a.», står foran punktet."""
    deler: list[str] = []

    def les(node: ET.Element) -> None:
        if not _klasser(node) & HOPP_OVER:
            blokk = node.tag in BLOKKER
            if blokk:
                deler.append("\n")
            if node.tag == "li" and node.get("data-name"):
                deler.append(node.get("data-name") + "\x00")
            deler.append(node.text or "")
            for barn in node:
                les(barn)
                deler.append(barn.tail or "")
            if blokk or node.tag in ("td", "th"):
                deler.append("\n" if blokk else " ")

    les(el)
    # Merket og teksten står i hvert sitt element, men hører til samme linje.
    tekst = re.sub(r"\x00\s*", " ", "".join(deler))
    return [linje for rad in tekst.split("\n") if (linje := " ".join(rad.split()))]


def _tekst(el: ET.Element | None) -> str:
    return " ".join(_linjer(el)) if el is not None else ""


def _overskrift(el: ET.Element) -> ET.Element | None:
    return next((barn for barn in el if re.fullmatch(r"h[1-6]", barn.tag)), None)


def _del_lange(linje: str, maks: int) -> list[str]:
    return [linje] if len(linje) <= maks else re.split(r"(?<=[.;:])\s+(?=[A-ZÆØÅ])", linje)


def les_lovdata(fil: Path, maks_tegn: int = 1500) -> tuple[str | None, list[Tekstbit]]:
    """Gir datoen for siste endring i kraft, og tekstbitene."""
    try:
        rot = ET.parse(fil).getroot()
    except ET.ParseError as exc:
        raise LovdataFormatfeil(f"{fil.name}: ugyldig XML ({exc})") from exc
    hode = {navn: _tekst(dd) for dd in rot.iter("dd") for navn in _klasser(dd)}
    versjon = DATO.search(hode.get("lastChangeInForce", "")) or DATO.search(hode.get("dateInForce", ""))
    kropp = next((el for el in rot.iter("main") if "documentBody" in _klasser(el)), None)
    if kropp is None:
        raise LovdataFormatfeil(f"{fil.name}: fant ikke documentBody")

    biter: list[Tekstbit] = []
    utenfor: list[str] = []

    def paragraf(el: ET.Element, kapittel: str | None) -> None:
        overskriftselement = _overskrift(el)
        seksjon = _tekst(overskriftselement)
        treff = PARAGRAF.match(seksjon)
        if not treff:
            raise LovdataFormatfeil(f"{fil.name}: ukjent paragrafoverskrift «{seksjon[:60]}»")
        if seksjon.endswith("(Opphevet)") or seksjon.endswith("(Oppheva)"):
            return
        nummer = normalize_paragraph(treff[2])
        linjer = [seksjon]
        for barn in el:
            if barn is not overskriftselement:
                linjer += [del_ for linje in _linjer(barn) for del_ in _del_lange(linje, maks_tegn)]
        for del_ in split_lines([Line(x, UTEN_SIDE, 0.0, False) for x in linjer], maks_tegn):
            biter.append(Tekstbit(len(biter) + 1, seksjon, nummer if treff[1] == "§" else f"art{nummer}", kapittel,
                                  UTEN_SIDE, UTEN_SIDE, "\n".join(x.tekst for x in del_)))

    def gaa(el: ET.Element, kapittel: str | None) -> None:
        for barn in el:
            klasser = _klasser(barn)
            if klasser & HOPP_OVER or re.fullmatch(r"h[1-6]", barn.tag):
                continue
            if "legalArticle" in klasser:
                paragraf(barn, kapittel)
            elif barn.tag == "section":
                gaa(barn, _tekst(_overskrift(barn)) or kapittel)
            elif next((x for x in barn.iter() if "legalArticle" in _klasser(x)), None) is not None:
                gaa(barn, kapittel)
            else:
                utenfor.extend(_linjer(barn))

    gaa(kropp, None)
    if not biter:
        raise LovdataFormatfeil(f"{fil.name}: fant ingen paragrafer")
    if utenfor:
        logger.warning("%s: tekst utenfor paragrafene er ikke med: %s", fil.name, " / ".join(utenfor)[:200])
    return (versjon[0] if versjon else None), biter
