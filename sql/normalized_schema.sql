-- Normalized administrative hierarchy and population. Idempotent; requires
-- raw_schema.sql. Geometry is EPSG:3035 (ETRS89-LAEA, equal-area).

-- ---------------------------------------------------------------------------
-- Hierarchy
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS normalized.land (
    geography_version text NOT NULL,
    land_key text NOT NULL CHECK (land_key ~ '^[0-9]{2}$'),
    land_name text NOT NULL,
    geometry public.geometry(MultiPolygon, 3035) NOT NULL,
    area_m2 double precision NOT NULL CHECK (area_m2 > 0),
    source_sha256 text NOT NULL,
    PRIMARY KEY (geography_version, land_key)
);

CREATE TABLE IF NOT EXISTS normalized.kreis (
    geography_version text NOT NULL,
    kreis_key text NOT NULL CHECK (kreis_key ~ '^[0-9]{5}$'),
    land_key text NOT NULL,
    kreis_name text NOT NULL,
    kreis_type text NOT NULL,
    nuts text,
    geometry public.geometry(MultiPolygon, 3035) NOT NULL,
    area_m2 double precision NOT NULL CHECK (area_m2 > 0),
    source_sha256 text NOT NULL,
    PRIMARY KEY (geography_version, kreis_key),
    FOREIGN KEY (geography_version, land_key)
        REFERENCES normalized.land (geography_version, land_key),
    CHECK (left(kreis_key, 2) = land_key)
);

CREATE TABLE IF NOT EXISTS normalized.gemeinde (
    geography_version text NOT NULL,
    ars text NOT NULL CHECK (ars ~ '^[0-9]{12}$'),
    ags text NOT NULL CHECK (ags ~ '^[0-9]{8}$'),
    kreis_key text NOT NULL,
    land_key text NOT NULL,
    gemeinde_name text NOT NULL,
    gemeinde_type text NOT NULL,
    is_unincorporated boolean NOT NULL,
    geometry public.geometry(MultiPolygon, 3035) NOT NULL,
    area_m2 double precision NOT NULL CHECK (area_m2 > 0),
    source_sha256 text NOT NULL,
    PRIMARY KEY (geography_version, ars),
    UNIQUE (geography_version, ags),
    FOREIGN KEY (geography_version, kreis_key)
        REFERENCES normalized.kreis (geography_version, kreis_key),
    FOREIGN KEY (geography_version, land_key)
        REFERENCES normalized.land (geography_version, land_key),
    CHECK (left(ars, 5) = kreis_key),
    CHECK (left(ars, 2) = land_key)
);

CREATE INDEX IF NOT EXISTS gemeinde_kreis_idx
    ON normalized.gemeinde (geography_version, kreis_key);
CREATE INDEX IF NOT EXISTS gemeinde_geometry_idx
    ON normalized.gemeinde USING gist (geometry);

-- ---------------------------------------------------------------------------
-- Population per Gemeinde and geography version (ADR 022):
--   vg250-2022-12-31: Zensus 2022 total population (15.05.2022), statuses
--                     census_*; the source of checks 1-3.
--   forecast geography: the Destatis update (Fortschreibung on the basis of
--                     Zensus 2022) from the Gemeinde list of that territory,
--                     statuses destatis_update / no_destatis_record.
-- NULL never means 0: population_status says why a value is missing.
-- 'census_zero_or_set_to_zero' is defensive: no Gemeinde total in the pinned
-- extract is '-' (the Zensus sign for 'exactly zero or set to zero'), but
-- future extracts or tables may contain it. Kept so that such a value is
-- stored as 0 with this flag, not as NULL.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS normalized.gemeinde_population (
    geography_version text NOT NULL,
    ars text NOT NULL,
    population_total integer CHECK (population_total >= 0),
    population_status text NOT NULL CONSTRAINT gemeinde_population_population_status_check CHECK (
        population_status IN (
            'census_value',
            'census_zero_or_set_to_zero',
            'no_census_record_unincorporated',
            'no_census_record',
            'rejected_source_value',
            'destatis_update',
            'no_destatis_record'
        )
    ),
    source_value text,
    reference_date date NOT NULL,
    source_table text NOT NULL,
    source_sha256 text NOT NULL,
    PRIMARY KEY (geography_version, ars),
    FOREIGN KEY (geography_version, ars)
        REFERENCES normalized.gemeinde (geography_version, ars),
    CONSTRAINT gemeinde_population_check CHECK (
        (population_status IN ('census_value', 'census_zero_or_set_to_zero', 'destatis_update'))
        = (population_total IS NOT NULL)
    )
);

