"""Resolve stops into station clusters.

Same idea as ``get_station_cluster_refs`` in CalculateBufferTimes: all OJP places whose
normalized name equals the stop's normalized name belong to one cluster (e.g. "Bern" and
"Bern, Bahnhof"). In addition, all references are mapped to canonical stop-place SLOIDs so
that the same physical stop is never queried twice under a UIC number and a SLOID.
"""
import hashlib
import json
import re

from .refs import to_stop_place_ref


def normalize_station_name(name):
    """Normalize common station naming variants to a shared base name.

    Copied from CalculateBufferTimes/scripts/helpers/ojp_transfer_windows.py so both
    pipelines cluster stations identically.
    """
    value = str(name).strip()
    value = re.sub(r"\s*\([^)]*\)?\)*$", "", value)
    value = re.sub(r"\s*,\s*Bahnhof(?:\s+[\wÀ-ÿ./-]+)*$", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+Bahnhof(?:\s+[\wÀ-ÿ./-]+)*$", "", value, flags=re.IGNORECASE)
    return value.strip()


def cluster_id_for(refs):
    """Stable short id for a set of canonical refs."""
    key = ",".join(sorted(refs))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


class NameLookupCache:
    """Persistent cache: normalized name -> list of canonical stop-place refs."""

    def __init__(self, path):
        self.path = path
        self.data = {}
        self.dirty = 0
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    def __contains__(self, key):
        return key in self.data

    def get(self, key):
        return self.data.get(key)

    def set(self, key, refs):
        self.data[key] = refs
        self.dirty += 1

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)
        self.dirty = 0


def load_ref_coordinates(stops_gdf):
    """{canonical stop-place ref: (x, y)} from the stop GeoPackage (LV95)."""
    return {
        to_stop_place_ref(str(nummer)): (point.x, point.y)
        for nummer, point in zip(stops_gdf["Nummer"], stops_gdf.geometry)
    }


def refs_near_stop(own_ref, stop_xy, refs, ref_coords, max_distance_m):
    """Keep the stop's own ref plus refs within ``max_distance_m`` of the stop.

    Name matching alone over-clusters: "Biel (Goms)" and "Biel/Bienne" both normalize
    towards "Biel". Refs without known coordinates are dropped.
    """
    kept = {own_ref}
    x, y = stop_xy
    for ref in refs:
        xy = ref_coords.get(ref)
        if xy is not None and ((xy[0] - x) ** 2 + (xy[1] - y) ** 2) ** 0.5 <= max_distance_m:
            kept.add(ref)
    return sorted(kept)


def merge_overlapping(groups):
    """Union-find over ``{key: refs}``: groups sharing a ref end up together.

    Returns {key: (merged_id, merged_refs)}.
    """
    parent = {key: key for key in groups}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    first_owner = {}
    for key, refs in groups.items():
        for ref in refs:
            if ref in first_owner:
                parent[find(key)] = find(first_owner[ref])
            else:
                first_owner[ref] = key

    members = {}
    for key in groups:
        members.setdefault(find(key), []).append(key)

    result = {}
    for keys in members.values():
        refs = sorted({ref for key in keys for ref in groups[key]})
        merged_id = cluster_id_for(refs)
        for key in keys:
            result[key] = (merged_id, refs)
    return result


def lookup_refs_by_name(client, normalized_name, number_of_results):
    """Return canonical refs of all OJP places whose normalized name matches."""
    places = client.search_places(normalized_name, number_of_results=number_of_results)
    refs = set()
    for place in places:
        if normalize_station_name(place.get("name") or "") != normalized_name:
            continue
        for key in ("stop_place_ref", "stop_point_ref"):
            ref = to_stop_place_ref(place.get(key))
            if ref:
                refs.add(ref)
    return sorted(refs)
