"""
Common incident model shared by every network-operator provider.

Each provider (Northern Powergrid today; UKPN, NGED, SSEN etc. later) turns
its own feed into a list of Incident objects. The plugin only ever looks at
Incident / AffectedPoint, so adding a region later means writing one new
provider file - nothing in plugin.py has to change.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


def normalise_postcode(text):
    """'sw1a  1aa' -> 'SW1A1AA'. Feeds use single, double or no spaces."""
    return "".join((text or "").split()).upper()


def pretty_postcode(text):
    """'SW1A1AA' -> 'SW1A 1AA' (inward code is always the last 3 characters)."""
    pc = normalise_postcode(text)
    return f"{pc[:-3]} {pc[-3:]}" if len(pc) > 3 else pc


@dataclass
class AffectedPoint:
    """One postcode inside an incident, with its own on/off flag."""
    postcode: str              # normalised (no spaces)
    lat: Optional[float]
    lng: Optional[float]
    affected: bool             # True = power believed off at this postcode now


def is_high_voltage(incident):
    """True if a fault is on the high-voltage network (or flagged as a large-area
    fault), so it can knock out areas beyond the streets listed. Low-voltage
    faults only affect the streets fed by one local substation."""
    v = (incident.voltage or "").upper()
    return "HV" in v or "large area" in (incident.nature or "").lower()


@dataclass
class Incident:
    provider: str              # provider id, e.g. "northernPowergrid"
    reference: str             # operator's public reference, e.g. INCD-848257-A
    nature: str                # e.g. "Localised Fault", "Planned Work on System"
    planned: bool
    voltage: str = ""          # operator's network level, e.g. "LV", "HV_S" ("" if unknown)
    cause: str = ""
    stage_message: str = ""    # operator's customer-facing progress message
    reason: str = ""
    logged: Optional[datetime] = None
    etr: Optional[datetime] = None          # estimated time of restoration
    etr_start: Optional[datetime] = None
    etr_end: Optional[datetime] = None
    customers: int = 0
    calls: int = 0
    points: List[AffectedPoint] = field(default_factory=list)
    # outlines of the affected area, where the operator publishes them:
    # a list of polygons, each a list of rings, each a list of (lng, lat)
    areas: list = field(default_factory=list)


class ProviderError(Exception):
    """Raised when a feed can't be fetched or parsed."""


class Provider:
    id = ""
    name = ""
    region = ""                # human description of the area covered
    attribution = ""           # licence credit for README / logs
    key_pref = ""              # plugin pref holding this provider's API key, if it needs one

    def fetch(self, session, timeout=30, api_key=None):
        """Return a list of Incident. Raise ProviderError on failure."""
        raise NotImplementedError
