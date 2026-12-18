"""
Electricity North West (now part of SP Energy Networks; Greater Manchester,
Lancashire, Cumbria).

Its National Energy Outage dataset is "Shared" (government bodies, IDNOs and
telecoms only), so this uses the two "Open" datasets, which any registered
user's free API key can read. Checked against real records, Dec 2026:

live_incidents  incident_num ("INC 149016955"), incident_type ("Underground
                Main"), incident_status ("Dispatched"), outage_time,
                estimated_restoration_time, customers_affected,
                customers_off_supply, geo_point_2d; geo_shape is just a Point.
                No postcodes and no voltage.
psi             Future Planned Supply Interruptions: cifms_no, outage_date and
                outage_end_date (whole days, no times), geo_shape = Polygon of
                the affected area.

Live faults have no voltage, so as an approximation a fault with
LARGE_FAULT_CUSTOMERS or more customers off is treated as high-voltage scale
(it then counts within the radius); smaller ones show as nearby unless they're
at your postcode. Planned work is matched by its affected-area outline.
"""

from datetime import datetime, time, timedelta

from .base import AffectedPoint, Incident, Provider, ProviderError
from .common import UK, geopoint, now, parse_dt, shape_polygons, to_int

BASE = "https://electricitynorthwest.opendatasoft.com/api/explore/v2.1/catalog/datasets/"
LARGE_FAULT_CUSTOMERS = 250
STALE_AFTER = timedelta(hours=12)
DONE = ("restored", "complete", "closed", "resolved", "cancel")


def _day(value):
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


class ElectricityNorthWest(Provider):
    id = "electricityNorthWest"
    name = "Electricity North West"
    region = "Greater Manchester, Lancashire and Cumbria"
    attribution = "SP Electricity North West Open Data Portal"
    key_pref = "enwlApiKey"

    def _get(self, session, dataset, api_key, timeout):
        try:
            resp = session.get(BASE + dataset + "/exports/json", timeout=timeout,
                               headers={"Authorization": f"Apikey {api_key.strip()}"})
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
        return rows if isinstance(rows, list) else []

    def fetch(self, session, timeout=30, api_key=None):
        if not api_key:
            raise ProviderError(f"{self.name}: needs a free API key (see the plugin settings)")
        live = self._get(session, "live_incidents", api_key, timeout)
        try:
            planned = self._get(session, "psi", api_key, timeout)
        except ProviderError:
            planned = []            # planned work is a bonus; carry on with live faults
        return self.parse(live, planned)

    def parse(self, live, planned):
        t = now()
        out = []
        for r in live:
            ref = r.get("incident_num") or ""
            status = str(r.get("incident_status") or "")
            if not ref or any(d in status.lower() for d in DONE):
                continue
            etr = parse_dt(r.get("estimated_restoration_time"))
            if etr and etr < t - STALE_AFTER:
                continue
            lat, lng = geopoint(r.get("geo_point_2d"))
            customers = max(to_int(r.get("customers_off_supply")), to_int(r.get("customers_affected")))
            kind = str(r.get("incident_type") or "").strip()
            out.append(Incident(
                provider=self.id, reference=ref,
                nature="Unplanned power cut" + (f" ({kind})" if kind else ""), planned=False,
                voltage="HV" if customers >= LARGE_FAULT_CUSTOMERS else "",
                cause=kind, stage_message=status,
                logged=parse_dt(r.get("outage_time")), etr=etr, customers=customers,
                points=[AffectedPoint("", lat, lng, True)],
                areas=shape_polygons(r.get("geo_shape"))))
        today = t.astimezone(UK).date()
        for r in planned:
            ref = r.get("cifms_no") or ""
            first, last = _day(r.get("outage_date")), _day(r.get("outage_end_date"))
            if not ref or not first:
                continue
            last = last or first
            if last < today:
                continue
            lat, lng = geopoint(r.get("geo_point_2d"))
            start = datetime.combine(first, time(0, 0), tzinfo=UK)
            end = datetime.combine(last, time(23, 59), tzinfo=UK)
            out.append(Incident(
                provider=self.id, reference=ref, nature="Planned supply interruption", planned=True,
                reason="Times not published; whole day shown",
                logged=start, etr=end,
                points=[AffectedPoint("", lat, lng, first <= today)],
                areas=shape_polygons(r.get("geo_shape"))))
        return out
