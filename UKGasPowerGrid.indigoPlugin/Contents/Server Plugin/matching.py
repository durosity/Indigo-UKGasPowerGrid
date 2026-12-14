"""
Decides which incidents matter to a monitor device, and in what way.

Kept free of any Indigo imports so it can be unit-tested against saved feed
payloads on any machine (see tests/ in the repo).

An incident matches a device if any of its postcodes is one the device
watches (home postcode plus any extras), or any affected point lies within
the device's radius of home.

A match "counts" (turns the device on, fires triggers) if it hits a watched
postcode, falls in the home's distribution substation area, is a
high-voltage fault fed from the same upstream site, or is a high-voltage /
large-area fault within the radius. Substation areas come from the
operator's network model (optional; see npg_network.py).
Low-voltage faults found only by radius are "nearby": they can't reach the
home's supply, so they're reported for information only.
"""

import math

from providers import is_high_voltage
from dataclasses import dataclass, field
from typing import List, Optional, Set

# Match states, in priority order (lowest number shown first)
OFF = "off"                         # unplanned power cut, still off
PLANNED_OFF = "plannedOff"          # planned work, power off now
PLANNED_UPCOMING = "plannedUpcoming"
RESTORED = "restored"               # still in the feed but back on
_PRIORITY = {OFF: 0, PLANNED_OFF: 1, PLANNED_UPCOMING: 2, RESTORED: 3}


def haversine_km(lat1, lng1, lat2, lng2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


@dataclass
class Watch:
    home_postcode: str                  # normalised
    home_lat: Optional[float]
    home_lng: Optional[float]
    radius_km: float
    extra_postcodes: Set[str] = field(default_factory=set)   # normalised
    home_area: Optional[dict] = None    # {"substation", "spid", "upstream"} or None
    areas: dict = field(default_factory=dict)   # incident ref -> area dict / None

    @property
    def postcodes(self):
        return {self.home_postcode} | self.extra_postcodes


@dataclass
class Match:
    incident: object
    state: str
    matched_postcodes: List[str]        # watched postcodes named in the incident
    nearest_km: Optional[float]
    matched_by: str                     # home / postcode / substation / upstreamHV / radiusHV / nearby
    counts: bool = True                 # False for nearby low-voltage faults


def _area_match(inc, watch):
    """"substation" if the incident is in the home's substation area,
    "upstreamHV" for a high-voltage fault fed from the same upstream site."""
    home = watch.home_area
    area = watch.areas.get(inc.reference)
    if not home or not area:
        return None
    if home.get("spid") and area.get("spid") == home["spid"]:
        return "substation"
    if home.get("upstream") and area.get("upstream") == home["upstream"] and is_high_voltage(inc):
        return "upstreamHV"
    return None


def match_incidents(incidents, watch, now):
    """Return Match objects for incidents relevant to `watch`, best first."""
    have_home = watch.home_lat is not None and watch.home_lng is not None
    results = []
    for inc in incidents:
        hit_points, named = [], []
        nearest = None
        for p in inc.points:
            dist = None
            if have_home and p.lat is not None and p.lng is not None:
                dist = haversine_km(watch.home_lat, watch.home_lng, p.lat, p.lng)
                nearest = dist if nearest is None else min(nearest, dist)
            if p.postcode in watch.postcodes:
                hit_points.append(p)
                if p.postcode not in named:
                    named.append(p.postcode)
            elif dist is not None and dist <= watch.radius_km:
                hit_points.append(p)
        area_by = _area_match(inc, watch)
        if not hit_points and not area_by:
            continue
        if area_by and not hit_points:
            hit_points = list(inc.points)

        if watch.home_postcode in named:
            by = "home"
        elif named:
            by = "postcode"
        elif area_by:
            by = area_by
        elif is_high_voltage(inc):
            by = "radiusHV"
        else:
            by = "nearby"

        if any(p.affected for p in hit_points):
            state = PLANNED_OFF if inc.planned else OFF
        elif inc.planned and inc.logged and inc.logged > now:
            state = PLANNED_UPCOMING
        else:
            state = RESTORED

        results.append(Match(inc, state, named, nearest, by, counts=(by != "nearby")))

    results.sort(key=lambda m: (0 if m.counts else 1,
                                _PRIORITY[m.state],
                                {"home": 0, "postcode": 1, "substation": 2}.get(m.matched_by, 3),
                                m.nearest_km if m.nearest_km is not None else 1e9))
    return results
