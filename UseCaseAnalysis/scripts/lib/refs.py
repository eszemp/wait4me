"""Helpers for normalising Swiss stop references.

The OJP API returns stop references as SLOIDs (``ch:1:sloid:7000:5:10`` = quay 10 of Bern),
while the stop GeoPackage uses UIC numbers (``8507000`` = Bern). For Swiss stops the SLOID
number is the UIC number without the country prefix 85, so both can be mapped to one
canonical stop-place reference (``ch:1:sloid:7000``).
"""

SLOID_PREFIX = "ch:1:sloid:"


def to_stop_place_ref(ref):
    """Map a UIC number, stop-place SLOID or quay SLOID to the canonical stop-place SLOID.

    References that are not Swiss (or not recognised) are returned unchanged.
    """
    if ref is None:
        return None
    value = str(ref).strip()
    if not value:
        return None

    if value.startswith(SLOID_PREFIX):
        parts = value.split(":")
        # Some refs carry a suffix on the stop number, e.g. "ch:1:sloid:8207_gen".
        number = parts[3].split("_")[0] if len(parts) > 3 else ""
        return f"{SLOID_PREFIX}{number}"

    if value.isdigit() and len(value) == 7 and value.startswith("85"):
        return f"{SLOID_PREFIX}{int(value[2:])}"

    return value
