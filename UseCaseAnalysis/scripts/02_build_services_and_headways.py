"""Step 02: load raw stop events into DuckDB, define departing services, compute headways.

Tables written to data/analysis.duckdb
  clusters      one row per station cluster (name, member stops, refs, LV95 coordinates)
  ref_map       stop-place ref -> cluster: every ref (and so every event) belongs to
                exactly one cluster
  arrivals      arrivals in the analysis window, with the incoming service key
  departures    departures (window + lookahead) with service key and headways
  onward_calls  first N onward calls of each departure (long format)
  services      one row per departing service: frequency statistics

Clusters are rebuilt here from the refs step 01 found by name, in two steps:
  1. For each stop keep its own ref plus the name-matched refs within
     MAX_CLUSTER_DISTANCE_M (name matching alone puts "Biel (Goms)" together with
     "Biel/Bienne", 80 km away).
  2. Merge stops whose ref sets overlap (e.g. "Aarau" and "Aarau, Bahnhof Süd"), so no
     train is counted at two stations.
Events are taken from a pool of all fetched events keyed by the ref they were queried
under, so re-clustering never needs a new download.

Service key = cluster + line + direction, where direction is the next stop place of the
departure (falls back to the destination text). This groups short-runs of the same line
together and separates the two directions of a line.

Usage
  python 02_build_services_and_headways.py
"""
import geopandas as gpd
import pandas as pd

import config
from lib.db import connect, local_hour
from lib.refs import to_stop_place_ref
from lib.station_clusters import load_ref_coordinates, merge_overlapping, refs_near_stop


def build_clusters_frame():
    """Return (clusters, ref_map) for all stops whose events were fetched."""
    stops = gpd.read_parquet(config.STOP_CLUSTERS_PATH)
    fetched = {p.stem for p in config.STOP_EVENTS_DIR.glob("*.parquet")}
    stops = stops[stops["cluster_id"].isin(fetched)].copy()

    all_stops = gpd.read_file(config.INPUT_STOPS_GPKG, layer=config.INPUT_STOPS_LAYER, columns=["Nummer"])
    ref_coords = load_ref_coordinates(all_stops)

    stops["own_ref"] = stops["Nummer"].astype(str).map(to_stop_place_ref)
    stops["near_refs"] = [
        refs_near_stop(own, (pt.x, pt.y), refs, ref_coords, config.MAX_CLUSTER_DISTANCE_M)
        for own, pt, refs in zip(stops["own_ref"], stops.geometry, stops["cluster_refs"])
    ]
    n_dropped = int((stops["cluster_refs"].map(len) - stops["near_refs"].map(len)).sum())
    print(f"refs dropped as too far from their stop (> {config.MAX_CLUSTER_DISTANCE_M} m): {n_dropped}")

    merged = merge_overlapping(dict(zip(stops["Nummer"], stops["near_refs"])))
    stops["cluster_id"] = stops["Nummer"].map(lambda n: merged[n][0])
    merged_refs = {cid: refs for cid, refs in merged.values()}
    ref_map = pd.DataFrame(
        [(ref, cid) for cid, refs in merged_refs.items() for ref in refs],
        columns=["ref", "cluster_id"],
    )

    # Name the cluster after its train station if it has one, else its shortest stop name.
    stops["is_rail"] = stops["Verkehrsmittel_Bezeichnung"].fillna("").str.contains("Zug")
    stops["name_len"] = stops["Name"].str.len()
    stops = stops.sort_values(["cluster_id", "is_rail", "name_len"], ascending=[True, False, True])

    rows = []
    for cluster_id, group in stops.groupby("cluster_id", sort=False):
        rows.append(
            {
                "cluster_id": cluster_id,
                "cluster_name": group["Name"].iloc[0],
                "main_stop_nummer": int(group["Nummer"].iloc[0]),
                "stop_numbers": [int(n) for n in group["Nummer"]],
                "stop_names": list(group["Name"]),
                "cluster_refs": merged_refs[cluster_id],
                "x_lv95": float(group.geometry.x.mean()),
                "y_lv95": float(group.geometry.y.mean()),
            }
        )
    return pd.DataFrame(rows), ref_map


