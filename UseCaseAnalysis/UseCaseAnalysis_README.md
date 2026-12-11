# UseCaseAnalysis

Extends the transfer buffer analysis of `CalculateBufferTimes/` in two ways:

1. **Frequency of the departing service.** For every transfer it records how long a passenger would wait for the next departure of the same line and direction if they missed the connection, and how much later they would reach the next stop using *any* line.
2. **Several connections per arrival.** Besides the "earliest departure of any other trip" (as in `CalculateBufferTimes`), it pairs each arrival with every departing service a passenger from that direction would plan to take.

From this it derives metrics for **how many low-buffer transfers are actually vulnerable**, meaning a short delay would cost passengers a long wait.

`CalculateBufferTimes/` and the `station_buffers` table are not changed. See `UseCaseAnalysis_PLAN.md` for the design and the reasoning behind it.

## Structure

```text
UseCaseAnalysis/
  |- UseCaseAnalysis_README.md
  |- UseCaseAnalysis_PLAN.md
  |- requirements.txt
  |- .env.example
  |- data/
  |   |- raw/                       (gitignored) stop events per cluster, cluster mapping, fetch log
  |   |- analysis.duckdb            (gitignored) all intermediate and result tables
  |   `- output/                    exported results; figures/paper/ = figures of the AGILE paper
  |- logs/                         (gitignored)
  |- notebooks/
  |   |- 01_validation_spot_checks.ipynb
  |   |- 02_vulnerability_analysis.ipynb
  |   |- 03_descriptive_statistics.ipynb   headline statements -> data/output/descriptive_statistics_*.md/.csv
  |   `- 04_results_figures.ipynb          numbers for the results section -> data/output/results_numbers.json
  `- scripts/
      |- config.py                  analysis window, thresholds, paths
      |- 01_fetch_stop_events.py
      |- 02_build_services_and_headways.py
      |- 03_match_transfers.py
      |- 04_compute_vulnerability.py
      |- 05_export_results.py
      |- 06_wait_decision_analysis.py
      |- 07_paper_figures.py       figures of the paper -> data/output/figures/paper/
      `- lib/                       OJP client, ref handling, clustering, transfer times, DuckDB
```

The input data (stop GeoPackage and `transfers.txt`) is read from `CalculateBufferTimes/data/`, so both pipelines always use the same sources.

## Setup

```bash
python -m venv env
source env/bin/activate        # Windows: env\Scripts\activate
pip install -r requirements.txt
```

Copy `.env.example` to `.env` (in `UseCaseAnalysis/`) and set `OJP_ACCESS_TOKEN`. The `DB_*` keys are only needed for `05_export_results.py --postgis`.

## Running

All scripts are run from `scripts/`. Each step reads the output of the previous one, and every step from 02 on can be re-run on its own, e.g. after changing thresholds in `config.py`, without calling the API again.

```bash
cd scripts
python 01_fetch_stop_events.py                 # slow: calls the OJP API
python 02_build_services_and_headways.py
python 03_match_transfers.py
python 04_compute_vulnerability.py
python 05_export_results.py                    # add --postgis to write uca_* tables
python 06_wait_decision_analysis.py            # costs/benefits of holding departures, region types (~1 min)
python 07_paper_figures.py                     # paper figures, prints the numbers for the text
```

`06_wait_decision_analysis.py` evaluates wait decisions for every departure. For holds of 1–5 min it counts the transfers broken at the next 20 stations and reproduces the app's small/medium/large rating (`hold_impact`). For feeder delays of 2/3/5 min it compares the time saved for the waited-for passenger with the time lost downstream (`wait_scenarios.worth_waiting`). The assumptions are listed in its docstring: one passenger per transfer opportunity, no recovery time, only the held trip affected. It also stores a headway-based variant of the downstream loss (`hold_impact.lost_hw_per_stop_min`: a missed connection costs the headway of the missed service, averaged over the downstream stations) and assigns each station a region class (`station_region`: urban / periurban / rural centre / rural) from the BFS municipal typology of its main stop's municipality, downloaded once to `data/raw/`.

**Test runs:** `01_fetch_stop_events.py --stations 8507000,8503000` (stop numbers from the GeoPackage) or `--limit 20`. Fetched clusters are kept and skipped on the next run. A full run simply continues where a test run stopped. `--refetch` forces a new download.

