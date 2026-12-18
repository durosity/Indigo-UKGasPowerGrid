"""
Place-name lookup for gas works locations, using OpenStreetMap's Nominatim.

Nominatim's usage policy: at most 1 request a second, a real User-Agent, and
cache results. Results are cached in memory and (by the plugin) in its prefs,
so each place is looked up once. Data (c) OpenStreetMap contributors, ODbL.

Lookups are limited to Northern Gas Networks' region so "Station Road" or
"Norton" resolve to the right place.
"""

import re
import time

NOMINATIM = "https://nominatim.openstreetmap.org/search"
NGN_VIEWBOX = "-3.7,55.95,0.35,53.3"      # lon_min, lat_max, lon_max, lat_min
STREET_TYPES = {"road", "street", "highway", "residential", "tertiary", "secondary", "primary",
                "trunk", "unclassified", "service", "pedestrian", "footway", "house", "building",
                "bus_station", "industrial", "retail", "commercial", "amenity"}


class Geocoder:
    def __init__(self, session, user_agent, cache=None, timeout=20):
        self.session = session
        self.user_agent = user_agent
        self.cache = cache if cache is not None else {}
        self.timeout = timeout
        self._last = 0.0

    def lookup(self, query):
        """Return {"lat", "lng", "precision", "name"} or None. precision is
        "street" for roads/buildings, otherwise "area" (village, town...)."""
        key = query.strip().lower()
        if not key:
            return None
        if key in self.cache:
            return self.cache[key]
        wait = 1.1 - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()
        resp = self.session.get(NOMINATIM, timeout=self.timeout, headers={"User-Agent": self.user_agent},
                                params={"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "gb",
                                        "viewbox": NGN_VIEWBOX, "bounded": 1})
        resp.raise_for_status()
        rows = resp.json()
        result = None
        if rows:
            r = rows[0]
            kind = (r.get("addresstype") or r.get("type") or "").lower()
            result = {"lat": float(r["lat"]), "lng": float(r["lon"]),
                      "precision": "street" if kind in STREET_TYPES or r.get("category") in ("highway", "building") else "area",
                      "name": r.get("display_name", "")[:120]}
        self.cache[key] = result
        return result

    def lookup_outcode(self, outcode):
        """Centre of a postcode district such as YO16, via postcodes.io."""
        key = "outcode:" + outcode.upper()
        if key in self.cache:
            return self.cache[key]
        resp = self.session.get(f"https://api.postcodes.io/outcodes/{outcode.upper()}", timeout=self.timeout)
        result = None
        if resp.status_code == 200:
            r = resp.json().get("result") or {}
            if r.get("latitude") is not None:
                result = {"lat": r["latitude"], "lng": r["longitude"], "precision": "area",
                          "name": f"{outcode.upper()} postcode district"}
        self.cache[key] = result
        return result

    def lookup_place(self, location):
        """Try progressively simpler versions of a free-text place until one is found."""
        key = "place:" + location.strip().lower()
        if key in self.cache:
            return self.cache[key]
        result = None
        for cand in candidates(location):
            result = self.lookup(cand)
            if result:
                break
        if not result:
            m = OUTCODE.search(location.upper())
            if m:
                result = self.lookup_outcode(m.group(1))
        self.cache[key] = result
        return result


OUTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\b(?:\s*\d)?")


def candidates(location):
    """'Emergency Gas Work, Durham Road, Sedgefield' -> 'Durham Road, Sedgefield',
    'Sedgefield'; 'X and Y, Town' -> 'X, Town'; drops brackets, 'the', 'outside',
    road numbers and direction words."""
    s = re.sub(r"\([^)]*\)", " ", location)
    s = re.sub(r"\b(the|outside|near|westbound|eastbound|northbound|southbound|junction of)\b", " ", s, flags=re.I)
    parts = [p.strip(" .-") for p in s.split(",") if p.strip(" .-")]
    parts = [p for p in parts if not re.search(r"\b(gas|work|works|repair|emergency|upgrade)\b", p, re.I)]
    if parts:
        parts[0] = re.split(r"\s+and\s+", parts[0], maxsplit=1)[0]
    out = []
    for i in range(len(parts)):
        cand = ", ".join(parts[i:])
        cand = re.sub(r"\s+", " ", cand).strip()
        if cand and cand not in out:
            out.append(cand)
        no_roadnum = re.sub(r"\b[ABM]\d{1,4}\b", " ", cand)
        no_roadnum = re.sub(r"\s+", " ", no_roadnum).strip(" ,")
        if no_roadnum and no_roadnum not in out:
            out.append(no_roadnum)
    return out
