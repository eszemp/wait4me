"""Step 06: costs and benefits of holding a departure for a late feeder (wait decisions).

Builds on the all_services transfer pairs of steps 03/04.

Tables written to data/analysis.duckdb
  downstream             per departure in the window: the next DOWNSTREAM_STOPS arrivals of
                         the same trip at other stations
  arrival_break_profile  per arrival and hold h: how many of its transfer pairs break if it
                         arrives h minutes late, and the time lost by them
  hold_impact            per departure and hold h: downstream effect of holding it h minutes
                         (= Wait4Me's delay impact, computed for every departure), incl. the
                         app's small / medium / large rating
  wait_scenarios         per transfer pair broken by a feeder delay d: the hold needed to save
                         it, the time saved for the transferring passenger and the time lost
                         downstream -> worth_waiting
  line_routes            per departure: operator and route label, for route-level results
  station_region         per station: BFS municipal type of the main stop's municipality and
                         the region class (urban / periurban / rural centre / rural / abroad)

Model assumptions (state them in the text)
  - every transfer opportunity counts as one passenger (no ridership data)
  - a hold delays the held trip by h minutes at all downstream stations (no recovery time)
  - only the held trip is affected (no vehicle rotations / crew connections)
  - the cost side counts only downstream broken transfers; passengers staying on board are
    additionally delayed by h minutes each (reported separately, not in worth_waiting)

Definitions
  penalty_min        time the transferring passenger loses if the connection breaks:
                     alt_penalty (later arrival at the departure's next stop with any line),
                     or NO_NEXT_SERVICE_PENALTY_MIN if there is no alternative
  benefit_min        penalty_min - hold_min   (with the hold they are only hold_min late)
  cost_min           sum of penalty_min over all downstream transfers broken by the hold
  worth_waiting      benefit_min > cost_min

Headway-based variant (hold_impact.lost_hw_*; Fig. 4 of the paper)
  a missed connection costs the headway of the missed service (wait for its next departure,
  NO_NEXT_SERVICE_PENALTY_MIN if there is none)
  lost_hw_min          sum of these headways over all transfers broken at the downstream stations
  lost_hw_per_stop_min lost_hw_min / number of downstream stations (stations without transfers
                       and transfers that still work count as 0)
  the waited-for passenger saves the headway of the held service minus the hold

Usage
  python 06_wait_decision_analysis.py
"""
import urllib.request

import geopandas as gpd
import pandas as pd

import config
from lib.db import connect

NO_NEXT_S = config.NO_NEXT_SERVICE_PENALTY_MIN * 60
HIGH_S = config.HIGH_PENALTY_MIN * 60


def station_region(con):
    """Region class per station from the BFS municipal typology (downloaded once to data/raw)."""
    if not config.MUNICIPAL_TYPOLOGY_CSV.exists():
        config.RAW_DIR.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(config.MUNICIPAL_TYPOLOGY_URL, config.MUNICIPAL_TYPOLOGY_CSV)
    typ = pd.read_csv(config.MUNICIPAL_TYPOLOGY_CSV, usecols=["BfsCode", config.MUNICIPAL_TYPOLOGY_COLUMN])
    typ.columns = ["municipality_nr", "municipal_type"]
    stops = gpd.read_file(config.INPUT_STOPS_GPKG, layer=config.INPUT_STOPS_LAYER, ignore_geometry=True,
                          columns=["Nummer", "Gemeinde_Nummer"])
    stops = stops.rename(columns={"Nummer": "main_stop_nummer", "Gemeinde_Nummer": "municipality_nr"})
    classes = pd.DataFrame(list(config.REGION_CLASSES.items()), columns=["municipal_type", "region"])
    con.register("typ", typ)
    con.register("stops", stops)
    con.register("classes", classes)
    con.execute(
        """
        CREATE OR REPLACE TABLE station_region AS
        SELECT c.cluster_id, s.municipality_nr, t.municipal_type,
               coalesce(k.region, 'abroad') AS region   -- foreign municipalities have no BFS type
        FROM clusters c
        LEFT JOIN stops s ON s.main_stop_nummer = c.main_stop_nummer
        LEFT JOIN typ t ON t.municipality_nr = s.municipality_nr
        LEFT JOIN classes k ON k.municipal_type = t.municipal_type
        """
    )
    for name in ("typ", "stops", "classes"):
        con.unregister(name)