-- Installations from before ADR 022 know only the Zensus statuses.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'normalized.gemeinde_population'::regclass
          AND conname = 'gemeinde_population_check'
          AND pg_get_constraintdef(oid) LIKE '%destatis_update%'
    ) THEN
        ALTER TABLE normalized.gemeinde_population
            DROP CONSTRAINT IF EXISTS gemeinde_population_population_status_check,
            DROP CONSTRAINT IF EXISTS gemeinde_population_check;
        ALTER TABLE normalized.gemeinde_population
            ADD CONSTRAINT gemeinde_population_population_status_check CHECK (
                population_status IN (
                    'census_value', 'census_zero_or_set_to_zero',
                    'no_census_record_unincorporated', 'no_census_record',
                    'rejected_source_value', 'destatis_update', 'no_destatis_record'
                )
            ),
            ADD CONSTRAINT gemeinde_population_check CHECK (
                (population_status IN ('census_value', 'census_zero_or_set_to_zero', 'destatis_update'))
                = (population_total IS NOT NULL)
            );
    END IF;
END;
$$;

-- Published totals at every level, kept for the source-total checks.
CREATE TABLE IF NOT EXISTS normalized.zensus_published_population (
    level text NOT NULL CHECK (level IN ('sta', 'lan', 'krs', 'gem')),
    region_key text NOT NULL,
    region_name text NOT NULL,
    population_total bigint CHECK (population_total >= 0),
    source_value text NOT NULL,
    reference_date date NOT NULL,
    source_table text NOT NULL,
    source_sha256 text NOT NULL,
    PRIMARY KEY (source_sha256, level, region_key)
);

-- ---------------------------------------------------------------------------
-- Refresh: hierarchy from VG250 land parts (GF = 4)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION normalized.to_3035_multipolygon(
    p_geometry public.geometry
) RETURNS public.geometry
    LANGUAGE sql IMMUTABLE
    AS $$
    SELECT public.ST_Multi(
        public.ST_CollectionExtract(
            public.ST_MakeValid(public.ST_Transform(p_geometry, 3035)),
            3
        )
    )::public.geometry(MultiPolygon, 3035)
$$;

