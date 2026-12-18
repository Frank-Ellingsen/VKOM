-- Lønnsbudsjett: stillingsbasert beregning (metode A), avvik og prognose.
-- LonnStilling er persondata. Bare v_lonnsbudsjett_maaned og makroene under er
-- aggregert; bare lonnsbudsjett_delbar er laget for deling (f.eks. til en LLM).

-- Én rad per stilling og måned stillingen er aktiv. Dagandel gir delvise måneder.
-- Antakelser: opprykk gjelder fra og med måneden opprykk_dato ligger i; lønnsveksten
-- legges på både årslønn og opprykk; feriepenger avsettes månedlig.
CREATE OR REPLACE VIEW v_lonn_stilling_maaned AS
WITH grunnlag AS (
    SELECT
        s.*, p.* EXCLUDE (aaret),
        m.range AS maaned,
        make_date(s.aaret, CAST(m.range AS INTEGER), 1) AS mnd_start,
        last_day(make_date(s.aaret, CAST(m.range AS INTEGER), 1)) AS mnd_slutt
    FROM LonnStilling AS s
    JOIN LonnParameter AS p USING (aaret)
    CROSS JOIN range(1, 13) AS m
),
aktiv AS (
    SELECT
        *,
        (date_diff('day', greatest(fra_dato, mnd_start), least(COALESCE(til_dato, mnd_slutt), mnd_slutt)) + 1)
            / day(mnd_slutt) AS dagandel
    FROM grunnlag
    WHERE fra_dato <= mnd_slutt AND COALESCE(til_dato, mnd_slutt) >= mnd_start
),
beregnet AS (
    SELECT
        *,
        CASE WHEN opprykk_dato IS NOT NULL AND date_trunc('month', opprykk_dato) <= mnd_start
             THEN opprykk_aarslonn ELSE aarslonn END
            / 12 * lonnsprosent / 100 * dagandel
            * CASE WHEN maaned >= lonnsvekst_fra_maaned THEN 1 + lonnsvekst_prosent / 100 ELSE 1 END
            AS grunn,
        CASE pensjonsordning WHEN 'KLP' THEN pensjon_klp_prosent
                             WHEN 'SPK' THEN pensjon_spk_prosent END AS pensjon_prosent
    FROM aktiv
)
SELECT
    aaret, CAST(maaned AS INTEGER) AS maaned, stilling_id, ansvar_id, funksjon_id, er_vakant,
    tilsettingsprosent / 100 * dagandel AS aarsverk,
    konto_lonn, konto_pensjon, konto_aga,
    CAST(ROUND(grunn * (1 + feriepenger_prosent / 100), 2) AS DECIMAL(18, 2)) AS lonn,
    CAST(ROUND(grunn * pensjon_prosent / 100, 2) AS DECIMAL(18, 2)) AS pensjon,
    -- Arbeidsgiveravgift beregnes også av feriepenger og pensjonspremie.
    CAST(ROUND(grunn * (1 + feriepenger_prosent / 100 + pensjon_prosent / 100) * aga_prosent / 100, 2)
         AS DECIMAL(18, 2)) AS aga
FROM beregnet;

-- Beregnet lønnsbudsjett per kontostreng og måned.
CREATE OR REPLACE VIEW v_lonnsbudsjett_maaned AS
WITH poster AS (
    SELECT aaret, maaned, ansvar_id, funksjon_id, stilling_id, konto_lonn AS konto_id, lonn AS beloep
    FROM v_lonn_stilling_maaned
    UNION ALL
    SELECT aaret, maaned, ansvar_id, funksjon_id, stilling_id, konto_pensjon, pensjon
    FROM v_lonn_stilling_maaned
    UNION ALL
    SELECT aaret, maaned, ansvar_id, funksjon_id, stilling_id, konto_aga, aga
    FROM v_lonn_stilling_maaned
)
SELECT
    aaret, maaned, ansvar_id, funksjon_id, konto_id,
    SUM(beloep) AS beregnet,
    COUNT(DISTINCT stilling_id) AS antall_stillinger
FROM poster
GROUP BY ALL;

