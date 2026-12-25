"""Rapporttall med samme regler som Power BI-modellen i powerbi/.

Faktatabellen er månedlige øyeblikksbilder: beløpene «hittil i år» er allerede akkumulert, så de leses for én
måned og summeres aldri over måneder. Avvik = regnskap - budsjett. Positivt avvik er merforbruk.
"""

from pathlib import Path

import duckdb

from src.okonomi.config import ROOT, load_tiltak

FERIEMAANEDER = (6, 7)
DIMENSJONER = {
    "enhet": ("Ansvar", "Enhet_Navn"),
    "funksjon": ("Funksjon", "KOSTRA_Funksjon_Navn"),
    "konto": ("Konto", "Kontonavn"),
}


class DataFeil(Exception):
    """Datagrunnlaget mangler eller er ugyldig."""


def rag(avvik: float, budsjett: float) -> str:
    """Status for avviket. Inntekter har negativt budsjett, så andelen regnes av absoluttverdien, som i Power BI."""
    grense = load_tiltak()["toleranse"]
    if avvik <= 0:
        return "gronn"
    if avvik <= grense["kroner"] or (budsjett and avvik / abs(budsjett) <= grense["prosent"]):
        return "gul"
    return "rod"


def _linje(regnskap: float, budsjett: float, arsbudsjett: float, maaned: int) -> dict:
    prognose = regnskap / maaned * 12
    avvik = regnskap - budsjett
    return {
        "regnskap": round(regnskap, 2), "budsjett": round(budsjett, 2), "avvik": round(avvik, 2),
        "avvik_andel": round(avvik / abs(budsjett), 4) if budsjett else None, "rag": rag(avvik, budsjett),
        "arsbudsjett": round(arsbudsjett, 2), "prognose": round(prognose, 2),
        "arsavvik": round(prognose - arsbudsjett, 2),
    }


