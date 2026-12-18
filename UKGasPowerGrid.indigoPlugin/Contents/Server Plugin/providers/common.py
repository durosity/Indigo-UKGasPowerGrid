"""Helpers shared by the provider modules."""

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .base import AffectedPoint, normalise_postcode

UK = ZoneInfo("Europe/London")
_PC_SPLIT = re.compile(r"[;,|\n]+")
FULL_PC = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?\d[A-Z]{2}$")


def parse_dt(value):
    """ISO date/time to an aware datetime. Times with no zone are UK local time,
    which is what these feeds mean. Blank / 'None' / year-1 placeholders -> None."""
    if value in (None, "", "None", "null"):
        return None
    text = str(value).strip().replace("Z", "+00:00")
    if text.startswith("0001-"):
        return None
    m = re.match(r"^(.*?\.\d{1,6})\d*(.*)$", text)      # trim >6 fractional digits
    if m:
        text = m.group(1) + m.group(2)
    if re.search(r"[+-]\d{4}$", text):                  # +0000 -> +00:00
        text = text[:-2] + ":" + text[-2:]
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=UK) if dt.tzinfo is None else dt


def to_int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def to_bool(value):
    return str(value).strip().lower() in ("true", "1", "yes", "y", "t")


def postcodes(value):
    """'PL22 0LE, PL22 0LF' / 'HP27DL;HP27DX' / ['BH21 2PA', ...] -> normalised list.
    Partial postcodes (sectors such as 'BN8 6') are kept: they still match by radius."""
    if value in (None, "", "None"):
        return []
    items = value if isinstance(value, (list, tuple)) else _PC_SPLIT.split(str(value).strip("[]"))
    out = []
    for item in items:
        pc = normalise_postcode(str(item).strip(" '\"\\[]"))
        if pc and pc not in out:
            out.append(pc)
    return out


def points(pcs, lat, lng, affected):
    """One AffectedPoint per postcode, all at the incident's location (feeds give
    one map point per incident). With no postcodes, a single unnamed point."""
    if not pcs:
        return [AffectedPoint("", lat, lng, affected)]
    return [AffectedPoint(pc, lat, lng, affected) for pc in pcs]


def geopoint(value):
    """Opendatasoft geo_point_2d: {'lat','lon'} dict (or its string form)."""
    if isinstance(value, dict):
        return to_float(value.get("lat")), to_float(value.get("lon"))
    if isinstance(value, str):
        lat = re.search(r"'?lat'?\s*:\s*(-?[\d.]+)", value)
        lon = re.search(r"'?lon'?\s*:\s*(-?[\d.]+)", value)
        if lat and lon:
            return float(lat.group(1)), float(lon.group(1))
    return None, None


def shape_polygons(shape):
    """Opendatasoft geo_shape (GeoJSON Feature or geometry; Polygon or
    MultiPolygon) -> list of polygons, each a list of rings of (lng, lat)."""
    if not isinstance(shape, dict):
        return []
    geom = shape.get("geometry") if shape.get("type") == "Feature" else shape
    if not isinstance(geom, dict):
        return []
    coords = geom.get("coordinates") or []
    try:
        if geom.get("type") == "Polygon":
            polys = [coords]
        elif geom.get("type") == "MultiPolygon":
            polys = coords
        else:
            return []
        return [[[(float(x), float(y)) for x, y, *_ in ring] for ring in poly] for poly in polys]
    except (TypeError, ValueError):
        return []


def now():
    return datetime.now(timezone.utc)
