"""
Northern Powergrid - live power cuts.

Source: Northern Powergrid Open Data portal (Opendatasoft), dataset
"live-power-cuts-data". Anonymous, no key, refreshed about every 5 minutes,
5,000 requests/day limit. We download the whole dataset in one request
(it's one row per affected postcode, usually well under 1,000 rows) and
group rows by incident reference.

Field meanings were taken from real payloads (Dec 2026):
  reference                     public incident ref (INCD-..., PPCR... for planned)
  natureofoutage                "Localised Fault" / "Large Area Fault" / "Planned Work on System"
  type                          network level: "LV", "HV_S", "HV_N" (seen so far)
  powercutcategory              cause text for faults (a number for planned work)
  customerstagesequencemessage  progress message shown to customers
  isaffected                    1 = still off at this postcode, 0 = restored/not yet started
  estimatedtimetillresolution   ETR; etrstartrange/etrendrange give the window
  totalpredictedpowercut        customers predicted off
  postcode                      list with one postcode, sometimes double-spaced

'isaffected' is our best reading of the data, not documented by NPg - see
ROADMAP.md. Planned work with isaffected=0 and a logged time in the future
is treated as upcoming.

Supported by Northern Powergrid Open Data, under the Northern Powergrid
Open Data Licence.
"""

from datetime import datetime

from .base import AffectedPoint, Incident, Provider, ProviderError, normalise_postcode

EXPORT_URL = ("https://northernpowergrid.opendatasoft.com/api/explore/v2.1/"
              "catalog/datasets/live-power-cuts-data/exports/json")


def _dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class NorthernPowergrid(Provider):
    id = "northernPowergrid"
    name = "Northern Powergrid"
    region = "North East England, Yorkshire and northern Lincolnshire"
    attribution = "Supported by Northern Powergrid Open Data"

    def fetch(self, session, timeout=30, api_key=None):
        try:
            resp = session.get(EXPORT_URL, timeout=timeout)
        except Exception as exc:   # requests raises several types; all mean "no data"
            raise ProviderError(f"{self.name}: {exc.__class__.__name__}: {exc}") from exc
        if resp.status_code != 200:
            raise ProviderError(f"{self.name}: HTTP {resp.status_code}")
        try:
            rows = resp.json()
        except ValueError as exc:
            raise ProviderError(f"{self.name}: response was not JSON") from exc
        if not isinstance(rows, list):
            raise ProviderError(f"{self.name}: unexpected response shape")
        return self._group(rows)

    def _group(self, rows):
        incidents = {}
        for row in rows:
            ref = row.get("reference") or row.get("incidentid")
            if not ref:
                continue
            inc = incidents.get(ref)
            if inc is None:
                nature = row.get("natureofoutage") or ""
                planned = "planned" in nature.lower() or str(ref).upper().startswith("PPC")
                inc = Incident(
                    provider=self.id,
                    reference=ref,
                    nature=nature,
                    planned=planned,
                    voltage=str(row.get("type") or ""),
                    # planned rows carry a bare number here, not a readable cause
                    cause="" if planned else (row.get("powercutcategory") or ""),
                    stage_message=row.get("customerstagesequencemessage") or "",
                    reason=row.get("reason") or "",
                    logged=_dt(row.get("loggedtime")),
                    etr=_dt(row.get("estimatedtimetillresolution")),
                    etr_start=_dt(row.get("etrstartrange")),
                    etr_end=_dt(row.get("etrendrange")),
                    customers=max(_int(row.get("totalpredictedpowercut")),
                                  _int(row.get("totalconfirmedpowercut"))),
                    calls=_int(row.get("numberofcalls")),
                )
                incidents[ref] = inc
            postcodes = row.get("postcode") or []
            if isinstance(postcodes, str):
                postcodes = [postcodes]
            for pc in postcodes:
                inc.points.append(AffectedPoint(
                    postcode=normalise_postcode(pc),
                    lat=_float(row.get("lat")),
                    lng=_float(row.get("lng")),
                    affected=_int(row.get("isaffected")) == 1,
                ))
        return list(incidents.values())
