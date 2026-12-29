# Lærernorm som kontroll av tiltak

**Hvorfor:** Kutt i faste stillinger på en skole kan se bra ut i kroner og samtidig bryte lærernormen. I dag sier
lovlighetskontrollen bare at gruppestørrelsen må være forsvarlig.

**Regel:** Opplæringsforskrifta [§ 12-19](https://lovdata.no/dokument/SF/forskrift/2024-06-03-900/%C2%A712-19): i ordinær
undervisning på en skole maksimalt 15 elever per lærer på 1.-4. trinn, 20 på 5.-7. og 20 på 8.-10., i gjennomsnitt.
Målet er gruppestørrelse 2: (elevtimer - timer til tilrettelagt opplæring - timer til særskilt norsk) / ordinære
lærertimer. Formelen er hentet fra Kunnskapsdepartementets brev til kommunene 29. januar 2018.

**Data:** `skole/laerertimer.csv` i Power BI-mappen, én rad per skole og hovedtrinn, med timer fra GSI. Filen er valgfri.
Mangler den, er kontrollen som før. Demodataene er syntetiske.

**Vurderte løsninger**
- Egen modul og konfigurasjon som `Kontroll` kan bruke, valgt. Gjelder web, Streamlit og AI-forslag samtidig.
- Ny hjemmel i `config/tiltak.yaml`. Forskriften er ikke i regelverksindeksen, så alle skoletiltak ville blitt
  «Må avklares», og alle lagrede AI-utkast ville blitt ugyldige.
- Beregning fra lønnsbudsjettet. Det har fire-sifret ansvar og ingen elevtimer, og kan ikke kobles uten mapping.

**Valg**
- Et kutt regnes om til årsverk med `fastlonn_per_aarsverk` (antakelse) og sammenlignes med handlingsrommet i årsverk.
  Vurderingen er forsiktig: hele kuttet antas å tas fra ordinær undervisning.
- Brudd gir status «Må avklares», aldri «Stanset». En skole kan ha andre stillinger å ta fra, og det vet ikke appen.
- Bare vakanse og bemanningsplan kontrolleres. Vikarkutt endrer ikke planlagte lærertimer.
- Utkast fra AI får nytt fingeravtrykk når lærertimene endres, men bare når filen finnes.
