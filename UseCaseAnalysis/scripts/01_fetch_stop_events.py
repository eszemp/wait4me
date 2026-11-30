"""Step 01: resolve station clusters and fetch all arrivals/departures from OJP.

Outputs
  data/raw/stop_clusters.parquet          GeoParquet, one row per stop with its cluster_id
  data/raw/stop_events/<cluster_id>.parquet   all arrivals + departures of a cluster
  data/raw/fetch_log.csv                  status per fetched cluster

The step is resumable: a cluster whose Parquet file exists is skipped. Delete the file
(or run with --refetch) to fetch it again.

Usage
  python 01_fetch_stop_events.py                       # all stops (or config.STATION_FILTER)
  python 01_fetch_stop_events.py --stations 8507000,8503000
  python 01_fetch_stop_events.py --limit 20            # first 20 clusters, for testing
"""
import argparse
import csv
import logging
import sys
from datetime import datetime, timedelta, timezone

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from dotenv import load_dotenv
from tqdm import tqdm

import config
from lib.ojp_client import AuthAccessDeniedError, MissingTokenError, OJPClient, OJPRequestError
from lib.refs import to_stop_place_ref
from lib.station_clusters import (
    NameLookupCache,
    cluster_id_for,
    lookup_refs_by_name,
    normalize_station_name,
)

TS = pa.timestamp("us", tz="UTC")
ONWARD_CALL_TYPE = pa.struct(
    [
        ("seq", pa.int16()),
        ("stop_place_ref", pa.string()),
        ("stop_name", pa.string()),
        ("arr_time", TS),
        ("dep_time", TS),
    ]
)
STOP_EVENT_SCHEMA = pa.schema(
    [
        ("cluster_id", pa.string()),
        ("queried_ref", pa.string()),
        ("event_type", pa.string()),
        ("event_time", TS),
        ("operating_day_ref", pa.string()),
        ("journey_ref", pa.string()),
        ("line_ref", pa.string()),
        ("line_name", pa.string()),
        ("public_code", pa.string()),
        ("direction_ref", pa.string()),
        ("mode", pa.string()),
        ("submode", pa.string()),
        ("product_category", pa.string()),
        ("train_number", pa.string()),
        ("operator_ref", pa.string()),
        ("origin_text", pa.string()),
        ("destination_text", pa.string()),
        ("stop_ref", pa.string()),
        ("stop_place_ref", pa.string()),
        ("stop_name", pa.string()),
        ("planned_quay", pa.string()),
        ("call_order", pa.int32()),
        ("this_arr_time", TS),
        ("this_dep_time", TS),
        ("prev_stop_place_ref", pa.string()),
        ("prev_stop_name", pa.string()),
        ("next_stop_place_ref", pa.string()),
        ("next_stop_name", pa.string()),
        ("onward_calls", pa.list_(ONWARD_CALL_TYPE)),
    ]
)

log = logging.getLogger("01_fetch")


