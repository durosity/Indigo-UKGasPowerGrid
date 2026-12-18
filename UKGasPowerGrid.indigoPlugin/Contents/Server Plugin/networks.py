"""
Electricity network operators by Distributor ID: the first two digits of the
13-digit core of a supply number (MPAN), shown on every electricity bill.

IDs 10-23 are the regional distribution network operators (DNOs). IDs 24+
are independent operators (IDNOs) running networks on new-build estates,
connected to a regional DNO's network upstream.

Emergency numbers are only listed where checked against published sources
(Dec 2026); otherwise "105", the national power cut number, is used, which
reaches the right operator from any phone.
"""

# id: (short name, licensee, region or None for IDNOs, provider id or None, emergency number)
DISTRIBUTORS = {
    "10": ("UK Power Networks", "Eastern Power Networks", "East of England", "ukPowerNetworks", "105"),
    "11": ("National Grid", "National Grid Electricity Distribution (East Midlands)", "East Midlands", "nationalGrid", "105"),
    "12": ("UK Power Networks", "London Power Networks", "London", "ukPowerNetworks", "105"),
    "13": ("SP Energy Networks", "SP Manweb", "Merseyside and North Wales", "spEnergyNetworks", "105"),
    "14": ("National Grid", "National Grid Electricity Distribution (West Midlands)", "West Midlands", "nationalGrid", "105"),
    "15": ("Northern Powergrid", "Northern Powergrid (Northeast)", "North East England", "northernPowergrid", "105"),
    "16": ("Electricity North West", "Electricity North West", "North West England", "electricityNorthWest", "105"),
    "17": ("SSEN", "Scottish Hydro Electric Power Distribution", "North of Scotland", "ssen", "105"),
    "18": ("SP Energy Networks", "SP Distribution", "South and Central Scotland", "spEnergyNetworks", "105"),
    "19": ("UK Power Networks", "South Eastern Power Networks", "South East England", "ukPowerNetworks", "105"),
    "20": ("SSEN", "Southern Electric Power Distribution", "Southern England", "ssen", "105"),
    "21": ("National Grid", "National Grid Electricity Distribution (South Wales)", "South Wales", "nationalGrid", "105"),
    "22": ("National Grid", "National Grid Electricity Distribution (South West)", "South West England", "nationalGrid", "105"),
    "23": ("Northern Powergrid", "Northern Powergrid (Yorkshire)", "Yorkshire", "northernPowergrid", "105"),
    "24": ("GTC", "Independent Power Networks", None, None, "0800 032 6990"),
    "25": ("ESP Electricity", "ESP Electricity", None, None, "0800 731 6945"),
    "26": ("Last Mile", "Energetics Electricity", None, None, "0800 804 8688"),
    "27": ("GTC", "The Electricity Network Company", None, None, "0800 032 6990"),
    "29": ("Harlaxton", "Harlaxton Energy Networks", None, None, "0800 055 6288"),
    "30": ("Peel Electricity", "Peel Electricity Networks", None, None, "105"),
    "31": ("UK Power Distribution", "UK Power Distribution", None, None, "105"),
    "32": ("Energy Assets Networks", "Energy Assets Networks", None, None, "105"),
    "33": ("G2 Energy", "G2 Energy IDNO", None, None, "105"),
    "34": ("Murphy Power Distribution", "Murphy Power Distribution", None, None, "105"),
    "35": ("Fulcrum", "Fulcrum Electricity Assets", None, None, "105"),
    "36": ("Vattenfall", "Vattenfall Network", None, None, "105"),
    "37": ("Forbury Assets", "Forbury Assets", None, None, "105"),
}


def describe(dist_id):
    """Return a dict about a distributor ID, or None if unknown/blank."""
    row = DISTRIBUTORS.get(str(dist_id or "").strip())   # "none" / "" -> not set
    if not row:
        return None
    name, licensee, region, provider, phone = row
    independent = region is None
    return {
        "id": str(dist_id),
        "name": name,
        "licensee": licensee,
        "label": f"{name} ({licensee})" if licensee != name else name,
        "independent": independent,
        "type": "Independent network (IDNO)" if independent else f"Regional network ({region})",
        "provider": provider,
        "emergency": phone,
    }


def menu_items():
    items = [("none", "Not set")]
    for did, (name, licensee, region, _p, _ph) in DISTRIBUTORS.items():
        where = region or "independent network"
        items.append((did, f"{did} - {name} ({where})"))
    return items
