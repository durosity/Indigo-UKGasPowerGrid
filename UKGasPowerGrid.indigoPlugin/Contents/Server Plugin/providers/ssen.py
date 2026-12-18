"""
SSEN (Scottish and Southern Electricity Networks: North of Scotland and
Southern England).

No key. This is the feed behind SSEN's own Powertrack power cut map; it isn't
a documented open data product, so it may change without notice. Fields
checked Dec 2026 (response is gzip-compressed JSON {"Faults": [...]}):
  reference, type (LV/HV), resolved ("False"), loggedAt,
  estimatedRestoration, affectedCustomerCount, message, name ("BH21 Area"),
  affectedAreas (list of postcodes), latitude, longitude,
  networkId (com.sse.ssepd.sepd = Southern, ...shepd = North of Scotland)
The feed has no planned/unplanned flag, so everything is treated as a power cut.
"""

from .base import Incident, Provider, ProviderError
from .common import parse_dt, points, postcodes, to_bool, to_float, to_int

FEED = "https://ssen-powertrack-api.opcld.com/gridiview/reporter/info/livefaults"


class SSEN(Provider):
    id = "ssen"
    name = "SSEN"
    region = "the North of Scotland and Southern England"
    attribution = "SSEN Powertrack"

    def fetch(self, session, timeout=30, api_key=None):
        try:
            resp = session.get(FEED, timeout=timeout)
        except Exception as exc:
            raise ProviderError(f"{self.name}: {exc.__class__.__name__}") from exc
        if resp.status_code != 200:
            raise ProviderError(f"{self.name}: HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(f"{self.name}: response was not JSON") from exc
        faults = data.get("Faults") if isinstance(data, dict) else None
        if not isinstance(faults, list):
            raise ProviderError(f"{self.name}: unexpected response shape")
        return self.parse(faults)

    def parse(self, faults):
        out = []
        for f in faults:
            ref = f.get("reference") or f.get("UUID") or ""
            if not ref or to_bool(f.get("resolved")):
                continue
            area = "North of Scotland" if "shepd" in str(f.get("networkId", "")) else "Southern England"
            out.append(Incident(
                provider=self.id, reference=ref, nature=f"Power cut ({area})", planned=False,
                voltage=str(f.get("type") or "").upper(),
                stage_message=str(f.get("message") or ""),
                logged=parse_dt(f.get("loggedAt")), etr=parse_dt(f.get("estimatedRestoration")),
                customers=to_int(f.get("affectedCustomerCount")),
                points=points(postcodes(f.get("affectedAreas")), to_float(f.get("latitude")),
                              to_float(f.get("longitude")), True)))
        return out
