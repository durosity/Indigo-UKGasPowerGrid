"""
National Grid Electricity Distribution (NGED; East and West Midlands, South
Wales, South West England).

Open data, no key: the "Live Detailed Power Cuts" CSV on NGED's Connected
Data portal, refreshed every few minutes. Columns checked Dec 2026:
  fault_id, licence_area, confirmed_off, predicted_off, restored, status
  ("In Progress"), planned ("true"/"false"), category ("LV UNDERGROUND",
  "HV PLANNED"...), planned_outage_start_date, planned_outage_end_date,
  date_of_reported_fault, date_of_restoration, etr, voltage (LV/HV),
  location_latitude, location_longitude, postcode ("PL22 0LE, PL22 0LF, ...")
"""

import csv
import io

from .base import Incident, Provider, ProviderError
from .common import now, parse_dt, points, postcodes, to_bool, to_float, to_int

CSV_URL = ("https://connecteddata.nationalgrid.co.uk/dataset/d6672e1e-c684-4cea-bb78-c7e5248b62a2/"
           "resource/a1365982-4e05-463c-8304-8323a2ba0ccd/download/live_detailed_power_cuts.csv")
DONE = {"complete", "completed", "restored", "closed", "resolved", "cancelled"}


class NationalGrid(Provider):
    id = "nationalGrid"
    name = "National Grid"
    region = "the Midlands, South Wales and South West England"
    attribution = "National Grid Electricity Distribution Connected Data portal"

    def fetch(self, session, timeout=30, api_key=None):
        try:
            resp = session.get(CSV_URL, timeout=timeout)
        except Exception as exc:
            raise ProviderError(f"{self.name}: {exc.__class__.__name__}") from exc
        if resp.status_code != 200:
            raise ProviderError(f"{self.name}: HTTP {resp.status_code}")
        text = resp.content.decode("utf-8-sig", errors="replace")
        if "fault_id" not in text[:500]:
            raise ProviderError(f"{self.name}: unexpected response (not the power cuts CSV)")
        return self.parse(list(csv.DictReader(io.StringIO(text))))

    def parse(self, rows):
        t = now()
        out = []
        for r in rows:
            ref = r.get("fault_id") or ""
            if not ref or (r.get("status") or "").strip().lower() in DONE or parse_dt(r.get("date_of_restoration")):
                continue
            planned = to_bool(r.get("planned"))
            start = parse_dt(r.get("planned_outage_start_date")) if planned else parse_dt(r.get("date_of_reported_fault"))
            end = parse_dt(r.get("planned_outage_end_date"))
            affected = (not planned) or (start is None or start <= t)
            category = (r.get("category") or "").title()
            out.append(Incident(
                provider=self.id, reference=ref,
                nature=("Planned work" if planned else "Unplanned power cut") + (f" ({category})" if category else ""),
                planned=planned, voltage=(r.get("voltage") or "").upper(),
                cause="" if planned else category,
                reason=r.get("planned_outage_reason") or "",
                logged=start, etr=parse_dt(r.get("etr")) or end,
                customers=to_int(r.get("confirmed_off")) + to_int(r.get("predicted_off")),
                points=points(postcodes(r.get("postcode")), to_float(r.get("location_latitude")),
                              to_float(r.get("location_longitude")), affected)))
        return out