class Okonomidata:
    def __init__(self, mappe: Path | None = None) -> None:
        self.mappe = mappe or ROOT / load_tiltak()["data_mappe"]
        filer = {"fakta": "fact/fact_tbl.csv", "ansvar": "dim/dim_ansvar.csv",
                 "funksjon": "dim/dim_funksjon.csv", "konto": "dim/dim_konto.csv"}
        self.con = duckdb.connect()
        try:
            for tabell, fil in filer.items():
                self.con.read_csv(str(self.mappe / fil), sep=";", header=True, all_varchar=True).create(f"r_{tabell}")
            self.con.execute("""
                CREATE TABLE f AS
                SELECT r.Ansvar, a.Enhet_Navn, a.Enhet_Type, r.Funksjon, fu.KOSTRA_Funksjon_Navn, r.Konto, k.Kontonavn,
                       k.KOSTRA_Art_4Siffer AS art, k.Hovedkategori_Navn AS kategori,
                       year(r.Dato::DATE) AS aar, month(r.Dato::DATE) AS maaned,
                       r."Regnskap hiå. 2026"::DOUBLE AS regnskap, r.Budsjett_HIA::DOUBLE AS budsjett,
                       r.Arsbudsjett::DOUBLE AS arsbudsjett, r.Regnskap_tilgjengelig_tom::DATE AS lukket
                FROM r_fakta r
                LEFT JOIN r_ansvar a ON a.Ansvar_Kode = r.Ansvar
                LEFT JOIN r_funksjon fu ON fu.KOSTRA_Funksjon_ID = r.Funksjon
                LEFT JOIN r_konto k ON k.Kontokode_6Siffer = r.Konto""")
        except duckdb.Error as exc:
            raise DataFeil(f"Kunne ikke lese Power BI-dataene i {self.mappe}: {exc}") from exc
        uten, rader = self.con.execute(
            "SELECT count(*) FILTER (Enhet_Navn IS NULL OR art IS NULL OR KOSTRA_Funksjon_Navn IS NULL), count(*) FROM f"
        ).fetchone()
        kopiert = self.con.execute("SELECT count(*) FROM r_fakta").fetchone()[0]
        if uten or rader != kopiert:
            raise DataFeil(f"{uten} faktarader mangler dimensjon, og {rader} av {kopiert} rader ble koblet")
        self.aar, self.siste_maaned = self.con.execute("SELECT year(max(lukket)), month(max(lukket)) FROM f").fetchone()

    def _sporr(self, sql: str, params: list) -> list[tuple]:
        # Egen peker per kall: FastAPI kjører endepunktene i flere tråder.
        with self.con.cursor() as cursor:
            return cursor.execute(sql, params).fetchall()

    def enheter(self) -> list[dict]:
        return [{"kode": k, "navn": n, "type": t} for k, n, t in
                self._sporr("SELECT DISTINCT Ansvar, Enhet_Navn, Enhet_Type FROM f ORDER BY 1", [])]

    def lonnskontoer(self) -> set[str]:
        """Konti for lønn og sosiale utgifter, slik kontoplanen grupperer dem."""
        return {k for k, in self._sporr("SELECT DISTINCT Konto FROM f WHERE kategori = 'Lønn og sosiale utgifter'", [])}

    def kontroller_valg(self, enhet: str | None, maaned: int | None) -> int:
        maaned = maaned or self.siste_maaned
        if not 1 <= maaned <= self.siste_maaned:
            raise ValueError(f"Måned må være mellom 1 og {self.siste_maaned}")
        if enhet and enhet not in {e["kode"] for e in self.enheter()}:
            raise ValueError(f"Ukjent enhet: {enhet}")
        return maaned

    def _sum(self, dimensjon: str, enhet: str | None, maaned: int) -> list[dict]:
        kode, navn = DIMENSJONER[dimensjon]
        rader = self._sporr(
            f"SELECT {kode}, {navn}, sum(regnskap), sum(budsjett), sum(arsbudsjett) FROM f "
            "WHERE maaned = ? AND (?::VARCHAR IS NULL OR Ansvar = ?) GROUP BY 1, 2", [maaned, enhet, enhet])
        linjer = [{"kode": r[0], "navn": r[1], **_linje(r[2], r[3], r[4], maaned)} for r in rader]
        return sorted(linjer, key=lambda x: -x["avvik"])

    def rapport(self, enhet: str | None = None, maaned: int | None = None) -> dict:
        maaned = self.kontroller_valg(enhet, maaned)
        per_maaned = dict((m, (r, b)) for m, r, b in self._sporr(
            "SELECT maaned, sum(regnskap), sum(budsjett) FROM f WHERE ?::VARCHAR IS NULL OR Ansvar = ? GROUP BY 1",
            [enhet, enhet]))
        per = {d: self._sum(d, enhet, maaned) for d in DIMENSJONER}
        total = _linje(sum(x["regnskap"] for x in per["enhet"]), sum(x["budsjett"] for x in per["enhet"]),
                       sum(x["arsbudsjett"] for x in per["enhet"]), maaned)
        snitt = total["regnskap"] / maaned
        serie = [{"maaned": m, "budsjett": round(b, 2), "regnskap": round(r, 2) if m <= maaned else None,
                  "prognose": round(snitt * m, 2) if m >= maaned else None}
                 for m, (r, b) in sorted(per_maaned.items())]
        maanedstall = [per_maaned[m][0] - (per_maaned[m - 1][0] if m > 1 else 0) for m in range(1, maaned + 1)]
        normale = [v for m, v in enumerate(maanedstall, 1) if m not in FERIEMAANEDER]
        normal = total["regnskap"] + sum(normale) / len(normale) * (12 - maaned)
        metoder = [
            {"navn": "Resten av året på budsjett", "arsavvik": total["avvik"]},
            {"navn": "Lineær framskriving", "arsavvik": total["arsavvik"]},
            {"navn": "Normalmåneder uten juni og juli", "arsavvik": round(normal - total["arsbudsjett"], 2)},
        ]
        return {"aar": self.aar, "maaned": maaned, "enhet": enhet, "total": total, "serie": serie, "metoder": metoder,
                **{f"per_{d}": v for d, v in per.items()}}

    def maanedslinjer(self, enhet: str | None = None) -> list[tuple]:
        """Budsjett og regnskap for hver måned alene, per kontostreng. Regnskap er None etter siste avsluttede måned."""
        return self._sporr("""
            WITH streng AS (
                SELECT Ansvar, Enhet_Navn, Funksjon, KOSTRA_Funksjon_Navn, Konto, Kontonavn, maaned,
                       sum(budsjett) AS budsjett, sum(regnskap) AS regnskap
                FROM f WHERE ?::VARCHAR IS NULL OR Ansvar = ? GROUP BY ALL
            )
            SELECT * EXCLUDE (budsjett, regnskap), round(budsjett - lag(budsjett, 1, 0) OVER w, 2),
                   CASE WHEN maaned <= ? THEN round(regnskap - lag(regnskap, 1, 0) OVER w, 2) END
            FROM streng WINDOW w AS (PARTITION BY Ansvar, Funksjon, Konto ORDER BY maaned)
            ORDER BY Ansvar, Funksjon, Konto, maaned""", [enhet, enhet, self.siste_maaned])

    def kontogrupper(self) -> dict[str, str]:
        """Hovedkategori per konto, som i Power BI."""
        return dict(self._sporr("SELECT DISTINCT Konto, coalesce(kategori, 'Uten kontogruppe') FROM f", []))

    def grunnlag(self, enhet: str | None = None, maaned: int | None = None) -> list[dict]:
        """Forventet merforbruk og påvirkbart grunnlag per måned for hver enhet."""
        maaned = self.kontroller_valg(enhet, maaned)
        g = load_tiltak()["grupper"]
        rader = self._sporr("""
            SELECT Ansvar, Enhet_Navn, Enhet_Type, sum(regnskap) / $m * 12 - sum(arsbudsjett), sum(arsbudsjett),
                   coalesce(sum(regnskap) FILTER (list_contains($variabel, art)), 0) / $m,
                   coalesce(sum(regnskap) FILTER (kategori = 'Kjøp av varer og tjenester'
                                                  AND NOT list_contains($unntatt, art)), 0) / $m,
                   coalesce(sum(regnskap) FILTER (list_contains($fast, art)), 0) / $m,
                   coalesce(bool_or(Funksjon = '201'), FALSE), coalesce(bool_or(Funksjon = '202'), FALSE)
            FROM f WHERE maaned = $m AND ($enhet::VARCHAR IS NULL OR Ansvar = $enhet)
            GROUP BY 1, 2, 3 ORDER BY 1""",
            {"m": maaned, "enhet": enhet, "variabel": g["variabel_lonn"], "unntatt": g["innkjop_unntatt"],
             "fast": g["fastlonn"]})
        return [{"kode": r[0], "navn": r[1], "type": r[2], "arsavvik": r[3], "arsbudsjett": r[4],
                 "behov": max(0.0, r[3]), "ledig": max(0.0, -r[3]),
                 "base": {"variabel_lonn": r[5], "innkjop": r[6], "vakanse": r[7], "bemanningsplan": r[7]},
                 "barnehage": r[8], "skole": r[9]} for r in rader]
