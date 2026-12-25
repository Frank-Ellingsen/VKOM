"""Norsk tallformat og faste funn i klartekst. Felles for appen og den delbare rapporten. Ingen språkmodell."""

import re

from src.okonomi.arsak import feriemaaneder_med

MND = ["", "jan", "feb", "mar", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "des"]
MAANED = ["", "januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober",
          "november", "desember"]
RAG = {"rod": (":material/error:", "Over toleransen"), "gul": (":material/warning:", "Merforbruk innenfor toleransen"),
       "gronn": (":material/check_circle:", "På eller under budsjett")}
NBSP = "\u00a0"


def tall(v: float, fortegn: bool = False, desimaler: int = 0) -> str:
    s = f"{abs(v):,.{desimaler}f}".replace(",", NBSP).replace(".", ",")
    null = not s.strip("0," + NBSP)
    return ("" if null else "−" if v < 0 else "+" if fortegn else "") + s


def kr(v: float | None, fortegn: bool = False) -> str:
    return "Ikke tallfestet" if v is None else f"{tall(v, fortegn)}{NBSP}kr"


def prosent(v: float | None, fortegn: bool = False) -> str:
    return "–" if v is None else f"{tall(v * 100, fortegn, 1)}{NBSP}%"


def etikett(e: dict) -> str:
    return f"{e['kode']} - {e['navn']}"


def ren(tekst: str) -> str:
    """Tekst fra modellen eller kildene vises ordrett, aldri tolket som Markdown, lenker eller HTML."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~$:&])", r"\\\1", " ".join(str(tekst).split()))


def funn(a: dict, p: dict) -> list[tuple[str, str]]:
    """Årsakskjeden i fem steg: hva, når, hvor, felles eller eget, og hva som skjer videre."""
    total, konto, funk = a["total"], a["per_konto"][0], a["per_funksjon"][0]
    if total["avvik"] <= 0:
        return [("Hva", f"Regnskapet ligger {kr(abs(total['avvik']))} under budsjettet. Det er ikke noe samlet "
                        "merforbruk å forklare.")]
    ut = [("Hva", f"{konto['navn']} har {kr(konto['avvik'])} i merforbruk. Samlet merforbruk er {kr(total['avvik'])} "
                  "når mindreforbruk på andre kontoer er trukket fra.")]

    if konto["monster"] == "varig":
        nar = (f"Kontoen har merforbruk i {konto['treff']} av {konto['normale']} normale måneder, i snitt "
               f"{kr(konto['niva'] / a['maaned'])} per måned. Dette er et varig nivå, ikke en enkelthendelse.")
    else:
        nar = (f"Kontoen har merforbruk i {konto['treff']} av {konto['normale']} normale måneder. "
               f"Mønster: {konto['monster'].lower()}.")
    if feriemaaneder_med(a["maaned"]) and {6, 7} & set(p["kontroll"]["signaler"]):
        juni, juli = (total["per_maaned"][m] for m in (6, 7))
        nar += (f" Juni ({kr(juni, True)}) og juli ({kr(juli, True)}) skiller seg ut. Målt mot nivået i de andre "
                f"månedene utgjør de til sammen {kr(total['periodisering'], True)}.")
        if a["flatt_budsjett"]:
            nar += (" Budsjettet er likt i alle måneder, så utslagene ser ut til å komme av periodiseringen av "
                    "feriepenger og ferietrekk.")
    ut.append(("Når", nar))
    ut.append(("Hvor", f"{funk['navn']} har det største avviket blant tjenestene, {kr(funk['avvik'], True)}."))

    felles = (f"{konto['enheter_over']} av {a['antall_enheter']} enheter har merforbruk på kontoen. Kommunen samlet "
              f"ligger {prosent(konto['kommunen_andel'], True)} fra budsjettet.")
    if a["enhet"]:
        f = a["felles_eget"][0]
        felles += (f" Med samme avviksprosent som kommunen på hver konto ville enheten hatt {kr(f['felles'], True)}. "
                   f"Enhetens eget avvik fra dette nivået er {kr(f['eget'], True)}.")
    if konto["enheter_over"] == a["antall_enheter"]:
        felles += " Når alle enheter har merforbruk på samme konto, bør budsjettnivået kontrolleres før enkelttiltak settes inn."
    ut.append(("Felles eller eget", felles))

    slutt = p["kurve"][-1]
    if slutt["nedre"] is not None and slutt["maaned"] > p["maaned"]:
        ut.append(("Videre", f"Fortsetter nivået fra de normale månedene, blir årsavviket mellom "
                             f"{kr(slutt['nedre'], True)} og {kr(slutt['ovre'], True)} (80 % intervall)."))
    return ut