def main():
    con = connect()
    events_glob = str(config.STOP_EVENTS_DIR / "*.parquet").replace("\\", "/")

    clusters, ref_map = build_clusters_frame()
    con.register("clusters_df", clusters)
    con.register("ref_map_df", ref_map)
    con.execute("CREATE OR REPLACE TABLE clusters AS SELECT * FROM clusters_df")
    con.execute("CREATE OR REPLACE TABLE ref_map AS SELECT * FROM ref_map_df")
    con.execute("DROP TABLE IF EXISTS cluster_map")
    print(f"clusters: {len(clusters)} (from {len(ref_map)} refs)")

    window_start = config.WINDOW_START.isoformat()
    window_end = config.WINDOW_END.isoformat()

    # Pool all fetched events by the ref they were queried under (a ref can have been fetched
    # in several name clusters), assign each ref to its cluster, drop duplicates per cluster.
    con.execute(
        f"""
        CREATE OR REPLACE TABLE stop_events AS
        SELECT m.cluster_id, e.* EXCLUDE (cluster_id)
        FROM read_parquet('{events_glob}') e
        JOIN ref_map m ON m.ref = e.queried_ref
        QUALIFY row_number() OVER (
            PARTITION BY m.cluster_id, e.event_type, e.operating_day_ref,
                         coalesce(e.journey_ref, e.line_name || '|' || e.destination_text),
                         e.event_time
            ORDER BY e.queried_ref
        ) = 1
        """
    )

    # ----------------------------------------------------------------------------------
    # Departures with service key and headways
    # ----------------------------------------------------------------------------------
    con.execute(
        f"""
        CREATE OR REPLACE TABLE departures AS
        WITH base AS (
            SELECT
                cluster_id,
                event_time AS dep_time,
                operating_day_ref, journey_ref,
                coalesce(mode, '?') || ':' || coalesce(line_name, line_ref) AS line_key,
                line_name, public_code, mode, submode, product_category, train_number,
                destination_text, stop_place_ref, stop_name, planned_quay,
                next_stop_place_ref, next_stop_name,
                coalesce(next_stop_place_ref, 'dest:' || destination_text) AS direction_key,
                onward_calls[1].arr_time AS next_stop_arr_time,
                onward_calls,
                event_time >= TIMESTAMPTZ '{window_start}'
                    AND event_time <= TIMESTAMPTZ '{window_end}' AS in_window
            FROM stop_events
            WHERE event_type = 'departure'
        )
        SELECT
            row_number() OVER (ORDER BY cluster_id, dep_time, line_key, journey_ref) AS dep_id,
            cluster_id || '|' || line_key || '|' || direction_key AS service_key,
            *,
            -- next / previous departure of the same service strictly later / earlier
            -- (coupled trains leaving at the same minute must not produce a 0 headway)
            min(dep_time) OVER (
                PARTITION BY cluster_id, line_key, direction_key ORDER BY dep_time
                RANGE BETWEEN INTERVAL 1 SECOND FOLLOWING AND UNBOUNDED FOLLOWING
            ) AS next_same_service_dep,
            max(dep_time) OVER (
                PARTITION BY cluster_id, line_key, direction_key ORDER BY dep_time
                RANGE BETWEEN UNBOUNDED PRECEDING AND INTERVAL 1 SECOND PRECEDING
            ) AS prev_same_service_dep
        FROM base
        """
    )
    con.execute(
        """
        ALTER TABLE departures ADD COLUMN headway_after_s DOUBLE;
        ALTER TABLE departures ADD COLUMN headway_before_s DOUBLE;
        ALTER TABLE departures ADD COLUMN last_of_day BOOLEAN;
        UPDATE departures SET
            headway_after_s  = epoch(next_same_service_dep - dep_time),
            headway_before_s = epoch(dep_time - prev_same_service_dep),
            last_of_day      = next_same_service_dep IS NULL;
        """
    )

    # ----------------------------------------------------------------------------------
    # Onward calls (long format) - used for the alternative-aware penalty
    # ----------------------------------------------------------------------------------
    con.execute(
        """
        CREATE OR REPLACE TABLE onward_calls AS
        SELECT
            dep_id, cluster_id, dep_time, service_key,
            oc.seq, oc.stop_place_ref, oc.stop_name,
            coalesce(oc.arr_time, oc.dep_time) AS arr_time
        FROM departures, UNNEST(onward_calls) AS t(oc)
        """
    )
    con.execute("ALTER TABLE departures DROP COLUMN onward_calls")

    # ----------------------------------------------------------------------------------
    # Arrivals with incoming service key and the service the vehicle continues as
    # ----------------------------------------------------------------------------------
    con.execute(
        f"""
        CREATE OR REPLACE TABLE arrivals AS
        WITH base AS (
            SELECT
                cluster_id,
                event_time AS arr_time,
                operating_day_ref, journey_ref,
                coalesce(mode, '?') || ':' || coalesce(line_name, line_ref) AS line_key,
                line_name, public_code, mode, submode, product_category, train_number,
                origin_text, destination_text, stop_place_ref, stop_name, planned_quay,
                prev_stop_place_ref, prev_stop_name
            FROM stop_events
            WHERE event_type = 'arrival'
              AND event_time >= TIMESTAMPTZ '{window_start}'
              AND event_time <= TIMESTAMPTZ '{window_end}'
        )
        SELECT
            row_number() OVER (ORDER BY b.cluster_id, b.arr_time, b.line_key, b.journey_ref) AS arr_id,
            b.cluster_id || '|' || b.line_key || '|from:' || coalesce(b.prev_stop_place_ref, 'origin') AS feeder_key,
            b.*,
            d.service_key AS through_service_key,
            d.dep_time AS through_dep_time
        FROM base b
        LEFT JOIN (
            SELECT DISTINCT ON (cluster_id, operating_day_ref, journey_ref)
                cluster_id, operating_day_ref, journey_ref, service_key, dep_time
            FROM departures
            WHERE journey_ref IS NOT NULL
            ORDER BY cluster_id, operating_day_ref, journey_ref, dep_time
        ) d
          ON d.cluster_id = b.cluster_id
         AND d.operating_day_ref IS NOT DISTINCT FROM b.operating_day_ref
         AND d.journey_ref = b.journey_ref
         AND d.dep_time >= b.arr_time
        """
    )
    con.execute(
        """
        ALTER TABLE arrivals ADD COLUMN next_same_feeder_arr TIMESTAMPTZ;
        UPDATE arrivals a SET next_same_feeder_arr = n.next_arr
        FROM (
            SELECT arr_id, min(arr_time) OVER (
                PARTITION BY feeder_key ORDER BY arr_time
                RANGE BETWEEN INTERVAL 1 SECOND FOLLOWING AND UNBOUNDED FOLLOWING
            ) AS next_arr
            FROM arrivals
        ) n
        WHERE a.arr_id = n.arr_id;
        """
    )

    # ----------------------------------------------------------------------------------
    # Services: frequency statistics per departing service (within the window)
    # ----------------------------------------------------------------------------------
    con.execute(
        f"""
        CREATE OR REPLACE TABLE services AS
        WITH w AS (SELECT * FROM departures WHERE in_window),
        hourly AS (
            SELECT service_key, {local_hour('dep_time')} AS h, count(*) AS n
            FROM w GROUP BY ALL
        )
        SELECT
            w.service_key,
            any_value(w.cluster_id) AS cluster_id,
            any_value(w.line_key) AS line_key,
            mode(w.line_name) AS line_name,
            mode(w.mode) AS mode,
            any_value(w.direction_key) AS direction_key,
            any_value(w.next_stop_name) AS next_stop_name,
            mode(w.destination_text) AS main_destination,
            count(*) AS n_departures,
            min(w.dep_time) AS first_dep,
            max(w.dep_time) AS last_dep,
            median(w.headway_after_s) / 60 AS median_headway_min,
            max(w.headway_after_s) / 60 AS max_headway_min,
            (SELECT max(n) FROM hourly h WHERE h.service_key = w.service_key) AS max_deps_per_hour
        FROM w
        GROUP BY w.service_key
        """
    )

    for table in ["clusters", "arrivals", "departures", "onward_calls", "services"]:
        n = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        print(f"{table}: {n} rows")
    con.close()


if __name__ == "__main__":
    main()