def main():
    con = connect()
    con.execute("SET preserve_insertion_order = false")
    holds = ", ".join(str(h) for h in config.HOLD_MIN)
    delays = ", ".join(str(d) for d in config.FEEDER_DELAYS_MIN)

    print("downstream ...")
    con.execute(
        f"""
        CREATE OR REPLACE TABLE downstream AS
        SELECT d.dep_id, a.arr_id, a.cluster_id,
               row_number() OVER (PARTITION BY d.dep_id ORDER BY a.arr_time) AS k
        FROM departures d
        JOIN arrivals a
          ON a.journey_ref = d.journey_ref
         AND a.operating_day_ref IS NOT DISTINCT FROM d.operating_day_ref
         AND a.arr_time > d.dep_time
         AND a.cluster_id <> d.cluster_id
        WHERE d.in_window
        QUALIFY k <= {config.DOWNSTREAM_STOPS}
        """
    )

    print("arrival_break_profile ...")
    con.execute(
        f"""
        CREATE OR REPLACE TABLE arrival_break_profile AS
        SELECT p.arr_id, h.h,
               count(*) AS n_pairs,
               count(*) FILTER (WHERE p.buffer_s < h.h * 60) AS n_broken,
               count(*) FILTER (WHERE p.buffer_s < h.h * 60
                                  AND (m.alt_penalty_s IS NULL OR m.alt_penalty_s >= {HIGH_S})) AS n_broken_vuln,
               coalesce(sum(coalesce(m.alt_penalty_s, {NO_NEXT_S})) FILTER (WHERE p.buffer_s < h.h * 60), 0) / 60
                   AS lost_min
        FROM transfer_pairs p
        JOIN transfer_metrics m USING (pair_id)
        CROSS JOIN (SELECT unnest([{holds}]) AS h) h
        WHERE p.match_mode = 'all_services'
        GROUP BY p.arr_id, h.h
        """
    )
    # App-equivalent view: the backend uses one buffer per downstream stop, the earliest
    # connection (as stored by CalculateBufferTimes). Add it so the app rating can be reproduced.
    con.execute(
        f"""
        CREATE OR REPLACE TABLE arrival_break_profile AS
        WITH e AS (SELECT arr_id, buffer_s AS earliest_buffer_s FROM transfer_pairs WHERE match_mode = 'earliest'),
        h AS (SELECT unnest([{holds}]) AS h)
        SELECT coalesce(b.arr_id, e.arr_id) AS arr_id, coalesce(b.h, h.h) AS h,
               coalesce(b.n_pairs, 0) AS n_pairs, coalesce(b.n_broken, 0) AS n_broken,
               coalesce(b.n_broken_vuln, 0) AS n_broken_vuln, coalesce(b.lost_min, 0) AS lost_min,
               e.earliest_buffer_s IS NOT NULL AS has_earliest,
               coalesce(e.earliest_buffer_s < h.h * 60, FALSE) AS earliest_broken
        FROM e CROSS JOIN h
        FULL JOIN arrival_break_profile b ON b.arr_id = e.arr_id AND b.h = h.h
        """
    )

    print("hold_impact ...")
    con.execute(
        f"""
        CREATE OR REPLACE TABLE hold_impact AS
        WITH agg AS (
            SELECT ds.dep_id, b.h,
                   count(*) FILTER (WHERE b.n_pairs > 0) AS n_stations_with_transfers,
                   count(*) FILTER (WHERE b.has_earliest) AS n_stations_app,
                   count(*) FILTER (WHERE b.earliest_broken) AS n_stations_broken_app,
                   count(*) FILTER (WHERE b.n_broken > 0) AS n_stations_broken,
                   count(*) FILTER (WHERE b.n_broken_vuln > 0) AS n_stations_broken_vuln,
                   sum(b.n_broken) AS n_broken,
                   sum(b.n_broken_vuln) AS n_broken_vuln,
                   sum(b.lost_min) AS lost_min
            FROM downstream ds JOIN arrival_break_profile b USING (arr_id)
            GROUP BY ds.dep_id, b.h
        ),
        n_down AS (SELECT dep_id, count(*) AS n_downstream_stations FROM downstream GROUP BY dep_id),
        base AS (
            SELECT d.dep_id, h.h
            FROM departures d CROSS JOIN (SELECT unnest([{holds}]) AS h) h
            WHERE d.in_window
        )
        SELECT
            base.dep_id, base.h,
            coalesce(n_down.n_downstream_stations, 0) AS n_downstream_stations,
            coalesce(agg.n_stations_with_transfers, 0) AS n_stations_with_transfers,
            coalesce(agg.n_stations_broken, 0) AS n_stations_broken,
            coalesce(agg.n_stations_broken_vuln, 0) AS n_stations_broken_vuln,
            coalesce(agg.n_broken, 0) AS n_broken,
            coalesce(agg.n_broken_vuln, 0) AS n_broken_vuln,
            coalesce(agg.lost_min, 0) AS lost_min,
            -- share of downstream stations with any broken planned connection
            100.0 * coalesce(agg.n_stations_broken, 0) / nullif(agg.n_stations_with_transfers, 0) AS pct_stations_broken,
            100.0 * coalesce(agg.n_stations_broken_vuln, 0) / nullif(agg.n_stations_with_transfers, 0) AS pct_stations_broken_vuln,
            -- exactly the backend rule: earliest connection per downstream stop, broken if buffer < hold
            100.0 * coalesce(agg.n_stations_broken_app, 0) / nullif(agg.n_stations_app, 0) AS pct_stations_broken_app
        FROM base
        LEFT JOIN agg USING (dep_id, h)
        LEFT JOIN n_down USING (dep_id)
        """
    )
    con.execute(
        f"""
        ALTER TABLE hold_impact ADD COLUMN app_rating VARCHAR;
        UPDATE hold_impact SET app_rating = CASE
            WHEN coalesce(pct_stations_broken_app, 0) < {config.APP_RATING_SMALL_MAX_PCT} THEN 'small'
            WHEN pct_stations_broken_app < {config.APP_RATING_MEDIUM_MAX_PCT} THEN 'medium'
            ELSE 'large' END;
        """
    )

    print("hold_impact: headway-based time lost ...")
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE arrival_headway_loss AS
        SELECT p.arr_id, h.h,
               sum(coalesce(p.headway_after_s, {NO_NEXT_S})) FILTER (WHERE p.buffer_s < h.h * 60) / 60 AS lost_hw_min
        FROM transfer_pairs p
        CROSS JOIN (SELECT unnest([{holds}]) AS h) h
        WHERE p.match_mode = 'all_services'
        GROUP BY ALL;

        CREATE OR REPLACE TEMP TABLE dep_headway_loss AS
        SELECT ds.dep_id, a.h, sum(a.lost_hw_min) AS lost_hw_min
        FROM downstream ds JOIN arrival_headway_loss a USING (arr_id)
        GROUP BY ALL;

        ALTER TABLE hold_impact ADD COLUMN lost_hw_min DOUBLE;
        ALTER TABLE hold_impact ADD COLUMN lost_hw_per_stop_min DOUBLE;
        UPDATE hold_impact SET lost_hw_min = 0, lost_hw_per_stop_min = 0;
        UPDATE hold_impact hi SET
            lost_hw_min = coalesce(l.lost_hw_min, 0),
            lost_hw_per_stop_min = coalesce(l.lost_hw_min, 0) / hi.n_downstream_stations
        FROM dep_headway_loss l
        WHERE l.dep_id = hi.dep_id AND l.h = hi.h AND hi.n_downstream_stations > 0;
        """
    )

    print("station_region ...")
    station_region(con)

    print("wait_scenarios ...")
    con.execute(
        f"""
        CREATE OR REPLACE TABLE wait_scenarios AS
        SELECT
            p.pair_id, p.cluster_id, p.dep_id, p.arr_id, p.local_hour,
            p.arr_mode, p.dep_mode, p.dep_line_name, p.dep_service_key,
            s.d AS feeder_delay_min,
            ceil((s.d * 60 - p.buffer_s) / 60)::INTEGER AS hold_min,
            coalesce(m.alt_penalty_s, {NO_NEXT_S}) / 60 AS penalty_min,
            m.is_vulnerable, m.no_alternative, m.headway_bin,
            hi.n_downstream_stations, hi.n_broken AS downstream_broken,
            hi.n_broken_vuln AS downstream_broken_vuln,
            hi.lost_min AS cost_min,
            hi.pct_stations_broken, hi.pct_stations_broken_app, hi.app_rating,
            hi.dep_id IS NULL AS hold_outside_window
        FROM transfer_pairs p
        JOIN transfer_metrics m USING (pair_id)
        CROSS JOIN (SELECT unnest([{delays}]) AS d) s
        LEFT JOIN hold_impact hi
          ON hi.dep_id = p.dep_id AND hi.h = ceil((s.d * 60 - p.buffer_s) / 60)::INTEGER
        WHERE p.match_mode = 'all_services'
          AND p.buffer_s < s.d * 60
        """
    )
    con.execute(
        """
        ALTER TABLE wait_scenarios ADD COLUMN benefit_min DOUBLE;
        ALTER TABLE wait_scenarios ADD COLUMN worth_waiting BOOLEAN;
        UPDATE wait_scenarios SET
            benefit_min = penalty_min - hold_min,
            worth_waiting = (penalty_min - hold_min) > coalesce(cost_min, 0);
        """
    )

    print("line_routes ...")
    con.execute(
        """
        CREATE OR REPLACE TABLE line_routes AS
        WITH ops AS (
            SELECT DISTINCT ON (operating_day_ref, journey_ref) operating_day_ref, journey_ref, operator_ref
            FROM stop_events WHERE event_type = 'departure'
        )
        SELECT d.dep_id, d.cluster_id, d.line_key, d.line_name, d.mode, d.next_stop_place_ref,
               ops.operator_ref,
               d.line_key || '|' || coalesce(ops.operator_ref, '?') AS route_id
        FROM departures d
        LEFT JOIN ops USING (operating_day_ref, journey_ref)
        WHERE d.in_window
        """
    )

    print(
        con.execute(
            """
            SELECT h, count(*) AS departures,
                   round(avg(n_broken), 2) AS avg_broken,
                   round(avg(n_broken_vuln), 2) AS avg_broken_vuln,
                   round(avg(lost_min), 1) AS avg_lost_min,
                   round(avg(lost_hw_per_stop_min), 2) AS avg_lost_hw_per_stop_min,
                   round(avg((app_rating = 'small')::INT), 3) AS share_small,
                   round(avg((app_rating = 'large')::INT), 3) AS share_large
            FROM hold_impact GROUP BY h ORDER BY h
            """
        ).df().to_string(index=False)
    )
    print(
        con.execute(
            """
            SELECT feeder_delay_min, count(*) AS broken_transfers,
                   round(avg(is_vulnerable::INT), 3) AS share_vulnerable,
                   round(avg(worth_waiting::INT), 3) AS share_worth_waiting,
                   round(median(benefit_min), 1) AS median_benefit_min,
                   round(median(cost_min), 1) AS median_cost_min
            FROM wait_scenarios GROUP BY 1 ORDER BY 1
            """
        ).df().to_string(index=False)
    )
    con.close()


if __name__ == "__main__":
    main()