CREATE OR REPLACE FUNCTION normalized.refresh_hierarchy(
    p_source_sha256 text,
    p_geography_version text
) RETURNS TABLE(
    land_count bigint,
    kreis_count bigint,
    gemeinde_count bigint,
    unincorporated_count bigint
)
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM raw.vg250 WHERE source_sha256 = p_source_sha256
    ) THEN
        RAISE EXCEPTION 'No raw VG250 rows for source_sha256=%', p_source_sha256;
    END IF;

    -- A geography version is built once. Forecasts and the bridge reference its
    -- Gemeinden, so it is never deleted and rebuilt in place: the same VG250 file
    -- gives the same hierarchy (no-op); another file needs a new geography_version.
    IF EXISTS (
        SELECT 1 FROM normalized.gemeinde
        WHERE geography_version = p_geography_version
    ) THEN
        IF EXISTS (
            SELECT 1 FROM normalized.gemeinde
            WHERE geography_version = p_geography_version
              AND source_sha256 <> p_source_sha256
        ) THEN
            RAISE EXCEPTION
                'geography_version % was built from another VG250 file; '
                'load a new VG250 vintage under a new geography_version',
                p_geography_version;
        END IF;
        RAISE NOTICE 'geography_version % already built from this file; unchanged',
            p_geography_version;
        RETURN QUERY
        SELECT
            (SELECT COUNT(*) FROM normalized.land
             WHERE geography_version = p_geography_version),
            (SELECT COUNT(*) FROM normalized.kreis
             WHERE geography_version = p_geography_version),
            (SELECT COUNT(*) FROM normalized.gemeinde
             WHERE geography_version = p_geography_version),
            (SELECT COUNT(*) FROM normalized.gemeinde
             WHERE geography_version = p_geography_version
               AND is_unincorporated);
        RETURN;
    END IF;

    DELETE FROM normalized.gemeinde_population
    WHERE geography_version = p_geography_version;
    DELETE FROM normalized.gemeinde
    WHERE geography_version = p_geography_version;
    DELETE FROM normalized.kreis
    WHERE geography_version = p_geography_version;
    DELETE FROM normalized.land
    WHERE geography_version = p_geography_version;

    INSERT INTO normalized.land
    SELECT
        p_geography_version,
        raw_row.ars,
        raw_row.gen,
        geometry_3035,
        public.ST_Area(geometry_3035),
        p_source_sha256
    FROM raw.vg250 AS raw_row
    CROSS JOIN LATERAL (
        SELECT normalized.to_3035_multipolygon(raw_row.geometry_source)
            AS geometry_3035
    ) AS transformed
    WHERE raw_row.source_sha256 = p_source_sha256
      AND raw_row.level = 'lan'
      AND raw_row.gf = 4;

    INSERT INTO normalized.kreis
    SELECT
        p_geography_version,
        raw_row.ars,
        left(raw_row.ars, 2),
        raw_row.gen,
        raw_row.bez,
        raw_row.nuts,
        geometry_3035,
        public.ST_Area(geometry_3035),
        p_source_sha256
    FROM raw.vg250 AS raw_row
    CROSS JOIN LATERAL (
        SELECT normalized.to_3035_multipolygon(raw_row.geometry_source)
            AS geometry_3035
    ) AS transformed
    WHERE raw_row.source_sha256 = p_source_sha256
      AND raw_row.level = 'krs'
      AND raw_row.gf = 4;

    INSERT INTO normalized.gemeinde
    SELECT
        p_geography_version,
        raw_row.ars,
        raw_row.ags,
        left(raw_row.ars, 5),
        left(raw_row.ars, 2),
        raw_row.gen,
        raw_row.bez,
        raw_row.bez = 'Gemeindefreies Gebiet',
        geometry_3035,
        public.ST_Area(geometry_3035),
        p_source_sha256
    FROM raw.vg250 AS raw_row
    CROSS JOIN LATERAL (
        SELECT normalized.to_3035_multipolygon(raw_row.geometry_source)
            AS geometry_3035
    ) AS transformed
    WHERE raw_row.source_sha256 = p_source_sha256
      AND raw_row.level = 'gem'
      AND raw_row.gf = 4;

    RETURN QUERY
    SELECT
        (SELECT COUNT(*) FROM normalized.land
         WHERE geography_version = p_geography_version),
        (SELECT COUNT(*) FROM normalized.kreis
         WHERE geography_version = p_geography_version),
        (SELECT COUNT(*) FROM normalized.gemeinde
         WHERE geography_version = p_geography_version),
        (SELECT COUNT(*) FROM normalized.gemeinde
         WHERE geography_version = p_geography_version
           AND is_unincorporated);
END;
$$;