**Runtime of step 01:** the full run (Nov 2026) made 195,000 requests for 28,281 name clusters: about 7 per cluster on average, 180 for Bern. The name lookup alone took 1.5 h, and the fetch about 25 h of active time. Keep the machine plugged in and awake: on Modern Standby laptops the network drops when the screen turns off, and the run pauses. The step is resumable: interrupt it at any time and run it again. Clusters that failed (`API_ERROR` in `fetch_log.csv`) are retried by simply running it again. Steps 02–05 take about 10 minutes for all of Switzerland.

After a timetable change, adjust `WINDOW_START` / `WINDOW_END` in `config.py` (local time, one weekday before the change, as for `CalculateBufferTimes`) and delete `data/raw/stop_events/`.

## What each step does

| Step | Output | Notes |
|---|---|---|
| 01 | `data/raw/stop_clusters.parquet`, `data/raw/stop_events/<cluster>.parquet` | Fetch units: stops with the same normalized name (e.g. "Bern" + "Bern, Bahnhof"). Refs are mapped to canonical SLOIDs so one stop is never queried twice. Fetches arrivals in the window and departures in the window + 4 h lookahead, with previous/onward calls. |
| 02 | tables `clusters`, `ref_map`, `arrivals`, `departures`, `onward_calls`, `services` | **Final stations:** name-matched refs are kept only within `MAX_CLUSTER_DISTANCE_M` (500 m) of the stop ("Biel (Goms)" ≠ "Biel/Bienne"), then stops sharing a ref are merged ("Aarau" + "Aarau, Bahnhof Süd"), so each stop and each train event belongs to exactly one station. Re-clustering uses the stored events, so no refetch is needed. **Service** = line (mode + published name) + next stop. Headway = time to the next departure of the same service. |
| 03 | tables `min_transfer_times`, `transfer_pairs` | `match_mode = 'earliest'`: first feasible departure of another trip. `match_mode = 'all_services'`: first feasible departure of every service, kept if the wait is ≤ 45 min and the next arrival of the same incoming line from the same direction would miss it (`LAST_FEEDER_ONLY`). Both modes skip staying seated and going back the way you came. |
| 04 | `transfer_metrics`, view `transfer_pairs_enriched`, `station_metrics`, `station_metrics_hourly`, `service_metrics` | see below |
| 05 | `data/output/station_metrics.gpkg`, `*.parquet`, optional PostGIS `uca_*` tables | |

### Metrics

Per transfer:

| column | meaning |
|---|---|
| `buffer_s` | slack: departure − arrival − minimum transfer time |
| `miss_penalty_s` | time until the next departure of the same service (line + direction) |
| `alt_penalty_s` | if the connection is missed: how much later the passenger reaches the departure's next stop with the earliest later departure of *any* line calling there |
| `extra_wait_d{2,5,10}_s` | extra wait if the arrival is 2/5/10 min late (0 if the buffer absorbs it) |
| `is_low_buffer` | buffer ≤ `LOW_BUFFER_MIN` (3 min) |
| `is_vulnerable` | low buffer **and** `alt_penalty` ≥ `HIGH_PENALTY_MIN` (30 min) or no alternative |
| `is_vulnerable_same_line` | same, using `miss_penalty` (ignores parallel lines) |

Per station (`station_metrics`, separately for each `match_mode`):

- `vulnerable_share` = vulnerable / low-buffer transfers: **how many tight transfers really hurt**
- `expected_extra_wait_d{X}_min`: average extra wait per transfer if every arrival were X min late
- `n_low_buffer`, `n_vulnerable`, `p90_alt_penalty_low_buffer_min`, `rush_hour_vulnerable_share`
- buffer histogram (`<1m` … `20m+`, same bins as `station_buffers`) and the buffer × headway matrix (`b1-3m_h30-60m`, …)

## Known limitations

- Every transfer counts equally (no passenger numbers).
- Delays are fixed scenarios, not empirical delay distributions.
- One reference weekday. Weekend frequencies would need a second run.
- `alt_penalty` is measured at the departure's *next* stop only, and alternatives are searched in the first 10 onward calls of other departures.
- Route-/trip-specific minimum transfer times in `transfers.txt` reference GTFS trip ids that can't be matched to OJP journeys, so only station- and stop-pair-level times are used.
