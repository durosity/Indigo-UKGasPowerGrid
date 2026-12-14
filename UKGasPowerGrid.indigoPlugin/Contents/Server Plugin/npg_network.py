"""
Northern Powergrid network model: which distribution substation serves a
point, and which upstream site feeds that substation.

Dataset: "distribution-substation-service-areas" on Northern Powergrid's
open data portal. Its records are hidden from anonymous callers, so this
needs a free portal account's API key (sent as "Authorization: Apikey ...").
Fields (checked Dec 2026): feederss (substation name), source_site_spid,
source_site_eamid, associated_upstream_site, local_authority, geo_shape.

Each lookup is one small query, cached, so a typical poll makes no calls at
all: home is looked up once a day, and each incident once in its lifetime.
"""

import time

AREAS_URL = ("https://northernpowergrid.opendatasoft.com/api/explore/v2.1/"
             "catalog/datasets/distribution-substation-service-areas/records")
HOME_TTL = 24 * 3600
CACHE_MAX = 3000


class NetworkDataError(Exception):
    pass


class NpgNetwork:
    def __init__(self, session, timeout=20):
        self.session = session
        self.timeout = timeout
        self._cache = {}      # (lat5, lng5) -> (time, area or None)

    def area_at(self, lat, lng, api_key, max_age=None):
        """Service area containing the point, as
        {"substation", "spid", "upstream"} or None if the point is outside
        every area. Raises NetworkDataError on auth or network problems."""
        key = (round(lat, 5), round(lng, 5))
        hit = self._cache.get(key)
        if hit and (max_age is None or time.time() - hit[0] < max_age):
            return hit[1]
        if not api_key:
            raise NetworkDataError("no Northern Powergrid API key set")
        where = f"intersects(geo_shape, geom'POINT({lng} {lat})')"
        try:
            resp = self.session.get(AREAS_URL, timeout=self.timeout,
                                    params={"where": where, "limit": 1,
                                            "select": "feederss,source_site_spid,associated_upstream_site"},
                                    headers={"Authorization": f"Apikey {api_key.strip()}"})
        except Exception as exc:
            raise NetworkDataError(f"{exc.__class__.__name__} looking up substation") from exc
        if resp.status_code in (401, 403):
            raise NetworkDataError("Northern Powergrid didn't accept the API key "
                                   f"(HTTP {resp.status_code}); check it in the plugin settings")
        if resp.status_code != 200:
            raise NetworkDataError(f"substation lookup failed (HTTP {resp.status_code})")
        try:
            rows = resp.json().get("results", [])
        except ValueError as exc:
            raise NetworkDataError("substation lookup returned non-JSON") from exc
        area = None
        if rows:
            r = rows[0]
            area = {"substation": (r.get("feederss") or "").title(),
                    "spid": str(r.get("source_site_spid") or ""),
                    "upstream": r.get("associated_upstream_site") or ""}
        if len(self._cache) > CACHE_MAX:
            self._cache.clear()
        self._cache[key] = (time.time(), area)
        return area

    def home_area(self, lat, lng, api_key):
        return self.area_at(lat, lng, api_key, max_age=HOME_TTL)
