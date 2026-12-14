"""Registry of network-operator providers. Add new regions here."""

from .base import (Incident, AffectedPoint, Provider, ProviderError, is_high_voltage,
                   normalise_postcode, pretty_postcode)
from .northern_powergrid import NorthernPowergrid

PROVIDERS = {p.id: p for p in (NorthernPowergrid(),)}

__all__ = ["PROVIDERS", "Incident", "AffectedPoint", "Provider", "ProviderError", "is_high_voltage",
           "normalise_postcode", "pretty_postcode"]
