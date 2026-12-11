"""Central configuration for the UseCaseAnalysis pipeline.

All times are defined in local Swiss time and converted to UTC for the OJP API.
"""
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# --------------------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
DATA_DIR = ROOT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
STOP_EVENTS_DIR = RAW_DIR / "stop_events"
LOG_DIR = ROOT_DIR / "logs"
ENV_FILE = ROOT_DIR / ".env"

# Inputs are read from CalculateBufferTimes so both pipelines use the same source data.
INPUT_STOPS_GPKG = (
    ROOT_DIR.parent / "CalculateBufferTimes/data/haltestellen-oev_2056_de.gpkg/HaltestellenOeV.gpkg"
)
INPUT_STOPS_LAYER = "Betriebspunkt"
INPUT_TRANSFERS_TXT = ROOT_DIR.parent / "CalculateBufferTimes/data/transfer-time/transfers.txt"

# Outputs of 01_fetch_stop_events.py
STOP_CLUSTERS_PATH = RAW_DIR / "stop_clusters.parquet"      # GeoParquet: one row per stop
NAME_LOOKUP_CACHE_PATH = RAW_DIR / "name_lookup_cache.json"  # normalized name -> OJP refs
FETCH_LOG_PATH = RAW_DIR / "fetch_log.csv"                   # one row per fetched cluster

# --------------------------------------------------------------------------------------
# Analysis window
# --------------------------------------------------------------------------------------
LOCAL_TZ = ZoneInfo("Europe/Zurich")

# One full service day (03:00 to 03:00 local time) on a weekday before the timetable change.
WINDOW_START = datetime(2026, 12, 9, 3, 0, tzinfo=LOCAL_TZ)
WINDOW_END = datetime(2026, 12, 10, 3, 0, tzinfo=LOCAL_TZ)

# Departures are fetched beyond the window so that missing a late connection gets a real
# penalty (waiting for the first service next morning) instead of an unknown one.
DEPARTURE_LOOKAHEAD = timedelta(hours=4)

# --------------------------------------------------------------------------------------
# Station selection
# --------------------------------------------------------------------------------------
# None = all stops in the GeoPackage. Otherwise a list of stop numbers (Nummer), e.g.
# [8507000, 8503000] for test runs. Can be overridden with --stations on the command line.
STATION_FILTER = None

# A name-matched ref only joins a stop's cluster if it lies within this distance of the stop
# (applied in step 02). Same radius as the backend's stop lookup (get_stop_by_coord).
MAX_CLUSTER_DISTANCE_M = 500

# --------------------------------------------------------------------------------------
# OJP API
# --------------------------------------------------------------------------------------
OJP_ENDPOINT = "https://odpch-api.clients.liip.ch/ojp20-beta"
OJP_REQUESTOR_REF = "Wait4Me"
OJP_RESULTS_PER_REQUEST = 50
OJP_TIMEOUT_S = 60
MAX_RETRIES = 3
RETRY_DELAY_S = 2
RATE_LIMIT_WAIT_S = 30          # wait after HTTP 429
REQUEST_PAUSE_S = 0.02          # pause between consecutive requests
NAME_SEARCH_RESULTS = 25
ONWARD_CALLS_KEPT = 10          # onward stops stored per departure (used for alt_penalty)
NAME_CACHE_SAVE_EVERY = 100

# --------------------------------------------------------------------------------------
# Transfer matching (03_match_transfers.py)
# --------------------------------------------------------------------------------------
DEFAULT_MIN_TRANSFER_TIME_S = 120

# "earliest" mode (reproduces CalculateBufferTimes): search horizon for the first departure.
EARLIEST_SEARCH_HORIZON_MIN = [60, 300]      # try the short horizon first, then the long one

# "all_services" mode: one pair per arrival x departing service. A pair is kept if
#  - the planned wait (buffer) is at most MAX_PLANNED_WAIT_MIN, and
#  - (LAST_FEEDER_ONLY) the next arrival of the same incoming service (same line, same
#    previous stop) would miss this departure, i.e. passengers from that direction have no
#    later option and would really plan this connection,
MAX_PLANNED_WAIT_MIN = 45
LAST_FEEDER_ONLY = True

# Both modes: ignore departures that go back to the stop the arrival came from.
EXCLUDE_RETURN_TRIPS = True

# --------------------------------------------------------------------------------------
# Vulnerability metrics (04_compute_vulnerability.py)
# --------------------------------------------------------------------------------------
LOW_BUFFER_MIN = 3
HIGH_PENALTY_MIN = 30
DELAY_SCENARIOS_MIN = [2, 5, 10]
BUFFER_BINS_MIN = [0, 1, 3, 5, 10, 20, float("inf")]
HEADWAY_BINS_MIN = [0, 10, 30, 60, float("inf")]
RUSH_HOURS_LOCAL = [7, 8, 16, 17]

# Penalty used in averages when no further departure exists within window + lookahead.
NO_NEXT_SERVICE_PENALTY_MIN = 240

# --------------------------------------------------------------------------------------
# Wait decisions (06_wait_decision_analysis.py)
# --------------------------------------------------------------------------------------
HOLD_MIN = [1, 2, 3, 4, 5]            # hold durations of an outgoing service
FEEDER_DELAYS_MIN = [2, 3, 5]         # arrival delays of the feeder in the wait scenarios
DOWNSTREAM_STOPS = 20                 # onward stations considered, as NO_OF_CONSIDERED_STOPS in the backend
APP_RATING_SMALL_MAX_PCT = 10         # backend MAX_THRESHOLD_SMALL_DELAY_IMPACT
APP_RATING_MEDIUM_MAX_PCT = 40        # backend MAX_THRESHOLD_MEDIUM_DELAY_IMPACT

# Region types of the stations: BFS municipal typology (Gemeindetypologie 2012, 9 types, as of
# the reference day). Each station gets the municipality of its main stop (stops GeoPackage).
MUNICIPAL_TYPOLOGY_URL = "https://www.agvchapp.bfs.admin.ch/api/communes/levels?date=09-12-2026"
MUNICIPAL_TYPOLOGY_CSV = RAW_DIR / "bfs_municipal_levels_2026-12-09.csv"
MUNICIPAL_TYPOLOGY_COLUMN = "GDETYP2020_9"
REGION_CLASSES = {                    # BFS type -> region class used in the figures
    11: "urban", 12: "urban", 13: "urban",
    21: "periurban", 22: "periurban", 23: "periurban",
    31: "rural centre",
    32: "rural", 33: "rural",
}
REGION_ORDER = ["urban", "periurban", "rural centre", "rural"]   # stations abroad: "abroad"