-- ---------------------------------------------------------------------------
-- Refresh: population from the Zensus total rows (no age class)
-- '-' means "Genau Null oder auf Null geändert" (see docs/data-sources.md).
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION normalized.zensus_total_rows(
    p_source_sha256s text[]
) RETURNS TABLE(
    level text,
    region_key text,
    region_name text,
    source_value text,
    population_total bigint,
    table_code text,
    source_sha256 text
)
    LANGUAGE sql STABLE
    AS $$
    SELECT DISTINCT ON (1, 2)
        CASE raw_row.variable_1_code
            WHEN 'GEODL1' THEN 'sta'
            WHEN 'GEOBL1' THEN 'lan'
            WHEN 'GEOLK4' THEN 'krs'
            WHEN 'GEOGM4' THEN 'gem'
        END,
        raw_row.variable_1_attribute_code,
        raw_row.variable_1_attribute_label,
        raw_row.value,
        CASE
            WHEN raw_row.value ~ '^[0-9]+$' THEN raw_row.value::bigint
            WHEN raw_row.value = '-' THEN 0
        END,
        raw_row.table_code,
        raw_row.source_sha256
    FROM raw.zensus2022_population AS raw_row
    WHERE raw_row.source_sha256 = ANY(p_source_sha256s)
      AND raw_row.variable_2_attribute_code IS NULL
      AND raw_row.value_unit = 'Anzahl'
      AND raw_row.variable_1_code IN ('GEODL1', 'GEOBL1', 'GEOLK4', 'GEOGM4')
    ORDER BY 1, 2, raw_row.source_sha256
$$;

CREATE OR REPLACE FUNCTION normalized.refresh_population(
    p_geography_version text,
    p_source_sha256s text[],
    p_reference_date date
) RETURNS TABLE(
    gemeinde_count bigint,
    census_value_count bigint,
    zero_count bigint,
    unincorporated_without_record bigint,
    missing_record_count bigint,
    rejected_count bigint,
    published_row_count bigint
)
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM normalized.gemeinde
        WHERE geography_version = p_geography_version
    ) THEN
        RAISE EXCEPTION 'No Gemeinden for geography_version=%', p_geography_version;
    END IF;

    -- Every file repeats the Germany row; all copies must agree.
    IF EXISTS (
        SELECT 1
        FROM raw.zensus2022_population AS raw_row
        WHERE raw_row.source_sha256 = ANY(p_source_sha256s)
          AND raw_row.variable_2_attribute_code IS NULL
          AND raw_row.value_unit = 'Anzahl'
        GROUP BY raw_row.variable_1_code, raw_row.variable_1_attribute_code
        HAVING COUNT(DISTINCT raw_row.value) > 1
    ) THEN
        RAISE EXCEPTION 'Zensus extracts disagree on a published total';
    END IF;

    DELETE FROM normalized.zensus_published_population
    WHERE source_sha256 = ANY(p_source_sha256s);

    INSERT INTO normalized.zensus_published_population
    SELECT level, region_key, region_name, population_total, source_value,
           p_reference_date, table_code, source_sha256
    FROM normalized.zensus_total_rows(p_source_sha256s);

    DELETE FROM normalized.gemeinde_population
    WHERE geography_version = p_geography_version;

    INSERT INTO normalized.gemeinde_population
    SELECT
        gemeinde.geography_version,
        gemeinde.ars,
        census.population_total,
        CASE
            WHEN census.region_key IS NULL AND gemeinde.is_unincorporated
                THEN 'no_census_record_unincorporated'
            WHEN census.region_key IS NULL THEN 'no_census_record'
            WHEN census.source_value = '-' THEN 'census_zero_or_set_to_zero'
            WHEN census.population_total IS NULL THEN 'rejected_source_value'
            ELSE 'census_value'
        END,
        census.source_value,
        p_reference_date,
        COALESCE(census.table_code, '1000A-1003'),
        COALESCE(census.source_sha256, 'none')
    FROM normalized.gemeinde AS gemeinde
    LEFT JOIN normalized.zensus_total_rows(p_source_sha256s) AS census
      ON census.level = 'gem'
     AND census.region_key = gemeinde.ars
    WHERE gemeinde.geography_version = p_geography_version;

    RETURN QUERY
    SELECT
        COUNT(*),
        COUNT(*) FILTER (WHERE population_status = 'census_value'),
        COUNT(*) FILTER (WHERE population_status = 'census_zero_or_set_to_zero'),
        COUNT(*) FILTER (WHERE population_status = 'no_census_record_unincorporated'),
        COUNT(*) FILTER (WHERE population_status = 'no_census_record'),
        COUNT(*) FILTER (WHERE population_status = 'rejected_source_value'),
        (SELECT COUNT(*) FROM normalized.zensus_published_population
         WHERE source_sha256 = ANY(p_source_sha256s))
    FROM normalized.gemeinde_population
    WHERE geography_version = p_geography_version;
