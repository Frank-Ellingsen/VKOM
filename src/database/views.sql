-- Felles grunnlag: driftsregnskap og gjeldende budsjett per måned og kontostreng.
-- UNION ALL + GROUP BY, ikke JOIN: en JOIN teller budsjettet én gang per bilagslinje
-- og mister kostnader uten budsjett. LEFT JOIN mot dimensjonene, så ukjente koder
-- ikke forsvinner fra summene.
CREATE OR REPLACE VIEW v_drift_maaned AS
WITH bevegelser AS (
    SELECT
        periode // 100 AS aaret,
        periode % 100 AS maaned,
        konto_id, ansvar_id, funksjon_id, prosjekt_id, aktivitet_id,
        beloep AS regnskap,
        CAST(0 AS DECIMAL(18, 2)) AS budsjett
    FROM FactERPRegnskap
    UNION ALL
    SELECT
        b.aaret, b.maaned,
        b.konto_id, b.ansvar_id, b.funksjon_id, b.prosjekt_id, b.aktivitet_id,
        CAST(0 AS DECIMAL(18, 2)) AS regnskap,
        b.beloep_budsjett AS budsjett
    FROM FactFramsiktBudsjett AS b
    JOIN DimBudsjettversjon AS v
      ON v.aaret = b.aaret AND v.budsjett_versjon = b.budsjett_versjon
    WHERE v.er_gjeldende
)
SELECT
    m.aaret,
    m.maaned,
    COALESCE(a.sektor, 'Ukjent') AS sektor,
    m.ansvar_id,
    COALESCE(a.ansvarnavn, 'Ukjent') AS ansvarnavn,
    m.funksjon_id,
    m.konto_id,
    COALESCE(k.art_gruppe, 'Ukjent') AS art_gruppe,
    m.prosjekt_id,
    m.aktivitet_id,
    SUM(m.regnskap) AS regnskap,
    SUM(m.budsjett) AS budsjett
FROM bevegelser AS m
LEFT JOIN DimAnsvar AS a ON a.ansvar_id = m.ansvar_id
LEFT JOIN DimKonto AS k ON k.konto_id = m.konto_id
WHERE COALESCE(k.kontoklasse, TRY_CAST(left(m.konto_id, 1) AS INTEGER)) = 1
GROUP BY ALL;

-- Avvik per måned. Positivt avvik = merforbruk eller mindreinntekt.
CREATE OR REPLACE VIEW v_avvik_hovedoversikt AS
SELECT
    aaret, maaned, sektor, ansvar_id, ansvarnavn, art_gruppe,
    SUM(regnskap) AS faktisk_bokfoert,
    SUM(budsjett) AS periodisert_budsjett,
    SUM(regnskap) - SUM(budsjett) AS avvik_kr,
    ROUND(100 * (SUM(regnskap) - SUM(budsjett)) / NULLIF(ABS(SUM(budsjett)), 0), 2) AS avvik_prosent
FROM v_drift_maaned
GROUP BY aaret, maaned, sektor, ansvar_id, ansvarnavn, art_gruppe;

-- Avvik hittil i år til og med valgt måned: FROM avvik_hia(2026, 8)
CREATE OR REPLACE MACRO avvik_hia(p_aar, p_maaned) AS TABLE
SELECT
    sektor, ansvar_id, ansvarnavn, art_gruppe,
    SUM(regnskap) AS faktisk_bokfoert,
    SUM(budsjett) AS periodisert_budsjett,
    SUM(regnskap) - SUM(budsjett) AS avvik_kr,
    ROUND(100 * (SUM(regnskap) - SUM(budsjett)) / NULLIF(ABS(SUM(budsjett)), 0), 2) AS avvik_prosent
FROM v_drift_maaned
WHERE aaret = p_aar AND maaned <= p_maaned
GROUP BY sektor, ansvar_id, ansvarnavn, art_gruppe;
