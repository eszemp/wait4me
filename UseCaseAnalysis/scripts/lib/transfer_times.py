"""Minimum transfer times from the GTFS transfers.txt.

Uses transfer_type = 2 rows without route/trip restriction:
- ``from_stop == to_stop``: the station default (e.g. Bern 360 s, Zürich HB 420 s)
- ``from_stop != to_stop``: walking time between two stop places of one cluster
  (e.g. train station -> "Bahnhof" bus stop)

Platform-level ids (``8507000:0:5``) are mapped to their stop place; if a pair has a
stop-place-level row it wins, otherwise the maximum over its platform rows is used.

Route-/trip-specific rows (types 1 and 4, and type 2 rows with trip ids) reference GTFS
trip ids that cannot be matched to OJP JourneyRefs without the GTFS trips file, so they
are not used.
"""
import pandas as pd

from .refs import to_stop_place_ref


def load_transfer_rules(path):
    """Return {(from_place_ref, to_place_ref): seconds}."""
    t = pd.read_csv(
        path,
        dtype=str,
        usecols=[
            "from_stop_id", "to_stop_id", "from_route_id", "to_route_id",
            "from_trip_id", "to_trip_id", "transfer_type", "min_transfer_time",
        ],
    )
    t = t[
        (t["transfer_type"] == "2")
        & t["from_route_id"].isna() & t["to_route_id"].isna()
        & t["from_trip_id"].isna() & t["to_trip_id"].isna()
    ].copy()
    t["seconds"] = pd.to_numeric(t["min_transfer_time"], errors="coerce")
    t = t.dropna(subset=["seconds"])

    t["is_parent_row"] = ~t["from_stop_id"].str.contains(":") & ~t["to_stop_id"].str.contains(":")
    t["from_place"] = t["from_stop_id"].str.split(":").str[0].map(to_stop_place_ref)
    t["to_place"] = t["to_stop_id"].str.split(":").str[0].map(to_stop_place_ref)

    parent = t[t["is_parent_row"]].groupby(["from_place", "to_place"])["seconds"].max()
    platform = t[~t["is_parent_row"]].groupby(["from_place", "to_place"])["seconds"].max()
    rules = parent.combine_first(platform)
    return {key: int(value) for key, value in rules.items()}


def min_transfer_time(rules, from_place, to_place, default_s):
    """Minimum transfer time between two stop places of one cluster."""
    if (from_place, to_place) in rules:
        return rules[(from_place, to_place)]
    if from_place == to_place:
        return rules.get((from_place, from_place), default_s)
    # Different stop places without an explicit rule: the stricter station default.
    return max(
        rules.get((from_place, from_place), default_s),
        rules.get((to_place, to_place), default_s),
    )