END;
$$;

-- ---------------------------------------------------------------------------
-- Refresh: population of a geography version from the Destatis Gemeinde list
-- of p_territorial_date (raw.destatis_gv), column "Bevölkerung auf Grundlage
-- des Zensus 2022" (ADR 022, D1 b). Keys are those of the same territory, so
-- no carrying or sharing is needed; reference_date is the list's population
-- date (31.12. of a year).
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION normalized.refresh_population_update(
    p_geography_version text,
    p_territorial_date date
) RETURNS TABLE(
    gemeinde_count bigint,
    destatis_value_count bigint,
    missing_record_count bigint,
    population_total bigint,
    population_date date
)
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM normalized.gemeinde WHERE geography_version = p_geography_version
    ) THEN
        RAISE EXCEPTION 'No Gemeinden for geography_version=%', p_geography_version;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM raw.destatis_gv
        WHERE territorial_date = p_territorial_date AND level = 'gem'
    ) THEN
        RAISE EXCEPTION 'No Destatis Gemeinde list for %', p_territorial_date;
    END IF;
    IF EXISTS (
        SELECT 1 FROM raw.destatis_gv
        WHERE territorial_date = p_territorial_date AND level = 'gem'
          AND population !~ '^[0-9]+$'
    ) THEN
        RAISE EXCEPTION 'Destatis Gemeinde list %: population other than digits', p_territorial_date;
    END IF;

    DELETE FROM normalized.gemeinde_population
    WHERE geography_version = p_geography_version;

    INSERT INTO normalized.gemeinde_population
    SELECT
        g.geography_version,
        g.ars,
        d.population::integer,
        CASE WHEN d.region_key IS NULL THEN 'no_destatis_record' ELSE 'destatis_update' END,
        d.population,
        COALESCE(d.population_date, p_territorial_date),
        'destatis_gv',
        COALESCE(d.source_sha256, 'none')
    FROM normalized.gemeinde AS g
    LEFT JOIN raw.destatis_gv AS d
      ON d.territorial_date = p_territorial_date
     AND d.level = 'gem'
     AND d.region_key = g.ars
    WHERE g.geography_version = p_geography_version;

    RETURN QUERY
    SELECT COUNT(*),
           COUNT(*) FILTER (WHERE p.population_status = 'destatis_update'),
           COUNT(*) FILTER (WHERE p.population_status = 'no_destatis_record'),
           SUM(p.population_total)::bigint,
           MAX(p.reference_date)
    FROM normalized.gemeinde_population AS p
    WHERE p.geography_version = p_geography_version;
END;
$$;

-- ---------------------------------------------------------------------------
-- Check: per Land, Σ population of the version's Gemeinden equals Σ of every
-- Gemeinde row of the Destatis list (which has no Land totals), so nobody is
-- lost to a key without geometry; plus the Gemeinden without a value.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION normalized.check_population_update(
    p_geography_version text,
    p_territorial_date date
) RETURNS TABLE(
    land_key text,
    gemeinde_sum bigint,
    destatis_sum bigint,
    gemeinden_without_value bigint
)
    LANGUAGE sql STABLE
    AS $$
    WITH ours AS (
        SELECT g.land_key,
               SUM(p.population_total)::bigint AS s,
               COUNT(*) FILTER (WHERE p.population_total IS NULL) AS missing
        FROM normalized.gemeinde AS g
        LEFT JOIN normalized.gemeinde_population AS p
          ON p.geography_version = g.geography_version AND p.ars = g.ars
        WHERE g.geography_version = p_geography_version
        GROUP BY 1
    ),
    theirs AS (
        SELECT left(d.region_key, 2) AS land_key, SUM(d.population::bigint)::bigint AS s
        FROM raw.destatis_gv AS d
        WHERE d.territorial_date = p_territorial_date AND d.level = 'gem'
          AND d.population ~ '^[0-9]+$'
        GROUP BY 1
    )
    SELECT COALESCE(o.land_key, t.land_key), o.s, t.s, COALESCE(o.missing, 0)
    FROM ours AS o FULL JOIN theirs AS t ON t.land_key = o.land_key
    ORDER BY 1
