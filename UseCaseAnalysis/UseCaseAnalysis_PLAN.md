# UseCaseAnalysis – Plan

This folder is a planned extension of `CalculateBufferTimes/`. The current pipeline stores one transfer
buffer per arrival: the next departure of *any other line*. This analysis adds three things:

1. **The frequency of the departing service.** It answers "if I miss this one, how long until the next one?"
2. **Several connections per arrival.** For each arrival it looks at every departing service you could reasonably transfer to, not only the earliest one.
3. **Vulnerability metrics.** These separate low-buffer transfers that don't matter (a tram every 7 min) from low-buffer transfers that seriously inconvenience passengers (an hourly bus, the last train of the night).

`CalculateBufferTimes/` stays untouched. The existing `station_buffers` table and the backend keep
working. This folder writes its own outputs.

---

## 0. Implementation status (2026-11-10)

All steps are implemented and have been run for all of Switzerland (2026-11-12: 27,734 stations,
2.5M arrivals, 4.7M `all_services` transfer pairs; see `UseCaseAnalysis_README.md`).
The implementation differs from the plan below in these places, based on what the data showed:

- **Line key = mode + `PublishedServiceName`**, not `siri:LineRef`. LineRef carries a route-variant
  suffix (`ojp:91035:A` / `:B` for the same IR35), which split one service into several and inflated
  headways.
- **Refs are canonicalized to stop-place SLOIDs.** OJP returns `ch:1:sloid:7000:5:10` (quay) or
  `ch:1:sloid:8207_gen`, while the GeoPackage uses UIC `8507000`. Everything is mapped to
  `ch:1:sloid:<n>`. This also stops the current pipeline's double queries (UIC + SLOID of the same station).
- **Filter for `all_services` pairs:** the "buffer ≤ factor × headway" rule turned out to be always
  true, because a first feasible departure always waits less than one headway. It was replaced by
  `LAST_FEEDER_ONLY`: a pair is kept only if the *next* arrival of the same incoming line from the
  same previous stop would miss the departure. Passengers from that direction then have no later
  option, so they would really plan this connection. There is also a cap of `MAX_PLANNED_WAIT_MIN = 45`.
- **Return trips** (departure's next stop = arrival's previous stop) and **staying seated** (the
  service the arriving vehicle continues as) are excluded in both modes.
- **Route-specific minimum transfer times** are not used. Those rows in `transfers.txt` reference
  GTFS trip ids that cannot be matched to OJP journeys. Stop-pair rows (e.g. train station → "Bahnhof"
  bus stop) *are* used, in addition to station defaults.
- **Analysis window in local time** (03:00–03:00) plus a 4 h departure lookahead, so a missed late
  connection gets a real penalty (until the first train next morning).
