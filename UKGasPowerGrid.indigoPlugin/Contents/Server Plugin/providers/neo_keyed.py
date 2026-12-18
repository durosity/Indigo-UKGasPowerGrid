"""
Electricity North West and SP Energy Networks, which publish the industry's
National Energy Outage (NEO) format on Opendatasoft portals that need a free
account's API key.

Only the datasets' field lists could be checked without a key (Dec 2026), so
the value handling here is deliberately tolerant (any of several spellings of
"restored", planned as true/1/yes, postcodes as a list or separated text).
SP Energy Networks confirmed against real records (Dec 2026): status is
"Completed" / "Awaiting", planned 0/1, voltage HV/LV, post_code holds postcode
sectors and districts ("SY21 0;SY22"), geo_shape is a MultiPolygon of the
affected area. Some unplanned "Awaiting" records are days past their ETR and
never closed, so those are treated as stale.

ENW  "sp-enw-live-neop": fault_id, location_latitude/longitude (or
     geo_point_2d), postcode, licence_area, voltagelevel, status, etr,
     confirmedoff, planned, outage_start_date, date_time_of_restoration
SPEN "national-energy-outage-data": fault_id, dno, licence_area, region,
     status, planned, planned_outage_start_date, date_of_reported_fault, etr,
     date_of_restoration, voltage, location_latitude/longitude, post_code
     (it has a "dno" column, so rows for other operators are filtered out)
"""

import re

from .base import Incident, Provider, ProviderError
from datetime import timedelta

from .common import geopoint, now, parse_dt, points, postcodes, shape_polygons, to_bool, to_float, to_int

STALE_AFTER = timedelta(hours=12)   # unplanned and this far past its ETR: an unclosed record

DONE = re.compile(r"complete|restored|closed|resolved|cancel", re.I)


def neo_incident(provider, r):
    ref = r.get("fault_id") or r.get("incident_num") or ""
    status = str(r.get("status") or "")
    restored = parse_dt(r.get("date_time_of_restoration") or r.get("date_of_restoration"))
    if not ref or DONE.search(status) or restored:
        return None
    planned = to_bool(r.get("planned"))
    etr = parse_dt(r.get("etr"))
    if not planned and etr and etr < now() - STALE_AFTER:
        return None
    start = parse_dt(r.get("planned_outage_start_date") or r.get("outage_start_date") or r.get("date_of_reported_fault"))
    affected = (not planned) or start is None or start <= now()
    lat = to_float(r.get("location_latitude"))
    lng = to_float(r.get("location_longitude"))
    if lat is None or lng is None:
        lat, lng = geopoint(r.get("geo_point_2d"))
    voltage = str(r.get("voltage") or r.get("voltagelevel") or "").upper()
    return Incident(
        provider=provider.id, reference=ref,
        nature=("Planned work" if planned else "Unplanned power cut") + (f" ({status})" if status else ""),
        planned=planned, voltage=voltage,
        logged=start, etr=etr,
        customers=to_int(r.get("confirmedoff") or r.get("confirmed_off")),
        points=points(postcodes(r.get("postcode") or r.get("post_code")), lat, lng, affected),
        areas=shape_polygons(r.get("geo_shape")))


class _KeyedNEO(Provider):
    portal = ""
    dataset = ""
    key_pref = ""

    def fetch(self, session, timeout=30, api_key=None):
        if not api_key:
            raise ProviderError(f"{self.name}: needs a free API key (see the plugin settings)")
        url = f"https://{self.portal}.opendatasoft.com/api/explore/v2.1/catalog/datasets/{self.dataset}/exports/json"
        try:
            resp = session.get(url, timeout=timeout, headers={"Authorization": f"Apikey {api_key.strip()}"})
        except Exception as exc:
            raise ProviderError(f"{self.name}: {exc.__class__.__name__}") from exc
        if resp.status_code in (401, 403):
            raise ProviderError(f"{self.name}: API key not accepted (HTTP {resp.status_code}); check it in the plugin settings")
        if resp.status_code != 200:
            raise ProviderError(f"{self.name}: HTTP {resp.status_code}")
        try:
            rows = resp.json()
        except ValueError as exc:
            raise ProviderError(f"{self.name}: response was not JSON") from exc
        return self.parse(rows if isinstance(rows, list) else [])

    def keep(self, row):
        return True

    def parse(self, rows):
        out = []
        for r in rows:
            if not self.keep(r):
                continue
            inc = neo_incident(self, r)
            if inc:
                out.append(inc)
        return out


class ElectricityNorthWest(_KeyedNEO):
    id = "electricityNorthWest"
    name = "Electricity North West"
    region = "Greater Manchester, Lancashire and Cumbria"
    attribution = "Electricity North West (SP Energy Networks) Open Data Portal"
    portal = "electricitynorthwest"
    dataset = "sp-enw-live-neop"
    key_pref = "enwlApiKey"


class SPEnergyNetworks(_KeyedNEO):
    id = "spEnergyNetworks"
    name = "SP Energy Networks"
    region = "Merseyside, Cheshire, North Wales and central and southern Scotland"
    attribution = "SP Energy Networks Open Data Portal"
    portal = "spenergynetworks"
    dataset = "national-energy-outage-data"
    key_pref = "spenApiKey"

    def keep(self, row):
        dno = str(row.get("dno") or "") + " " + str(row.get("licence_area") or "")
        if not dno.strip():
            return True
        return bool(re.search(r"\bSP\b|SPEN|SP Energy|SP Distribution|SP Manweb|Manweb|SPD|SPM", dno, re.I))
