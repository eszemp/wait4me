"""Step 03: match arrivals to departures (transfer pairs).

Tables written to data/analysis.duckdb
  min_transfer_times   minimum transfer time per (cluster, from stop place, to stop place)
  transfer_pairs       one row per transfer pair, column match_mode in
                         'earliest'      first feasible departure of another trip (one per arrival),
                                         same idea as CalculateBufferTimes
                         'all_services'  first feasible departure of *each* departing service
                                         that passengers from this arrival would plan to take

A departure is feasible if dep_time >= arr_time + min_transfer_time and it is neither the
same trip nor the service the arriving vehicle continues as (staying seated is no transfer).

Usage
  python 03_match_transfers.py
"""
import pandas as pd

import config
from lib.db import connect, local_hour
from lib.transfer_times import load_transfer_rules, min_transfer_time


def build_min_transfer_times(con):
    pairs = con.execute(
        """
        SELECT DISTINCT a.cluster_id, a.stop_place_ref AS from_place, d.stop_place_ref AS to_place
        FROM (SELECT DISTINCT cluster_id, stop_place_ref FROM arrivals) a
        JOIN (SELECT DISTINCT cluster_id, stop_place_ref FROM departures) d USING (cluster_id)
        """
    ).df()
    rules = load_transfer_rules(config.INPUT_TRANSFERS_TXT)
    pairs["mtt_s"] = [
        min_transfer_time(rules, f, t, config.DEFAULT_MIN_TRANSFER_TIME_S)
        for f, t in zip(pairs["from_place"], pairs["to_place"])
    ]
    pairs["mtt_source"] = [
        "pair" if (f, t) in rules and f != t
        else "station" if (f, f) in rules or (t, t) in rules
        else "default"
        for f, t in zip(pairs["from_place"], pairs["to_place"])
    ]
    con.register("mtt_df", pairs)
    con.execute("CREATE OR REPLACE TABLE min_transfer_times AS SELECT * FROM mtt_df")
    print("min_transfer_times by source:", pairs["mtt_source"].value_counts().to_dict())


def candidate_sql(horizon_min, arrival_filter="TRUE"):
    """Feasible (arrival, departure) combinations within a search horizon."""
    return f"""
        SELECT
            a.arr_id, d.dep_id, a.cluster_id,
            a.arr_time, d.dep_time, m.mtt_s,
            epoch(d.dep_time - a.arr_time) - m.mtt_s AS buffer_s,
            d.service_key, a.feeder_key, a.through_service_key, a.next_same_feeder_arr,
            a.prev_stop_place_ref AS arr_prev_stop_place_ref,
            d.next_stop_place_ref AS dep_next_stop_place_ref
        FROM arrivals a
        JOIN departures d
          ON d.cluster_id = a.cluster_id
         AND d.dep_time >= a.arr_time
         AND d.dep_time <= a.arr_time + to_minutes({int(horizon_min)})
        JOIN min_transfer_times m
          ON m.cluster_id = a.cluster_id
         AND m.from_place = a.stop_place_ref
         AND m.to_place = d.stop_place_ref
        WHERE {arrival_filter}
          AND epoch(d.dep_time - a.arr_time) >= m.mtt_s
          AND NOT (d.journey_ref = a.journey_ref
                   AND d.operating_day_ref IS NOT DISTINCT FROM a.operating_day_ref)
          AND d.service_key IS DISTINCT FROM a.through_service_key
          {return_trip_filter()}
    """


def return_trip_filter():
    """Exclude departures heading back to the stop the arrival came from."""
    if not config.EXCLUDE_RETURN_TRIPS:
        return ""
    return "AND NOT coalesce(d.next_stop_place_ref = a.prev_stop_place_ref, FALSE)"


def match_earliest(con):
    con.execute("CREATE OR REPLACE TEMP TABLE pairs_earliest (arr_id BIGINT, dep_id BIGINT, mtt_s INTEGER, buffer_s DOUBLE)")
    for horizon in config.EARLIEST_SEARCH_HORIZON_MIN:
        con.execute(
            f"""
            INSERT INTO pairs_earliest
            SELECT arr_id, dep_id, mtt_s, buffer_s
            FROM ({candidate_sql(horizon, "a.arr_id NOT IN (SELECT arr_id FROM pairs_earliest)")})
            QUALIFY row_number() OVER (PARTITION BY arr_id ORDER BY dep_time, dep_id) = 1
            """
        )


def match_all_services(con):
    filters = [f"buffer_s <= {config.MAX_PLANNED_WAIT_MIN * 60}"]
    last_feeder = (
        "AND (next_same_feeder_arr IS NULL OR epoch(dep_time - next_same_feeder_arr) < mtt_s)"
        if config.LAST_FEEDER_ONLY
        else ""
    )
    horizon = config.MAX_PLANNED_WAIT_MIN + 30  # + generous upper bound for the transfer time
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE pairs_all AS
        SELECT arr_id, dep_id, mtt_s, buffer_s
        FROM (
            SELECT * FROM ({candidate_sql(horizon)})
            WHERE {" AND ".join(filters)}
            QUALIFY row_number() OVER (PARTITION BY arr_id, service_key ORDER BY dep_time, dep_id) = 1
        )
        WHERE TRUE {last_feeder}
        """
    )


def main():
    con = connect()
    build_min_transfer_times(con)

    match_earliest(con)
    match_all_services(con)

    con.execute(
        f"""
        CREATE OR REPLACE TABLE transfer_pairs AS
        WITH p AS (
            SELECT 'earliest' AS match_mode, * FROM pairs_earliest
            UNION ALL
            SELECT 'all_services' AS match_mode, * FROM pairs_all
        )
        SELECT
            row_number() OVER (ORDER BY p.match_mode, a.cluster_id, a.arr_time, d.dep_time) AS pair_id,
            p.match_mode,
            a.cluster_id,
            p.arr_id, p.dep_id,
            a.arr_time, d.dep_time,
            {local_hour('a.arr_time')} AS local_hour,
            p.mtt_s, p.buffer_s,
            a.line_name AS arr_line_name, a.mode AS arr_mode,
            a.feeder_key AS arr_feeder_key, a.prev_stop_name AS arr_prev_stop_name,
            a.origin_text AS arr_origin, a.stop_place_ref AS arr_stop_place_ref,
            d.line_name AS dep_line_name, d.mode AS dep_mode,
            d.service_key AS dep_service_key, d.next_stop_name AS dep_next_stop_name,
            d.destination_text AS dep_destination, d.stop_place_ref AS dep_stop_place_ref,
            d.headway_after_s, d.headway_before_s, d.last_of_day
        FROM p
        JOIN arrivals a USING (arr_id)
        JOIN departures d USING (dep_id)
        """
    )

    print(
        con.execute(
            """
            SELECT match_mode, count(*) AS pairs, count(DISTINCT arr_id) AS arrivals_with_pair,
                   round(median(buffer_s) / 60, 1) AS median_buffer_min
            FROM transfer_pairs GROUP BY match_mode ORDER BY match_mode
            """
        ).df().to_string(index=False)
    )
    n_arr = con.execute("SELECT count(*) FROM arrivals").fetchone()[0]
    print(f"arrivals in window: {n_arr}")
    con.close()


if __name__ == "__main__":
    main()
