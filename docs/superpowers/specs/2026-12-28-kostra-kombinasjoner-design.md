# KOSTRA: kontroll av kombinasjoner

**Hvorfor:** `quality.py` sjekker art og funksjon hver for seg mot kontoklassen. Feil som bare vises i kombinasjonen,
for eksempel rammetilskudd (art 800) på en tjenestefunksjon, slipper gjennom til SSB avviser filen.

**Kilder:** Veileder til kontoplanen i KOSTRA for 2026, pkt. 10.2.3 (hjemmel), og SSBs
[kostra-kontrollprogram](https://github.com/statisticsnorway/kostra-kontrollprogram) (MIT) for hvordan reglene brukes.
Reglene er skrevet på nytt i Python. Ingen kode er kopiert.

**Med:** kontroll 035, 060, 065, 070, 075, 080 og 081 (kombinasjoner), 140 (overføring drift til investering),
160 og 165 (avskrivninger på feil funksjon) og 170 og 175 (funksjon 290 skal gå i null).

**Ikke med:** 095 og 110 (drift og investering i balanse), 130 og 135 (skatt og rammetilskudd skal finnes) og
balansekontrollene. De krever hele kommuneregnskapet, og demodataene dekker bare fem ansvar.

**Vurderte løsninger**
- Regler som data i `config/kostra_mapping.json`, valgt. Samme mønster som i dag, med punkt og side til veilederen.
- Kjøre SSBs program som ekstern jobb. Krever Java og filuttrekk i fastposisjonsformat. Passer først når ekte filer skal sendes.
- Regler skrevet direkte i Python. Vanskeligere å kontrollere mot veilederen og å oppdatere hvert år.

**Valg**
- Bare kombinasjoner med beløp ulik null per år regnes som funn, som hos SSB. En reversert feilføring gir ikke utslag.
- Regnskap og hver budsjettversjon vurderes hver for seg.
- Avvik i summer på inntil 30 000 kr godtas, som hos SSB.
- Veilederen nevner art 450 og 810 på funksjon 850. SSBs program godtar også 850, og det gjør vi også.
