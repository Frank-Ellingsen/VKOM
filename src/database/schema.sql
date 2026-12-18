-- Beløp: positiv = kostnad, negativ = inntekt.
-- Ingen REFERENCES: ukjente koder rapporteres samlet av quality.py.

CREATE TABLE IF NOT EXISTS DimKonto (
    konto_id VARCHAR PRIMARY KEY,
    kontonavn VARCHAR NOT NULL,
    kontoklasse INTEGER NOT NULL,           -- 0=Investering, 1=Drift, 2=Balanse (kommunekassen)
    kostra_art VARCHAR,                     -- 3 siffer, NULL for balansekonti
    art_gruppe VARCHAR NOT NULL,
    is_kostra_valid BOOLEAN DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS DimAnsvar (
    ansvar_id VARCHAR PRIMARY KEY,
    ansvarnavn VARCHAR NOT NULL,
    sektor VARCHAR NOT NULL,
    ledernavn VARCHAR                       -- personopplysning: lastes ikke
);

CREATE TABLE IF NOT EXISTS DimFunksjon (
    funksjon_id VARCHAR PRIMARY KEY,
    funksjonsnavn VARCHAR NOT NULL,
    tjenesteomraade VARCHAR NOT NULL,
    selvkost_relevant BOOLEAN DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS DimProsjekt (
    prosjekt_id VARCHAR PRIMARY KEY,
    prosjektnavn VARCHAR NOT NULL,
    prosjektleder VARCHAR                   -- personopplysning: lastes ikke
);

CREATE TABLE IF NOT EXISTS DimAktivitet (
    aktivitet_id VARCHAR PRIMARY KEY,
    aktivitetsnavn VARCHAR NOT NULL
);

-- Nøyaktig én versjon per år skal ha er_gjeldende = TRUE (kontrolleres av quality.py).
CREATE TABLE IF NOT EXISTS DimBudsjettversjon (
    aaret INTEGER NOT NULL,
    budsjett_versjon VARCHAR NOT NULL,
    er_gjeldende BOOLEAN NOT NULL,
    PRIMARY KEY (aaret, budsjett_versjon)
);

CREATE TABLE IF NOT EXISTS DimDato (
    dato_key INTEGER PRIMARY KEY,           -- YYYYMMDD
    dato DATE NOT NULL,
    aaret INTEGER NOT NULL,
    maaned INTEGER NOT NULL,
    maaned_navn VARCHAR NOT NULL,
    kvartal INTEGER NOT NULL,
    tertial INTEGER NOT NULL
);

INSERT INTO DimDato
SELECT
    CAST(strftime(d, '%Y%m%d') AS INTEGER),
    CAST(d AS DATE),
    year(d),
    month(d),
    (['Januar', 'Februar', 'Mars', 'April', 'Mai', 'Juni', 'Juli',
      'August', 'September', 'Oktober', 'November', 'Desember'])[month(d)],
    quarter(d),
    (month(d) - 1) // 4 + 1
FROM generate_series(TIMESTAMP '2020-01-01', TIMESTAMP '2035-12-31', INTERVAL 1 DAY) AS g(d)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS FactERPRegnskap (
    bilag_id VARCHAR NOT NULL,
    bilag_linje INTEGER NOT NULL,
    bokfoert_dato DATE NOT NULL,
    periode INTEGER NOT NULL CHECK (periode % 100 BETWEEN 1 AND 12),  -- YYYYMM, styrer måned i rapportene
    konto_id VARCHAR NOT NULL,
    ansvar_id VARCHAR,
    funksjon_id VARCHAR,
    prosjekt_id VARCHAR,
    aktivitet_id VARCHAR,
    beloep DECIMAL(18, 2) NOT NULL,
    mva_kode VARCHAR,
    beskrivelse VARCHAR,                    -- fritekst, kan inneholde persondata: ikke bruk i visninger
    PRIMARY KEY (bilag_id, bilag_linje)
);

CREATE TABLE IF NOT EXISTS FactFramsiktBudsjett (
    budsjett_id VARCHAR PRIMARY KEY,
    aaret INTEGER NOT NULL,
    maaned INTEGER NOT NULL CHECK (maaned BETWEEN 1 AND 12),
    budsjett_versjon VARCHAR NOT NULL,
    konto_id VARCHAR NOT NULL,
    ansvar_id VARCHAR,
    funksjon_id VARCHAR,
    prosjekt_id VARCHAR,
    aktivitet_id VARCHAR,
    beloep_budsjett DECIMAL(18, 2) NOT NULL,
    beloep_prognose DECIMAL(18, 2)          -- NULL = ingen prognose (ikke det samme som 0)
);

CREATE TABLE IF NOT EXISTS FactVismaGAT (
    gat_record_id VARCHAR PRIMARY KEY,
    aaret INTEGER NOT NULL,
    maaned INTEGER NOT NULL CHECK (maaned BETWEEN 1 AND 12),
    ansvar_id VARCHAR NOT NULL,
    arbeidede_timer DECIMAL(10, 2) NOT NULL,
    overtid_timer DECIMAL(10, 2) NOT NULL,
    sykefravaer_prosent DECIMAL(5, 2) NOT NULL,
    vikarkostnad_beregnet DECIMAL(18, 2) NOT NULL
);

-- Stillinger fra lønnssystemet, én rad per stilling og budsjettår. Persondata:
-- bare lokal behandling, aldri i tekstindeks eller til eksterne API-er.
-- lonnsprosent er andel av full lønn etter f.eks. 11 % trekk (SFS 2201 pkt. 3.5),
-- og kan være lavere enn tilsettingsprosent.
CREATE TABLE IF NOT EXISTS LonnStilling (
    stilling_id VARCHAR NOT NULL,
    aaret INTEGER NOT NULL,
    ansvar_id VARCHAR NOT NULL,
    funksjon_id VARCHAR NOT NULL,
    stillingskode VARCHAR,
    tilsettingsprosent DECIMAL(5, 2) NOT NULL,
    lonnsprosent DECIMAL(5, 2) NOT NULL,
    aarslonn DECIMAL(18, 2) NOT NULL,       -- 100 % stilling per 1.1., før årets oppgjør
    opprykk_dato DATE,
    opprykk_aarslonn DECIMAL(18, 2),        -- ny årslønn i 100 % stilling fra opprykket
    pensjonsordning VARCHAR NOT NULL,       -- KLP eller SPK
    fra_dato DATE NOT NULL,
    til_dato DATE,
    er_vakant BOOLEAN NOT NULL,
    PRIMARY KEY (aaret, stilling_id)
);

-- Satser og kontering per budsjettår.
CREATE TABLE IF NOT EXISTS LonnParameter (
    aaret INTEGER PRIMARY KEY,
    lonnsvekst_prosent DECIMAL(5, 2) NOT NULL,
    lonnsvekst_fra_maaned INTEGER NOT NULL CHECK (lonnsvekst_fra_maaned BETWEEN 1 AND 12),
    feriepenger_prosent DECIMAL(5, 2) NOT NULL,
    aga_prosent DECIMAL(5, 2) NOT NULL,
    pensjon_klp_prosent DECIMAL(5, 2) NOT NULL,
    pensjon_spk_prosent DECIMAL(5, 2) NOT NULL,
    konto_lonn VARCHAR NOT NULL,
    konto_pensjon VARCHAR NOT NULL,
    konto_aga VARCHAR NOT NULL
);

-- Én rad per fil og omfang (periode, eller år|versjon for budsjett).
CREATE SEQUENCE IF NOT EXISTS etl_logg_seq;
CREATE TABLE IF NOT EXISTS etl_logg (
    logg_id BIGINT PRIMARY KEY DEFAULT nextval('etl_logg_seq'),
    lastet_tid TIMESTAMP NOT NULL DEFAULT current_timestamp,
    tabell VARCHAR NOT NULL,
    omfang VARCHAR NOT NULL,
    filnavn VARCHAR NOT NULL,
    sha256 VARCHAR NOT NULL,
    antall_rader BIGINT NOT NULL,
    sum_beloep DECIMAL(18, 2)
);