- **Station clusters are rebuilt in step 02** (found in the full run): matching by name alone
  merged unrelated places ("Biel (Goms)" got Biel/Bienne's trains, 80 km away), and clusters
  overlapped ("Aarau" ⊂ "Aarau, Bahnhof Süd"), so trains were counted twice. Step 02 now keeps
  name-matched refs only within 500 m and merges overlapping clusters (union-find). The same two
  issues exist in `CalculateBufferTimes` (name-based `get_station_cluster_refs`, one cluster per stop).
- `config.py` lives in `scripts/`. No separate `checkpoint.py` is needed (an existing Parquet file = done).
- Step 04 writes `transfer_metrics` plus a view `transfer_pairs_enriched`, so it can be re-run
  without altering `transfer_pairs`. It also adds `is_vulnerable_same_line` for comparison.

---

## 1. Folder structure

```text
UseCaseAnalysis/
  |- UseCaseAnalysis_PLAN.md          (this file)
  |- UseCaseAnalysis_README.md        (setup + how to run, written once implemented)
  |- requirements.txt                 (CalculateBufferTimes reqs + duckdb, pyarrow)
  |- config.py                        (analysis window, thresholds, paths, station filter)
  |- data/
  |   |- input/                       (stop GeoPackage + transfers.txt, or symlinks to CalculateBufferTimes/data)
  |   |- raw/
  |   |   |- stop_events/             (one Parquet file per station cluster, written by 01)
  |   |   `- clusters.parquet         (station cluster -> member stop refs)
  |   |- analysis.duckdb              (central analytical store, built by 02-04)
  |   `- output/
  |       |- station_metrics.gpkg     (station-level metrics with geometry, for QGIS/maps)
  |       |- transfer_pairs.parquet   (export of the full pair table)
  |       `- figures/                 (plots from the notebooks)
  |- scripts/
  |   |- 01_fetch_stop_events.py
  |   |- 02_build_services_and_headways.py
  |   |- 03_match_transfers.py
  |   |- 04_compute_vulnerability.py
  |   |- 05_export_results.py
  |   `- lib/
  |       |- ojp_client.py            (extended StopEvent parser, see §3.1)
  |       |- station_clusters.py      (cluster resolution, reused logic from CalculateBufferTimes)
  |       |- transfer_times.py        (min transfer time lookup incl. route-specific rows)
  |       |- checkpoint.py            (resume support for 01)
  |       `- db.py                    (DuckDB connection + schema creation)
  `- notebooks/
      |- 01_validation_spot_checks.ipynb
      `- 02_vulnerability_analysis.ipynb
```

Each script reads from `analysis.duckdb` or the raw files and writes to them. So any step can be
re-run alone, for example to try new thresholds without calling the OJP API again.

---

## 2. Choice of data structures

| Data | Format | Why |
|---|---|---|
| Raw stop events | **Parquet**, one file per cluster | Fetching is slow (hours) and needs to be resumable. Writing one file per cluster makes checkpointing trivial (a file exists, so the cluster is done). The files are columnar and compressed. |
| Services, headways, transfer pairs, metrics | **DuckDB** (`analysis.duckdb`) | Steps 03/04 join every arrival with every service, which is millions of rows at the hubs. DuckDB does this in SQL without loading it all into pandas, has `ASOF JOIN` (exactly "first departure at or after time t"), and reads Parquet directly. |
| Station-level results | **GeoPackage** (+ optional PostGIS) | Needs geometry for maps. GeoPackage matches what the existing pipeline uses, and PostGIS is optional for the web app. |

---

## 3. Scripts

### 3.0 `config.py`

```python
START_TIME = datetime(2026, 12, 9, 0, 0)     # same convention as CalculateBufferTimes (UTC)
END_TIME   = datetime(2026, 12, 10, 3, 0)
LOCAL_TZ   = "Europe/Zurich"                 # for hour-of-day reporting only

STATION_FILTER = None                        # e.g. list of Nummer, or a canton, for test runs

# transfer matching (phase 2)
MAX_PLANNED_WAIT_MIN   = 30                  # ignore connections with longer planned buffer...
MAX_WAIT_HEADWAY_FACTOR = 1.0                # ...or longer than this x the service headway
EXCLUDE_RETURN_TRIPS   = True                # departure's next stop == arrival's previous stop

# vulnerability
LOW_BUFFER_MIN     = 3                       # matches <1m / 1-3m histogram bins
HIGH_PENALTY_MIN   = 30
DELAY_SCENARIOS_MIN = [2, 5, 10]
BUFFER_BINS_MIN    = [0, 1, 3, 5, 10, 20, inf]
HEADWAY_BINS_MIN   = [0, 10, 30, 60, inf]    # + "last_of_day" category
ONWARD_CALLS_KEPT  = 10                      # onward stops stored per departure
```

### 3.1 `01_fetch_stop_events.py`: collect raw data (the only step that calls the API)

**Input:** stop GeoPackage, OJP token (`.env`).
**Output:** `data/raw/clusters.parquet`, `data/raw/stop_events/cluster=<id>.parquet`.

1. Load the stops and resolve station clusters, using the same logic as
   `get_station_cluster_refs` in `CalculateBufferTimes`. Give each cluster a stable `cluster_id`
   (sorted ref tuple → hash) and write `clusters.parquet` (`cluster_id, Nummer, Name, member_refs, geometry`).
   Each cluster is fetched only once, no matter how many stop rows map to it.
2. For each cluster that has no Parquet file yet, page through arrivals and departures over the
   analysis window, as `get_all_for_day` does now (retry logic, rate limit, 429/403 handling).
3. **Extended parser** in `lib/ojp_client.py`. The request already sets `IncludeOnwardCalls`.
   We additionally set `IncludePreviousCalls` and parse:

   | column | source |
   |---|---|
   | `event_type` | arrival / departure |
   | `queried_ref`, `stop_point_ref`, `planned_quay` | ThisCall |
   | `journey_ref`, `operating_day_ref` | `JourneyRef`, `OperatingDayRef` (unique trip id) |
   | `line_ref`, `line_name`, `mode` | `siri:LineRef`, `PublishedServiceName`, `Mode/PtMode` |
   | `destination`, `origin` | `DestinationText`, `OriginText` |
   | `timetabled_time` | `ServiceArrival` / `ServiceDeparture` `TimetabledTime` (UTC) |
   | `prev_stop_ref` | last `PreviousCall` (arrivals) |
   | `onward_calls` | list of `(seq, stop_ref, stop_name, timetabled_arrival)`, first `ONWARD_CALLS_KEPT` |

4. Remove duplicates by `(journey_ref, operating_day_ref, event_type)`, not by `(time, line, destination)`
   as now. This is more reliable when the same trip shows up under several refs of the cluster.
5. Write the Parquet file. Its existence is the checkpoint, so there is no separate JSON
   checkpoint or partial GeoPackage. A small log file records `NO SERVICE` clusters and API errors.

### 3.2 `02_build_services_and_headways.py`: departing services and their frequency

**Input:** raw Parquet. **Output (DuckDB tables):** `arrivals`, `departures`, `onward_calls`, `services`.

1. Load all Parquet files into `arrivals` / `departures`, and split `onward_calls` into its own
   long table (`journey_ref, operating_day_ref, seq, stop_ref, timetabled_arrival`).
2. **Service key** for each departure: `(cluster_id, line_ref or line_name, direction_key)`.
   - `direction_key` = the **first onward stop** (`next_stop_ref`). This groups short runs together
     ("S3 → Baar" and "S3 → Zug" both have the same next stop) and correctly separates the two
     directions of a line. If there are no onward calls (terminus departures are fine, they have them), fall back to `destination`.
   - Edge case: circular lines. The next stop still tells the directions apart, so no special handling is needed.
3. **Headway per departure** (window function over each service key, ordered by time):
   - `next_same_service_dep = LEAD(time)`
   - `headway_after = next_same_service_dep - time` (the **miss penalty** for the plain case)
   - `last_of_day = next_same_service_dep IS NULL`. This is kept as a flag, not capped, because these are the worst cases.
4. `services` table, one row per service key: departures per hour (in local time), median and
   max headway, first and last departure, mode.

### 3.3 `03_match_transfers.py`: transfer pairs

**Input:** `arrivals`, `departures`, min transfer times. **Output:** `transfer_pairs`.

The minimum transfer time comes from `lib/transfer_times.py`. It extends today's lookup:
it first uses **route-specific rows** of `transfers.txt` (`from_route_id`/`to_route_id`, which are
currently ignored), then the station default (`from_stop_id == to_stop_id`), then 2 min.

Two modes write to the same table, with a column `match_mode`:

- **`earliest`** (phase 1, reproduces today's logic for comparison): for each arrival, the
  first departure with `dep >= arr + mtt` on a different trip. The rule changes from "different line name"
  to **"different `journey_ref`"**, so staying on a train that continues through is excluded, and
  transfers between two different "IR" trains are no longer lost.
- **`all_services`** (phase 2, optional step 4): for each arrival × each departing service key at the
  cluster, the **first feasible departure of that service**. This is implemented as a DuckDB
  `ASOF JOIN … ON service_key = … AND dep_time >= arr_time + mtt`. Pairs are kept only if:
  - `buffer <= MAX_PLANNED_WAIT_MIN` **and** `buffer <= MAX_WAIT_HEADWAY_FACTOR × headway_before`.
    This means a passenger would actually plan this connection rather than take an earlier
    departure of the same service.
  - The departure is not the same trip as the arrival.
  - With `EXCLUDE_RETURN_TRIPS`: the departure's `next_stop_ref` ≠ the arrival's `prev_stop_ref`
    (nobody transfers back to where they came from).

`transfer_pairs` columns: `cluster_id, match_mode, arr_journey_ref, arr_line, arr_time, arr_prev_stop,
dep_journey_ref, dep_line, dep_service_key, dep_next_stop, dep_time, mtt_s, buffer_s,
headway_after_s, last_of_day`.

Expected size: Zürich HB has roughly 3–4k arrivals × ~150 service keys, which the filters cut down to
roughly 50–150k pairs. Across Switzerland this comes to tens of millions of rows. DuckDB handles that.
A cluster-by-cluster loop is the fallback if memory becomes a problem.

### 3.4 `04_compute_vulnerability.py`: metrics

**Input:** `transfer_pairs`, `departures`, `onward_calls`. **Output:** new columns on `transfer_pairs`, plus
tables `station_metrics`, `station_metrics_hourly`, `service_metrics`.

**Per transfer pair**

| metric | definition |
|---|---|
| `miss_penalty_s` | `headway_after` (extra wait if the connection is missed by a small delay) |
| `extra_wait_dX_s` for X in `DELAY_SCENARIOS_MIN` | arrival delayed by X min → first departure of the **same service** with `dep >= arr + X + mtt` (ASOF join) minus planned `dep`. This is 0 if `X <= buffer`. It handles large delays that skip several departures. NULL if no further departure exists (counted as last-of-day). |
| `alt_penalty_s` | **alternative-aware penalty**: the first later departure of **any** service that also calls at the missed departure's next stop, measured as the **arrival time at that next stop** compared with the planned one (from `onward_calls`). This corrects the overestimate when another line serves the same corridor (e.g. missed IC, but an IR reaches the same next stop 10 min later). |
| `is_low_buffer` | `buffer < LOW_BUFFER_MIN` |
| `is_vulnerable` | `is_low_buffer AND (alt_penalty >= HIGH_PENALTY_MIN OR last_of_day)` |
| `buffer_bin`, `headway_bin` | binned as in config |

Both penalty variants are kept so they can be compared. `alt_penalty` is the main one, because it is closer to what a passenger actually experiences.

**Per station (`station_metrics`)**, computed separately for `match_mode = earliest` and `all_services`:

- `n_transfers`, `n_low_buffer`, `n_vulnerable`, `n_last_of_day_low_buffer`
- **`vulnerable_share = n_vulnerable / n_low_buffer`**: of the tight transfers, how many really hurt.
- **`expected_extra_wait_dX_min`**: average extra minutes per transfer if all arrivals were X min late.
  A single number that is easy to rank and put on a map.
- `p90_alt_penalty_min` among low-buffer transfers
- Counts for each cell of the **buffer bin × headway bin** matrix (e.g. `b<1m_h30-60`), in the same
  style as the existing histogram columns.
- `rush_hour_vulnerable_share` (7–9, 16–18 local time)

**`station_metrics_hourly`**: the same main metrics per local hour, for time-of-day profiles.

**`service_metrics`**: per incoming line at a station, its share of vulnerable outgoing connections.
This prepares for passing per-line penalties to the backend's delay rating later.

### 3.5 `05_export_results.py`

- `station_metrics` + cluster geometry → `data/output/station_metrics.gpkg` (layer `station_metrics`, EPSG:2056 and 4326).
- `transfer_pairs` → `data/output/transfer_pairs.parquet`.
- Optional `--postgis`: write `uca_station_metrics` (with geometry) and `uca_transfer_pairs` into the
  existing DB, using the same `.env` keys as `03_write_geojson_to_postgis_db.py`. These are **new tables**, so
  `station_buffers` is not changed.

### 3.6 Notebooks

- **`01_validation_spot_checks.ipynb`**: for Zürich HB, Bern, and one rural stop with hourly service (e.g. a
  PostAuto stop): check that service keys and directions look right, headways match the published
  timetable, last-of-day flags are set at the right departures, and `earliest` mode matches
  `CalculateBufferTimes` output for the same stop (differences should be explained by the
  journey-ref rule).
- **`02_vulnerability_analysis.ipynb`**: distributions, buffer × headway heatmaps, maps of
  `vulnerable_share` and `expected_extra_wait_d5`, `earliest` vs `all_services` comparison, ranking
  of the most vulnerable stations, sensitivity to `LOW_BUFFER_MIN` / `HIGH_PENALTY_MIN`.

---

## 4. Known limitations / open questions

- **No passenger numbers**: every transfer pair counts equally. A possible proxy weight is by mode
  (train > bus) or by how many services a station has. Weighting is left out of v1 on purpose.
- **Timetabled data only**: delays are simulated with fixed scenarios, not with real delay distributions.
  Later, `extra_wait_dX` could be weighted with an empirical delay distribution per line.
- **One reference day**: same as the existing pipeline. Weekend frequencies (often lower, so more
  vulnerable) would need a second run with a Saturday/Sunday window.
- **Next stop as the "destination"**: the alternative-aware penalty assumes the passenger is travelling
  at least as far as the next stop. Longer journeys with express services could still be overestimated or
  underestimated. A refinement is to use the furthest common stop among the first N onward calls.
- **API runtime**: step 01 makes about twice as many requests per cluster as now (arrivals and departures with
  previous and onward calls). `STATION_FILTER` allows test runs on a canton or a list of hubs first.

---

## 5. Implementation order

1. `config.py`, `lib/ojp_client.py` (extended parser), `lib/db.py`, `01_fetch_stop_events.py`. Test run on ~10 stations.
2. `02_build_services_and_headways.py` + validation notebook, to check service keys and headways.
3. `03_match_transfers.py` in `earliest` mode, then compare with `CalculateBufferTimes` output.
4. `04_compute_vulnerability.py` (miss_penalty, extra_wait_dX, station metrics).
5. `03` in `all_services` mode + `alt_penalty`.
6. `05_export_results.py`, analysis notebook, README.
7. Full Switzerland run.