$$;

-- ---------------------------------------------------------------------------
-- Check 1: key coverage. One row per exception; `blocking` decides pass/fail.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION normalized.check_key_coverage(
    p_geography_version text,
    p_source_sha256s text[]
) RETURNS TABLE(
    level text,
    issue text,
    region_key text,
    region_name text,
    blocking boolean
)
    LANGUAGE sql STABLE
    AS $$
    WITH published AS (
        SELECT * FROM normalized.zensus_published_population
        WHERE source_sha256 = ANY(p_source_sha256s)
    ),
    geometry_keys AS (
        SELECT 'lan' AS level, land_key AS region_key, land_name AS region_name,
               false AS is_unincorporated
        FROM normalized.land WHERE geography_version = p_geography_version
        UNION ALL
        SELECT 'krs', kreis_key, kreis_name, false
        FROM normalized.kreis WHERE geography_version = p_geography_version
        UNION ALL
        SELECT 'gem', ars, gemeinde_name, is_unincorporated
        FROM normalized.gemeinde WHERE geography_version = p_geography_version
    )
    SELECT g.level,
           CASE WHEN g.is_unincorporated
                THEN 'unincorporated_area_without_census_record'
                ELSE 'geometry_without_census_record' END,
           g.region_key, g.region_name,
           NOT g.is_unincorporated
    FROM geometry_keys AS g
    LEFT JOIN published AS p
      ON p.level = g.level AND p.region_key = g.region_key
    WHERE p.region_key IS NULL
    UNION ALL
    SELECT p.level, 'census_record_without_geometry', p.region_key,
           p.region_name, true
    FROM published AS p
    LEFT JOIN geometry_keys AS g
      ON g.level = p.level AND g.region_key = p.region_key
    WHERE p.level <> 'sta' AND g.region_key IS NULL
    UNION ALL
    SELECT 'gem', 'rejected_census_value', pop.ars, gem.gemeinde_name, true
    FROM normalized.gemeinde_population AS pop
    JOIN normalized.gemeinde AS gem USING (geography_version, ars)
    WHERE pop.geography_version = p_geography_version
      AND pop.population_status = 'rejected_source_value'
    ORDER BY 5 DESC, 1, 3
$$;

-- ---------------------------------------------------------------------------
-- Check 2: hierarchy integrity beyond what foreign keys guarantee. Foreign
-- keys already reject a Gemeinde or Kreis whose parent does not exist. This
-- check covers what keys cannot express: no empty parents, a Gemeinde's Land
-- equals its Kreis's Land, Gemeinde keys agree with VG250's key parts. One row
-- per violation; empty = pass. Area consistency is checked separately.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION normalized.check_hierarchy(
    p_geography_version text
) RETURNS TABLE(
    issue text,
    region_key text,
    detail text
)
    LANGUAGE sql STABLE
    AS $$
    SELECT 'kreis_without_gemeinde', k.kreis_key, k.kreis_name
    FROM normalized.kreis AS k
    WHERE k.geography_version = p_geography_version
      AND NOT EXISTS (
          SELECT 1 FROM normalized.gemeinde AS g
          WHERE g.geography_version = k.geography_version
            AND g.kreis_key = k.kreis_key
      )
    UNION ALL
    SELECT 'land_without_kreis', l.land_key, l.land_name
    FROM normalized.land AS l
    WHERE l.geography_version = p_geography_version
      AND NOT EXISTS (
          SELECT 1 FROM normalized.kreis AS k
          WHERE k.geography_version = l.geography_version
            AND k.land_key = l.land_key
      )
    UNION ALL
    SELECT 'gemeinde_land_differs_from_kreis_land', g.ars,
           g.land_key || ' vs ' || k.land_key
    FROM normalized.gemeinde AS g
    JOIN normalized.kreis AS k
      USING (geography_version, kreis_key)
    WHERE g.geography_version = p_geography_version
      AND g.land_key <> k.land_key
    UNION ALL
    SELECT 'gemeinde_key_parts_disagree', g.ars,
           concat_ws('|', r.sn_l, r.sn_r, r.sn_k)
    FROM normalized.gemeinde AS g
    JOIN raw.vg250 AS r
      ON r.source_sha256 = g.source_sha256
     AND r.level = 'gem' AND r.gf = 4 AND r.ars = g.ars
    WHERE g.geography_version = p_geography_version
      AND (r.sn_l || r.sn_r || r.sn_k) <> g.kreis_key
    ORDER BY 1, 2
