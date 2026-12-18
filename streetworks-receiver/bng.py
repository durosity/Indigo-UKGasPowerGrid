"""
British National Grid (OSGB36 easting/northing) to WGS84 latitude/longitude.

Ordnance Survey's published method: inverse Transverse Mercator on the Airy
1830 ellipsoid, then a 7-parameter Helmert transform to WGS84. Accurate to a
few metres, far better than needed for "is this works near me".
"""

from math import atan, atan2, cos, degrees, radians, sin, sqrt, tan


def bng_to_wgs84(easting, northing):
    a, b = 6377563.396, 6356256.909            # Airy 1830
    f0 = 0.9996012717
    lat0, lon0 = radians(49), radians(-2)
    n0, e0 = -100000.0, 400000.0
    e2 = 1 - (b * b) / (a * a)
    n = (a - b) / (a + b)

    lat, m = lat0, 0.0
    while True:
        lat = (northing - n0 - m) / (a * f0) + lat
        ma = (1 + n + 1.25 * n ** 2 + 1.25 * n ** 3) * (lat - lat0)
        mb = (3 * n + 3 * n ** 2 + 21 / 8 * n ** 3) * sin(lat - lat0) * cos(lat + lat0)
        mc = (15 / 8 * n ** 2 + 15 / 8 * n ** 3) * sin(2 * (lat - lat0)) * cos(2 * (lat + lat0))
        md = 35 / 24 * n ** 3 * sin(3 * (lat - lat0)) * cos(3 * (lat + lat0))
        m = b * f0 * (ma - mb + mc - md)
        if abs(northing - n0 - m) < 0.00001:
            break

    nu = a * f0 / sqrt(1 - e2 * sin(lat) ** 2)
    rho = a * f0 * (1 - e2) / (1 - e2 * sin(lat) ** 2) ** 1.5
    eta2 = nu / rho - 1
    tl, sl = tan(lat), 1 / cos(lat)
    vii = tl / (2 * rho * nu)
    viii = tl / (24 * rho * nu ** 3) * (5 + 3 * tl ** 2 + eta2 - 9 * tl ** 2 * eta2)
    ix = tl / (720 * rho * nu ** 5) * (61 + 90 * tl ** 2 + 45 * tl ** 4)
    x = sl / nu
    xi = sl / (6 * nu ** 3) * (nu / rho + 2 * tl ** 2)
    xii = sl / (120 * nu ** 5) * (5 + 28 * tl ** 2 + 24 * tl ** 4)
    xiia = sl / (5040 * nu ** 7) * (61 + 662 * tl ** 2 + 1320 * tl ** 4 + 720 * tl ** 6)
    de = easting - e0
    lat_o = lat - vii * de ** 2 + viii * de ** 4 - ix * de ** 6
    lon_o = lon0 + x * de - xi * de ** 3 + xii * de ** 5 - xiia * de ** 7

    # OSGB36 geodetic -> cartesian
    nu = a / sqrt(1 - e2 * sin(lat_o) ** 2)
    x1 = nu * cos(lat_o) * cos(lon_o)
    y1 = nu * cos(lat_o) * sin(lon_o)
    z1 = (1 - e2) * nu * sin(lat_o)
    # Helmert OSGB36 -> WGS84
    tx, ty, tz = 446.448, -125.157, 542.060
    s = -20.4894e-6
    rx, ry, rz = (radians(v / 3600) for v in (0.1502, 0.2470, 0.8421))
    x2 = tx + (1 + s) * x1 - rz * y1 + ry * z1
    y2 = ty + rz * x1 + (1 + s) * y1 - rx * z1
    z2 = tz - ry * x1 + rx * y1 + (1 + s) * z1
    # cartesian -> WGS84 geodetic
    a2, b2 = 6378137.0, 6356752.3142
    e22 = 1 - (b2 * b2) / (a2 * a2)
    p = sqrt(x2 ** 2 + y2 ** 2)
    lat = atan2(z2, p * (1 - e22))
    for _ in range(10):
        nu = a2 / sqrt(1 - e22 * sin(lat) ** 2)
        lat = atan2(z2 + e22 * nu * sin(lat), p)
    return degrees(lat), degrees(atan2(y2, x2))


def wkt_centre(wkt):
    """Centre of a WKT POINT / LINESTRING / POLYGON in BNG, as (lat, lng)."""
    import re
    nums = re.findall(r"(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)", wkt or "")
    if not nums:
        return None
    es = [float(e) for e, _ in nums]
    ns = [float(n) for _, n in nums]
    e, n = sum(es) / len(es), sum(ns) / len(ns)
    if not (0 <= e <= 700000 and 0 <= n <= 1300000):
        return None
    return bng_to_wgs84(e, n)