-- Beregnet, gjeldende budsjett og regnskap på lønnskonti (art 010-099 og 710),
-- for ansvar som har stillinger det året. UNION ALL + GROUP BY, som v_drift_maaned.
CREATE OR REPLACE VIEW v_lonn_avvik_maaned AS
WITH omfang AS (
    SELECT DISTINCT aaret, ansvar_id FROM LonnStilling
),
lonnskonto AS (
    SELECT konto_id FROM DimKonto
    WHERE kontoklasse = 1 AND (kostra_art BETWEEN '010' AND '099' OR kostra_art = '710')
),
bevegelser AS (
    SELECT aaret, maaned, ansvar_id, funksjon_id, konto_id,
           beregnet, CAST(0 AS DECIMAL(18, 2)) AS budsjett, CAST(0 AS DECIMAL(18, 2)) AS regnskap
    FROM v_lonnsbudsjett_maaned
    UNION ALL
    SELECT b.aaret, b.maaned, b.ansvar_id, b.funksjon_id, b.konto_id, 0, b.beloep_budsjett, 0
    FROM FactFramsiktBudsjett AS b
    JOIN DimBudsjettversjon AS v
      ON v.aaret = b.aaret AND v.budsjett_versjon = b.budsjett_versjon
    WHERE v.er_gjeldende AND b.konto_id IN (SELECT konto_id FROM lonnskonto)
    UNION ALL
    SELECT periode // 100, periode % 100, ansvar_id, funksjon_id, konto_id, 0, 0, beloep
    FROM FactERPRegnskap
    WHERE konto_id IN (SELECT konto_id FROM lonnskonto)
)
SELECT
    aaret, maaned, ansvar_id, funksjon_id, konto_id,
    SUM(beregnet) AS beregnet,
    SUM(budsjett) AS budsjett,
    SUM(regnskap) AS regnskap
FROM bevegelser
SEMI JOIN omfang USING (aaret, ansvar_id)
GROUP BY ALL;

-- Årsprognose etter valgt måned: FROM lonnsprognose(2026, 8)
-- Konti som beregnes fra stillinger: regnskap hittil + beregnet for resten av året.
-- Øvrige lønnskonti (vikar, overtid, sykelønnsrefusjon): lineær framskriving av hittil i år.
CREATE OR REPLACE MACRO lonnsprognose(p_aar, p_maaned) AS TABLE
WITH beregnede AS (
    SELECT konto_lonn AS konto_id FROM LonnParameter WHERE aaret = p_aar
    UNION SELECT konto_pensjon FROM LonnParameter WHERE aaret = p_aar
    UNION SELECT konto_aga FROM LonnParameter WHERE aaret = p_aar
),
summer AS (
    SELECT
        ansvar_id, funksjon_id, konto_id,
        konto_id IN (SELECT konto_id FROM beregnede) AS fra_stillinger,
        SUM(beregnet) AS beregnet_aar,
        SUM(budsjett) AS budsjett_aar,
        COALESCE(SUM(regnskap) FILTER (maaned <= p_maaned), 0) AS regnskap_hia,
        COALESCE(SUM(beregnet) FILTER (maaned <= p_maaned), 0) AS beregnet_hia,
        COALESCE(SUM(beregnet) FILTER (maaned > p_maaned), 0) AS beregnet_rest
    FROM v_lonn_avvik_maaned
    WHERE aaret = p_aar
    GROUP BY ALL
)
SELECT
    *,
    CASE WHEN fra_stillinger THEN 'stilling' ELSE 'lineær' END AS metode,
    CAST(ROUND(CASE WHEN fra_stillinger THEN regnskap_hia + beregnet_rest
                    ELSE regnskap_hia * 12 / p_maaned END, 2) AS DECIMAL(18, 2)) AS prognose
FROM summer;

-- Årssummer som kan deles. Grupper (ansvar, funksjon) med færre enn p_min stillinger
-- slås sammen per ansvar (funksjon_id = NULL). Har den sammenslåtte gruppen også færre
-- enn p_min, tas den ut. Den legges ikke til en stor gruppe, for da kan den regnes ut
-- som differanse. Ingen stilling-ID i resultatet: FROM lonnsbudsjett_delbar(2026, 5)
CREATE OR REPLACE MACRO lonnsbudsjett_delbar(p_aar, p_min) AS TABLE
WITH stilling AS (
    SELECT
        ansvar_id, funksjon_id, stilling_id,
        SUM(lonn) AS lonn, SUM(pensjon) AS pensjon, SUM(aga) AS aga
    FROM v_lonn_stilling_maaned
    WHERE aaret = p_aar
    GROUP BY ALL
),
gruppert AS (
    SELECT
        *,
        CASE WHEN COUNT(*) OVER (PARTITION BY ansvar_id, funksjon_id) >= p_min
             THEN funksjon_id END AS gruppe_funksjon
    FROM stilling
),
summert AS (
    SELECT
        ansvar_id,
        gruppe_funksjon AS funksjon_id,
        COUNT(*) AS antall_stillinger,
        SUM(lonn) AS lonn,
        SUM(pensjon) AS pensjon,
        SUM(aga) AS aga
    FROM gruppert
    GROUP BY ansvar_id, gruppe_funksjon
)
-- WHERE i stedet for HAVING: makroparametre kan ikke brukes i HAVING.
SELECT * FROM summert WHERE antall_stillinger >= p_min;