$$;

-- ---------------------------------------------------------------------------
-- Check geography_matches_destatis (ADR 022): a geography version gives the
-- territory of every Destatis quarter loaded inside its verified range.
-- Gemeinde and Kreis keys must be identical (apart from Destatis rows without
-- VG250 geometry); the cadastral area of a Kreis may not change by more than
-- p_max_area_change_km2 between the first loaded quarter in the range and any
-- later one (VG250 areas are generalised and leave out water, so the two
-- sources' areas are not compared with each other). One row per finding.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION normalized.check_geography_destatis(
    p_geography_version text,
    p_verified_from date,
    p_verified_to date,
    p_keys_without_geometry text[],
    p_max_area_change_km2 double precision
) RETURNS TABLE(
    issue text,
    territorial_date date,
    region_key text,
    detail text
)
    LANGUAGE sql STABLE
    AS $$
    WITH quarters AS (
        SELECT DISTINCT d.territorial_date
        FROM raw.destatis_gv AS d
        WHERE d.territorial_date BETWEEN p_verified_from AND p_verified_to
    ),
    destatis_gem AS (
        SELECT d.territorial_date, d.region_key, d.name, d.area_km2::double precision AS area_km2
        FROM raw.destatis_gv AS d JOIN quarters USING (territorial_date)
        WHERE d.level = 'gem' AND NOT d.region_key = ANY(p_keys_without_geometry)
    ),
    destatis_krs AS (
        SELECT d.territorial_date, d.region_key, d.name
        FROM raw.destatis_gv AS d JOIN quarters USING (territorial_date)
        WHERE d.level = 'krs'
    ),
    gem AS (
        SELECT g.ars, g.gemeinde_name FROM normalized.gemeinde AS g
        WHERE g.geography_version = p_geography_version
    ),
    krs AS (
        SELECT k.kreis_key, k.kreis_name FROM normalized.kreis AS k
        WHERE k.geography_version = p_geography_version
    ),
    kreis_area AS (
        SELECT territorial_date, left(region_key, 5) AS kreis_key, SUM(area_km2) AS area_km2
        FROM destatis_gem GROUP BY 1, 2
    ),
    first_quarter AS (SELECT MIN(territorial_date) AS territorial_date FROM quarters)
    SELECT 'gemeinde_only_in_destatis', d.territorial_date, d.region_key, d.name
    FROM destatis_gem AS d
    WHERE NOT EXISTS (SELECT 1 FROM gem WHERE gem.ars = d.region_key)
    UNION ALL
    SELECT 'gemeinde_only_in_geography', q.territorial_date, gem.ars, gem.gemeinde_name
    FROM gem CROSS JOIN quarters AS q
    WHERE NOT EXISTS (
        SELECT 1 FROM destatis_gem AS d
        WHERE d.territorial_date = q.territorial_date AND d.region_key = gem.ars
    )
    UNION ALL
    SELECT 'kreis_only_in_destatis', d.territorial_date, d.region_key, d.name
    FROM destatis_krs AS d
    WHERE NOT EXISTS (SELECT 1 FROM krs WHERE krs.kreis_key = d.region_key)
    UNION ALL
    SELECT 'kreis_only_in_geography', q.territorial_date, krs.kreis_key, krs.kreis_name
    FROM krs CROSS JOIN quarters AS q
    WHERE NOT EXISTS (
        SELECT 1 FROM destatis_krs AS d
        WHERE d.territorial_date = q.territorial_date AND d.region_key = krs.kreis_key
    )
    UNION ALL
    SELECT 'kreis_area_changed', later.territorial_date, later.kreis_key,
           round(first.area_km2::numeric, 2) || ' -> ' || round(later.area_km2::numeric, 2) || ' km²'
    FROM kreis_area AS later
    JOIN first_quarter AS f ON later.territorial_date > f.territorial_date
    JOIN kreis_area AS first
      ON first.territorial_date = f.territorial_date AND first.kreis_key = later.kreis_key
    WHERE abs(later.area_km2 - first.area_km2) > p_max_area_change_km2
    ORDER BY 1, 2, 3
