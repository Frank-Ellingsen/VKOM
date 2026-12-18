"""Henter tekstlinjer med sidetall og skriftinformasjon fra PDF."""

import re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

# Topp- og bunntekst fra nettleserutskrift (Lovdata m.fl.) og sidenummerering.
NOISE = [re.compile(p) for p in (
    r"\d{1,2}/\d{1,2}/\d{2}, \d{1,2}:\d{2} [AP]M",
    r"https?://\S+",
    r".* - Lovdata",
    r"\d+/\d+",
    r"Side \d+ av \d+",
    r".*(\.\s?){4,}.*",  # innholdsfortegnelse med prikkelinjer
)]
PAGE_NUMBER = re.compile(r"\d{1,3}")
SPACES = re.compile(r"[\s   ]+")


@dataclass(frozen=True)
class Line:
    tekst: str
    side: int
    storrelse: float
    fet: bool


def is_noise(text: str) -> bool:
    return any(p.fullmatch(text) for p in NOISE)


def extract_lines(path: Path) -> list[Line]:
    lines: list[Line] = []
    with pymupdf.open(path) as document:
        for number, page in enumerate(document, start=1):
            page_lines = []
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    text = SPACES.sub(" ", "".join(s["text"] for s in line["spans"])).strip()
                    if not text or is_noise(text):
                        continue
                    span = line["spans"][0]
                    bold = bool(span["flags"] & 16) or "bold" in span["font"].lower()
                    page_lines.append(Line(text, number, round(span["size"], 1), bold))
            while page_lines and PAGE_NUMBER.fullmatch(page_lines[0].tekst):
                page_lines.pop(0)
            while page_lines and PAGE_NUMBER.fullmatch(page_lines[-1].tekst):
                page_lines.pop()
            lines.extend(page_lines)
    return lines
