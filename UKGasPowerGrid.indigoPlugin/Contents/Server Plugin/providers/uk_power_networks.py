"""
UK Power Networks (Eastern, London and South Eastern Power Networks).

Open data, no key: "ukpn-live-faults" (the live power cut map feed) plus
"ukpn-national-energy-outage" for each fault's voltage, joined on the
incident reference. Fields checked against live data, Dec 2026:
  incidentreference   INCD-... (MULT-... rows only bundle incidents listed
                      separately, so they're skipped)
  powercuttype        Unplanned / Planned / Restored / Multiple
  statusid            5 = restored / complete
  planneddate         planned works start; estimatedrestorationdate = ETR
  fullpostcodedata    'HP27DL;HP27DX;...'; postcodesaffected is the sector
  geopoint            {'lon','lat'}
"""

from .base import Incident, Provider, ProviderError
from .common import geopoint, now, parse_dt, points, postcodes, to_int

BASE = "https://ukpowernetworks.opendatasoft.com/api/explore/v2.1/catalog/datasets/"


class UKPowerNetworks(Provider):
    id = "ukPowerNetworks"
    name = "UK Power Networks"
    region = "London, the East of England and the South East"
    attribution = "UK Power Networks Open Data Portal"

    def _get(self, session, dataset, timeout):
        try:
            resp = session.get(BASE + dataset + "/exports/json", timeout=timeout)
        except Exception as exc:
            raise ProviderError(f"{self.name}: {exc.__class__.__name__}") from exc
        if resp.status_code != 200:
            raise ProviderError(f"{self.name}: HTTP {resp.status_code}")
        try:
            return resp.json()
        except ValueError as exc:
            raise ProviderError(f"{self.name}: response was not JSON") from exc

    def fetch(self, session, timeout=30, api_key=None):
        rows = self._get(session, "ukpn-live-faults", timeout)
        try:
            voltage = {r.get("fault_id"): (r.get("voltage") or "") for r in
                       self._get(session, "ukpn-national-energy-outage", timeout)}
        except ProviderError:
            voltage = {}          # voltage is a bonus; carry on without it
        return self.parse(rows, voltage)

    def parse(self, rows, voltage=None):
        voltage = voltage or {}
        t = now()
        out = []
        for r in rows:
            ref = r.get("incidentreference") or ""
            kind = (r.get("powercuttype") or "").lower()
            if not ref or ref.startswith("MULT") or kind in ("restored", "multiple") or str(r.get("statusid")) == "5":
                continue
            planned = kind == "planned"
            start = parse_dt(r.get("planneddate")) if planned else parse_dt(r.get("creationdatetime"))
            affected = (not planned) or (start is not None and start <= t)
            lat, lng = geopoint(r.get("geopoint"))
            pcs = postcodes(r.get("fullpostcodedata")) or postcodes(r.get("postcodesaffected"))
            out.append(Incident(
                provider=self.id, reference=ref,
                nature="Planned work" if planned else "Unplanned power cut",
                planned=planned, voltage=voltage.get(ref, ""),
                cause="" if planned else str(r.get("incidentcategorycustomerfriendlydescription") or "").replace("None", ""),
                stage_message=str(r.get("mainmessage") or r.get("message") or "").replace("None", ""),
                reason=str(r.get("plannedincidentreason") or "").replace("None", ""),
                logged=start, etr=parse_dt(r.get("estimatedrestorationdate")),
                customers=max(to_int(r.get("nocustomeraffected")), to_int(r.get("noplannedcustomers"))),
                calls=to_int(r.get("nocallsreported")),
                points=points(pcs, lat, lng, affected)))
        return out