$$;

-- Area consistency: Gemeinden should partition their Kreis. Reported, not
-- gating: VG250 is generalised, so tiny sliver differences are possible.
CREATE OR REPLACE FUNCTION normalized.kreis_area_partition(
    p_geography_version text
) RETURNS TABLE(
    kreis_key text,
    kreis_area_m2 double precision,
    gemeinde_area_sum_m2 double precision,
    relative_difference double precision
)
    LANGUAGE sql STABLE
    AS $$
    SELECT k.kreis_key, k.area_m2, SUM(g.area_m2),
           (SUM(g.area_m2) - k.area_m2) / k.area_m2
    FROM normalized.kreis AS k
    JOIN normalized.gemeinde AS g USING (geography_version, kreis_key)
    WHERE k.geography_version = p_geography_version
    GROUP BY k.kreis_key, k.area_m2
$$;

-- ---------------------------------------------------------------------------
-- Check 3: normalized Gemeinde population summed to Kreis, Land and Bund vs.
-- the totals Zensus 2022 publishes for those levels (same checksum-pinned
-- extracts). One row per published or derived region; FULL JOIN, so a
-- region present on only one side shows up with a NULL.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION normalized.check_source_totals(
    p_geography_version text,
    p_source_sha256s text[]
) RETURNS TABLE(
    level text,
    region_key text,
    region_name text,
    gemeinde_sum bigint,
    published_total bigint,
    difference bigint
)
    LANGUAGE sql STABLE
    AS $$
    WITH gem AS (
        SELECT g.kreis_key, g.land_key, p.population_total::bigint AS population
        FROM normalized.gemeinde_population AS p
        JOIN normalized.gemeinde AS g
          ON g.geography_version = p.geography_version AND g.ars = p.ars
        WHERE p.geography_version = p_geography_version
          AND p.population_total IS NOT NULL
    ),
    derived AS (
        SELECT 'krs'::text AS level, gem.kreis_key AS region_key, SUM(gem.population)::bigint AS s
        FROM gem GROUP BY gem.kreis_key
        UNION ALL
        SELECT 'lan', gem.land_key, SUM(gem.population)::bigint FROM gem GROUP BY gem.land_key
        UNION ALL
        SELECT 'sta', 'DG', SUM(gem.population)::bigint FROM gem  -- Zensus key of Germany
    ),
    published AS (
        SELECT z.level, z.region_key, z.region_name,
               z.population_total
        FROM normalized.zensus_published_population AS z
        WHERE z.source_sha256 = ANY (p_source_sha256s)
          AND z.level IN ('krs', 'lan', 'sta')
    )
    SELECT COALESCE(p.level, d.level),
           COALESCE(p.region_key, d.region_key),
           p.region_name,
           d.s,
           p.population_total,
           p.population_total - d.s
    FROM published AS p
    FULL JOIN derived AS d
      ON d.level = p.level AND d.region_key = p.region_key
    ORDER BY 1 DESC, 2
$$;
