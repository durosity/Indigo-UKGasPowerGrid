"""Registry of network-operator providers. Add new regions here."""

from .base import (Incident, AffectedPoint, Provider, ProviderError, is_high_voltage,
                   normalise_postcode, pretty_postcode)
from .national_grid import NationalGrid
from .neo_keyed import ElectricityNorthWest, SPEnergyNetworks
from .northern_powergrid import NorthernPowergrid
from .ssen import SSEN
from .uk_power_networks import UKPowerNetworks

PROVIDERS = {p.id: p for p in (NorthernPowergrid(), UKPowerNetworks(), NationalGrid(), SSEN(),
                               ElectricityNorthWest(), SPEnergyNetworks())}

__all__ = ["PROVIDERS", "Incident", "AffectedPoint", "Provider", "ProviderError", "is_high_voltage",
           "normalise_postcode", "pretty_postcode"]