def setup_logging():
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(config.LOG_DIR / "01_fetch_stop_events.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


# --------------------------------------------------------------------------------------
# Station clusters
# --------------------------------------------------------------------------------------
def load_stops(station_filter):
    stops = gpd.read_file(
        config.INPUT_STOPS_GPKG,
        layer=config.INPUT_STOPS_LAYER,
        columns=["Name", "Nummer", "Betriebspunkttyp_Code", "Verkehrsmittel_Bezeichnung"],
    )
    if station_filter:
        wanted = {int(n) for n in station_filter}
        stops = stops[stops["Nummer"].isin(wanted)].copy()
        missing = wanted - set(stops["Nummer"])
        if missing:
            print(f"Warning: stop numbers not found in GeoPackage: {sorted(missing)}")
    return stops.reset_index(drop=True)


def resolve_clusters(client, stops):
    """Assign each stop a cluster of canonical stop-place refs (cached by normalized name)."""
    cache = NameLookupCache(config.NAME_LOOKUP_CACHE_PATH)
    stops = stops.copy()
    stops["normalized_name"] = stops["Name"].map(normalize_station_name)

    names = sorted(set(stops["normalized_name"]) - set(cache.data))
    for name in tqdm(names, desc="Resolving station clusters"):
        try:
            refs = lookup_refs_by_name(client, name, config.NAME_SEARCH_RESULTS)
        except OJPRequestError as e:
            log.warning("name lookup failed for %r: %s", name, e)
            continue  # not cached -> retried on the next run
        cache.set(name, refs)
        if cache.dirty >= config.NAME_CACHE_SAVE_EVERY:
            cache.save()
    cache.save()

    cluster_refs = []
    for _, row in stops.iterrows():
        refs = set(cache.get(row["normalized_name"]) or [])
        refs.add(to_stop_place_ref(str(row["Nummer"])))
        cluster_refs.append(sorted(refs))

    stops["cluster_refs"] = cluster_refs
    stops["cluster_id"] = [cluster_id_for(refs) for refs in cluster_refs]
    return stops


def save_stop_clusters(stops):
    """Upsert the stop -> cluster mapping, so test runs on subsets accumulate."""
    if config.STOP_CLUSTERS_PATH.exists():
        existing = gpd.read_parquet(config.STOP_CLUSTERS_PATH)
        existing = existing[~existing["Nummer"].isin(stops["Nummer"])]
        stops = gpd.GeoDataFrame(
            pd.concat([existing, stops], ignore_index=True), crs=stops.crs
        )
    stops.to_parquet(config.STOP_CLUSTERS_PATH)


# --------------------------------------------------------------------------------------
# Stop events
# --------------------------------------------------------------------------------------
def fetch_events_for_ref(client, ref, event_type, start_utc, end_utc):
    """Page through all events of one type at one ref between start and end."""
    events = []
    current = start_utc
    while current < end_utc:
        batch = client.stop_events(
            ref,
            event_type,
            current,
            number_of_results=config.OJP_RESULTS_PER_REQUEST,
            onward_calls_kept=config.ONWARD_CALLS_KEPT,
        )
        if not batch:
            break

        events.extend(e for e in batch if start_utc <= e["event_time"] <= end_utc)
        last_time = max(e["event_time"] for e in batch)

        if last_time <= current:
            # More events at the same minute than one page holds: skip ahead one minute.
            log.warning("paging stalled at %s for %s %s, advancing 1 min", current, ref, event_type)
            current = current + timedelta(minutes=1)
        else:
            current = last_time
    return events


def dedupe_events(events):
    """Remove events seen twice (overlapping pages, several refs of one cluster)."""
    seen = set()
    unique = []
    for e in events:
        trip = e["journey_ref"] or f"{e['line_name']}|{e['destination_text']}"
        key = (e["event_type"], e["operating_day_ref"], trip, e["event_time"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(e)
    return unique


def fetch_cluster(client, cluster_id, refs):
    start_utc = config.WINDOW_START.astimezone(timezone.utc)
    end_utc = config.WINDOW_END.astimezone(timezone.utc)
    dep_end_utc = end_utc + config.DEPARTURE_LOOKAHEAD

    events = []
    for ref in refs:
        events += fetch_events_for_ref(client, ref, "arrival", start_utc, end_utc)
        events += fetch_events_for_ref(client, ref, "departure", start_utc, dep_end_utc)

    events = dedupe_events(events)
    for e in events:
        e["cluster_id"] = cluster_id
    return events


def write_events(cluster_id, events):
    config.STOP_EVENTS_DIR.mkdir(parents=True, exist_ok=True)
    path = config.STOP_EVENTS_DIR / f"{cluster_id}.parquet"
    tmp = path.with_suffix(".tmp")
    table = pa.Table.from_pylist(events, schema=STOP_EVENT_SCHEMA)
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(path)


def append_fetch_log(row):
    new_file = not config.FETCH_LOG_PATH.exists()
    config.FETCH_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(config.FETCH_LOG_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if new_file:
            writer.writeheader()
        writer.writerow(row)


# --------------------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------------------
def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stations", help="comma-separated stop numbers (overrides config.STATION_FILTER)")
    parser.add_argument("--limit", type=int, help="fetch at most this many clusters")
    parser.add_argument("--refetch", action="store_true", help="fetch clusters again even if a file exists")
    return parser.parse_args()


def main():
    args = parse_args()
    setup_logging()
    load_dotenv(config.ENV_FILE)

    station_filter = args.stations.split(",") if args.stations else config.STATION_FILTER

    try:
        client = OJPClient(
            endpoint=config.OJP_ENDPOINT,
            requestor_ref=config.OJP_REQUESTOR_REF,
            timeout=config.OJP_TIMEOUT_S,
            max_retries=config.MAX_RETRIES,
            retry_delay=config.RETRY_DELAY_S,
            rate_limit_wait=config.RATE_LIMIT_WAIT_S,
            request_pause=config.REQUEST_PAUSE_S,
        )
    except MissingTokenError as e:
        print(f"Configuration error: {e}")
        sys.exit(1)

    stops = load_stops(station_filter)
    print(f"{len(stops)} stops selected.")

    try:
        stops = resolve_clusters(client, stops)
    except AuthAccessDeniedError as e:
        print(f"Access denied while resolving clusters: {e}")
        sys.exit(1)

    config.RAW_DIR.mkdir(parents=True, exist_ok=True)
    save_stop_clusters(stops)
    clusters = stops.drop_duplicates("cluster_id")[["cluster_id", "cluster_refs", "normalized_name"]]
    print(f"{len(clusters)} station clusters -> {config.STOP_CLUSTERS_PATH}")

    todo = [
        c for c in clusters.itertuples(index=False)
        if args.refetch or not (config.STOP_EVENTS_DIR / f"{c.cluster_id}.parquet").exists()
    ]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(clusters) - len(todo)} clusters already fetched, {len(todo)} to fetch.")

    for cluster in tqdm(todo, desc="Fetching stop events"):
        requests_before = client.request_count
        started = datetime.now(timezone.utc)
        try:
            events = fetch_cluster(client, cluster.cluster_id, list(cluster.cluster_refs))
        except AuthAccessDeniedError as e:
            print(f"\nAccess denied: {e}. Stopping; run again to resume.")
            log.error("access denied: %s", e)
            sys.exit(1)
        except OJPRequestError as e:
            log.error("cluster %s (%s) failed: %s", cluster.cluster_id, cluster.normalized_name, e)
            append_fetch_log(
                {
                    "cluster_id": cluster.cluster_id,
                    "name": cluster.normalized_name,
                    "status": "API_ERROR",
                    "n_arrivals": 0,
                    "n_departures": 0,
                    "n_requests": client.request_count - requests_before,
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            continue  # no file written -> retried on the next run

        write_events(cluster.cluster_id, events)
        n_arr = sum(e["event_type"] == "arrival" for e in events)
        n_dep = len(events) - n_arr
        status = "OK" if n_arr and n_dep else "NO SERVICE"
        log.info(
            "cluster %s (%s): %d arrivals, %d departures, %d requests, %.1fs",
            cluster.cluster_id, cluster.normalized_name, n_arr, n_dep,
            client.request_count - requests_before,
            (datetime.now(timezone.utc) - started).total_seconds(),
        )
        append_fetch_log(
            {
                "cluster_id": cluster.cluster_id,
                "name": cluster.normalized_name,
                "status": status,
                "n_arrivals": n_arr,
                "n_departures": n_dep,
                "n_requests": client.request_count - requests_before,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    print(f"Done. {client.request_count} API requests in this run.")


if __name__ == "__main__":
    main()
