"""Deler dokumenter i tekstbiter etter paragrafer, artikler og overskrifter."""

import re
from collections import Counter
from dataclasses import dataclass

from src.vector_search.extract import Line

PARAGRAF = re.compile(r"§\s*(\d+(?:-\d+)?(?:\s?[a-z])?)\.?\s+([A-ZÆØÅ(].*)")
ARTIKKEL = re.compile(r"Artikkel\s+(\d+)\.?\s*(.*)")
KAPITTEL = re.compile(r"(Kapittel|KAPITTEL|Kap\.?)\s+[\dIVXLC]+\b.*")
NUMMERERT = re.compile(r"(\d+(\.\d+)*\.?|Til §\s*[\d-]+|(Art )?\d{3})\s+[A-ZÆØÅ].*")
MAKS_OVERSKRIFT = 110


@dataclass(frozen=True)
class Tekstbit:
    nr: int
    seksjon: str
    paragraf: str | None
    kapittel: str | None
    side_fra: int
    side_til: int
    tekst: str


@dataclass
class _Section:
    heading: str
    paragraf: str | None
    kapittel: str | None
    lines: list[Line]
    own_section: bool  # paragraf eller artikkel: korte tekster beholdes


def normalize_paragraph(value: str) -> str:
    return re.sub(r"\s+", "", value).lower()


def _classify(line: Line, body_size: float) -> tuple[str, str | None] | None:
    """Returnerer (art, paragraf) for overskriftslinjer, ellers None."""
    text = line.tekst
    if len(text) > MAKS_OVERSKRIFT:
        return None
    if line.fet and (m := PARAGRAF.fullmatch(text)):
        return "paragraf", normalize_paragraph(m[1])
    if line.fet and (m := ARTIKKEL.fullmatch(text)):
        return "paragraf", f"art{m[1]}"
    if line.fet and KAPITTEL.fullmatch(text):
        return "kapittel", None
    larger = line.storrelse >= body_size + 1.5
    if (line.fet or larger) and (NUMMERERT.fullmatch(text) or larger) and not text.endswith(","):
        return "overskrift", None
    return None


def split_lines(lines: list[Line], max_chars: int) -> list[list[Line]]:
    """Deler en seksjon ved setningsslutt slik at hver del holder seg under max_chars."""
    parts: list[list[Line]] = []
    current: list[Line] = []
    size = 0
    for line in lines:
        if current and size + len(line.tekst) > max_chars:
            cut = next((i + 1 for i in range(len(current) - 1, len(current) // 2 - 1, -1)
                        if current[i].tekst.endswith((".", ":", ";"))), len(current))
            parts.append(current[:cut])
            current = current[cut:]
            size = sum(len(x.tekst) + 1 for x in current)
        current.append(line)
        size += len(line.tekst) + 1
    if current:
        parts.append(current)
    return parts


def chunk_lines(lines: list[Line], title: str, max_chars: int = 1500, min_chars: int = 150,
                innledning: str | None = None) -> list[Tekstbit]:
    """Deler linjene i tekstbiter.

    innledning: navn på seksjonen før første paragraf, artikkel eller kapittel (f.eks. «Fortale»).
    Overskrifter i denne delen, som en tittel brutt over flere linjer, regnes da som vanlig tekst.
    """
    if not lines:
        return []
    sizes: Counter[float] = Counter()
    for line in lines:
        sizes[line.storrelse] += len(line.tekst)
    body_size = sizes.most_common(1)[0][0]

    sections = [_Section(innledning or title, None, None, [], False)]
    kapittel: str | None = None
    in_front_matter = innledning is not None
    for line in lines:
        kind = _classify(line, body_size)
        if in_front_matter and kind is not None and kind[0] in ("paragraf", "kapittel"):
            in_front_matter = False
        if kind is None or in_front_matter:
            sections[-1].lines.append(line)
            continue
        art, paragraf = kind
        if art == "kapittel":
            kapittel = line.tekst
        sections.append(_Section(line.tekst, paragraf, kapittel, [line], art == "paragraf"))

    chunks: list[Tekstbit] = []
    carry: list[Line] = []
    for section in sections:
        body = carry + section.lines
        carry = []
        if section.heading.endswith("(Opphevet)"):
            continue
        # Overskriftslinjen teller ikke som innhold; en overskrift alene slås sammen med neste seksjon.
        content = section.lines[1:] if section.lines and section.lines[0].tekst == section.heading else section.lines
        if sum(len(x.tekst) for x in content) < min_chars and not section.own_section:
            carry = body  # for kort: slås sammen med neste seksjon
            continue
        for part in split_lines(body, max_chars):
            chunks.append(Tekstbit(
                nr=len(chunks) + 1,
                seksjon=section.heading,
                paragraf=section.paragraf,
                kapittel=section.kapittel,
                side_fra=part[0].side,
                side_til=part[-1].side,
                tekst="\n".join(x.tekst for x in part),
            ))
    if carry and chunks:
        last = chunks[-1]
        chunks[-1] = Tekstbit(last.nr, last.seksjon, last.paragraf, last.kapittel, last.side_fra,
                              carry[-1].side, last.tekst + "\n" + "\n".join(x.tekst for x in carry))
    return chunks
