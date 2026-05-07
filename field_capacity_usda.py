#!/usr/bin/env python3
"""
field_capacity_usda.py
======================
Query USDA Web Soil Survey (Soil Data Access API) for field capacity and
related water-retention properties at any point in the contiguous US.

Usage:
    python3 field_capacity_usda.py                     # prompted for coords
    python3 field_capacity_usda.py 27.6525 -80.4729    # decimal degrees
    python3 field_capacity_usda.py "27°39'09.1\"N" "80°28'22.6\"W"

Output:
    - Per-horizon table (FC, PWP, PAW, H2O@FC)
    - Depth-weighted averages per component
    - Map-unit-weighted summary
    - Key rootzone values (0-30 cm, 0-100 cm, full profile)
"""

import sys
import re
import urllib.request
import urllib.parse
import json
from collections import defaultdict


# ---------------------------------------------------------------------------
# Coordinate helpers
# ---------------------------------------------------------------------------

def dms_to_dd(dms_str: str, hemisphere: str = "") -> float:
    """Convert a DMS string like 27°39'09.1\"N or 80°28'22.6\"W to decimal degrees."""
    # Strip surrounding quotes / whitespace
    s = dms_str.strip().strip("\"'")
    # Extract hemisphere from string if present
    hem = ""
    if s and s[-1] in "NSEWnsew":
        hem = s[-1].upper()
        s = s[:-1]
    elif hemisphere:
        hem = hemisphere.upper()

    # Pull all numeric tokens
    nums = re.findall(r"[\d]+\.?[\d]*", s)
    if not nums:
        raise ValueError(f"Cannot parse coordinate: {dms_str}")

    deg = float(nums[0])
    mn  = float(nums[1]) if len(nums) > 1 else 0.0
    sec = float(nums[2]) if len(nums) > 2 else 0.0

    dd = deg + mn / 60.0 + sec / 3600.0
    if hem in ("S", "W"):
        dd = -dd
    return dd


def _looks_like_coord(s: str) -> bool:
    """Return True if the string could plausibly be a coordinate argument."""
    s = s.strip()
    # Accept: digits, leading +/-, degree symbols, N/S/E/W suffixes
    return bool(re.match(r'^[+\-]?\d', s) or re.search(r'\d.*[NSEWnsew°\'"]', s))


def parse_coords(args):
    """Return (lat_dd, lon_dd) from sys.argv[1:] or user input."""
    if len(args) == 2 and _looks_like_coord(args[0]) and _looks_like_coord(args[1]):
        # Try decimal degrees first
        try:
            lat = float(args[0])
            lon = float(args[1])
            return lat, lon
        except ValueError:
            pass
        # Try DMS strings
        lat = dms_to_dd(args[0])
        lon = dms_to_dd(args[1])
        # If lon came out positive and is clearly a western-hemisphere value, flip it
        if lon > 0 and lat > 0 and lon > lat:
            lon = -lon
        return lat, lon

    print("Enter site coordinates (decimal degrees or DMS):")
    lat_in = input("  Latitude  (e.g. 27.6525 or 27°39'09.1\"N): ").strip()
    lon_in = input("  Longitude (e.g. -80.4729 or 80°28'22.6\"W): ").strip()

    try:
        lat = float(lat_in)
    except ValueError:
        lat = dms_to_dd(lat_in)

    try:
        lon = float(lon_in)
    except ValueError:
        lon = dms_to_dd(lon_in)

    # Auto-negate if user entered positive western longitude without W suffix
    if lon > 0 and abs(lon) > abs(lat):
        lon = -lon

    return lat, lon


# ---------------------------------------------------------------------------
# USDA Soil Data Access (SDA) API
# ---------------------------------------------------------------------------

SDA_URL = "https://sdmdataaccess.sc.egov.usda.gov/tabular/post.rest"


def sda_query(sql: str) -> dict | None:
    params = urllib.parse.urlencode({"query": sql, "format": "json+columnname"})
    data = params.encode("utf-8")
    req = urllib.request.Request(
        SDA_URL, data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        print(f"[SDA HTTP {e.code}]: {e.read().decode()[:300]}")
        return None


def get_mukey(lat: float, lon: float) -> str | None:
    sql = (
        f"SELECT mukey FROM SDA_Get_Mukey_from_intersection_with_WktWgs84"
        f"('POINT({lon:.6f} {lat:.6f})')"
    )
    result = sda_query(sql)
    if not result or len(result["Table"]) < 2:
        return None
    return result["Table"][1][0]


def get_mapunit_info(mukey: str) -> list[dict]:
    sql = (
        "SELECT mu.mukey, mu.muname, mu.mukind, "
        "co.cokey, co.compname, co.comppct_r, co.majcompflag, "
        "co.taxorder, co.taxsuborder "
        "FROM mapunit mu "
        "JOIN component co ON co.mukey = mu.mukey "
        f"WHERE mu.mukey = '{mukey}' "
        "ORDER BY co.comppct_r DESC"
    )
    result = sda_query(sql)
    if not result:
        return []
    cols = result["Table"][0]
    return [dict(zip(cols, row)) for row in result["Table"][1:]]


def get_component_props(mukey: str) -> list[dict]:
    sql = (
        "SELECT co.compname, co.comppct_r, co.majcompflag, "
        "co.drainagecl, co.hydricrating, co.hydgrp, "
        "co.nirrcapcl, co.slope_r, co.taxclname "
        "FROM component co "
        f"WHERE co.mukey = '{mukey}' "
        "ORDER BY co.comppct_r DESC"
    )
    result = sda_query(sql)
    if not result:
        return []
    cols = result["Table"][0]
    numeric = {"comppct_r", "slope_r"}
    rows = []
    for row in result["Table"][1:]:
        d = {}
        for col, val in zip(cols, row):
            if col in numeric:
                d[col] = float(val) if val is not None and val != "" else None
            else:
                d[col] = val
        rows.append(d)
    return rows


def get_horizon_data(mukey: str) -> list[dict]:
    sql = (
        "SELECT co.compname, co.comppct_r, "
        "ch.hzname, ch.hzdept_r, ch.hzdepb_r, "
        "ch.wthirdbar_l, ch.wthirdbar_r, ch.wthirdbar_h, "
        "ch.wfifteenbar_r, ch.wsatiated_r, "
        "ch.sandtotal_r, ch.silttotal_r, ch.claytotal_r, "
        "ch.dbthirdbar_r, ch.om_r, ch.ksat_r, "
        "ch.ph1to1h2o_r, ch.cec7_r, ch.awc_r, ch.lep_r, "
        "ctg.texdesc, "
        "(SELECT SUM(cf.fragvol_r) FROM chfrags cf WHERE cf.chkey = ch.chkey) AS fragvol_r "
        "FROM component co "
        "INNER JOIN chorizon ch ON ch.cokey = co.cokey "
        "LEFT OUTER JOIN chtexturegrp ctg ON ctg.chkey = ch.chkey AND ctg.rvindicator = 'Yes' "
        f"WHERE co.mukey = '{mukey}' "
        "ORDER BY co.comppct_r DESC, ch.hzdept_r ASC"
    )
    result = sda_query(sql)
    if not result:
        return []
    cols = result["Table"][0]
    numeric = {
        "comppct_r", "hzdept_r", "hzdepb_r",
        "wthirdbar_l", "wthirdbar_r", "wthirdbar_h",
        "wfifteenbar_r", "wsatiated_r",
        "sandtotal_r", "silttotal_r", "claytotal_r",
        "dbthirdbar_r", "om_r", "ksat_r",
        "ph1to1h2o_r", "cec7_r", "awc_r", "lep_r", "fragvol_r"
    }
    rows = []
    for row in result["Table"][1:]:
        d = {}
        for col, val in zip(cols, row):
            if col in numeric:
                d[col] = float(val) if val is not None and val != "" else None
            else:
                d[col] = val
        rows.append(d)
    return rows


# ---------------------------------------------------------------------------
# Calculations
# ---------------------------------------------------------------------------

def fc_vol(row):
    """Volumetric field capacity (cm³/cm³)."""
    if row["wthirdbar_r"] is None or row["dbthirdbar_r"] is None:
        return None
    return (row["wthirdbar_r"] / 100.0) * row["dbthirdbar_r"]


def pwp_vol(row):
    """Volumetric permanent wilting point (cm³/cm³)."""
    if row["wfifteenbar_r"] is None or row["dbthirdbar_r"] is None:
        return None
    return (row["wfifteenbar_r"] / 100.0) * row["dbthirdbar_r"]


def thickness(row):
    return row["hzdepb_r"] - row["hzdept_r"]


def depth_weighted_avg(rows, value_fn, max_depth=None):
    """Thickness-weighted average of value_fn(row), optionally clipped to max_depth."""
    total_t = total_v = 0.0
    for r in rows:
        top = r["hzdept_r"]
        bot = r["hzdepb_r"]
        if max_depth is not None:
            if top >= max_depth:
                continue
            bot = min(bot, max_depth)
        t = bot - top
        v = value_fn(r)
        if v is None:
            continue
        total_t += t
        total_v += v * t
    return (total_v / total_t) if total_t > 0 else None


def awc_mm(rows, max_depth=None):
    """Total plant available water (mm) in the profile up to max_depth."""
    total = 0.0
    for r in rows:
        top = r["hzdept_r"]
        bot = r["hzdepb_r"]
        if max_depth is not None:
            if top >= max_depth:
                continue
            bot = min(bot, max_depth)
        t   = bot - top
        fc  = fc_vol(r)
        pwp = pwp_vol(r)
        if fc is None or pwp is None:
            continue
        total += (fc - pwp) * t * 10   # cm → mm
    return total


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def fmt(v, decimals=1, pct=False):
    if v is None:
        return "N/A"
    if pct:
        return f"{v * 100:.{decimals}f}%"
    return f"{v:.{decimals}f}"


def print_report(lat, lon, mukey, mu_info, horizons, comp_props):
    site_str = f"{abs(lat):.4f}°{'N' if lat >= 0 else 'S'}  {abs(lon):.4f}°{'E' if lon >= 0 else 'W'}"
    mu_name  = mu_info[0]["muname"] if mu_info else "Unknown"

    W = 105
    print("=" * W)
    print(f"  FIELD CAPACITY REPORT  —  {site_str}")
    print(f"  Map Unit : {mu_name}  (mukey = {mukey})")
    print(f"  Source   : USDA Web Soil Survey / Soil Data Access API")
    print("=" * W)

    # --- Per-component horizon tables ---
    comp_names = list(dict.fromkeys(r["compname"] for r in horizons))
    comp_pct   = {r["compname"]: r["comppct_r"] for r in horizons}

    for comp in comp_names:
        rows = [r for r in horizons if r["compname"] == comp]
        pct  = comp_pct[comp]
        print(f"\n  Component: {comp}  ({pct}% of map unit)")
        hdr = f"  {'Horizon':<8} {'Top':>5} {'Bot':>5} {'Thk':>4}  {'FC_wt%':>7} {'FC_vol%':>8} {'PWP_vol%':>9} {'PAW_vol%':>9} {'H2O@FC mm':>10}"
        print(hdr)
        print("  " + "-" * (len(hdr) - 2))
        for r in rows:
            fc  = fc_vol(r)
            pwp = pwp_vol(r)
            paw = (fc - pwp) if fc is not None and pwp is not None else None
            t   = thickness(r)
            h2o = fc * t * 10 if fc is not None else None
            fc_wt = r["wthirdbar_r"]
            print(
                f"  {r['hzname']:<8} {r['hzdept_r']:>5} {r['hzdepb_r']:>5} {t:>4}  "
                f"{fmt(fc_wt):>7} {fmt(fc,  2, pct=True):>8} {fmt(pwp, 2, pct=True):>9} "
                f"{fmt(paw, 2, pct=True):>9} {fmt(h2o, 1):>10}"
            )

    # --- Depth-weighted averages per component ---
    print()
    print("=" * W)
    print("  DEPTH-WEIGHTED AVERAGES PER COMPONENT")
    print(f"  {'Component':<12} {'%Area':>6}  {'FC vol%':>8} {'PWP vol%':>9} {'PAW vol%':>9} {'AWC mm':>8}")
    print("  " + "-" * 58)

    mu_fc_wtd = mu_pwp_wtd = mu_awc_wtd = 0.0
    total_pct_modeled = 0

    for comp in comp_names:
        rows = [r for r in horizons if r["compname"] == comp]
        pct  = comp_pct[comp]
        wfc  = depth_weighted_avg(rows, fc_vol)
        wpwp = depth_weighted_avg(rows, pwp_vol)
        wpaw = (wfc - wpwp) if wfc is not None and wpwp is not None else None
        aw   = awc_mm(rows)
        print(
            f"  {comp:<12} {pct:>5}%  {fmt(wfc, 1, pct=True):>8} {fmt(wpwp, 1, pct=True):>9} "
            f"{fmt(wpaw, 1, pct=True):>9} {fmt(aw, 1):>8}"
        )
        if wfc is not None:
            mu_fc_wtd  += wfc  * (pct / 100)
        if wpwp is not None:
            mu_pwp_wtd += wpwp * (pct / 100)
        mu_awc_wtd     += aw   * (pct / 100)
        total_pct_modeled += pct

    print("  " + "-" * 58)
    mu_paw_wtd = mu_fc_wtd - mu_pwp_wtd
    print(
        f"  {'MAP UNIT WTD':<12} {total_pct_modeled:>5}%  "
        f"{fmt(mu_fc_wtd, 1, pct=True):>8} {fmt(mu_pwp_wtd, 1, pct=True):>9} "
        f"{fmt(mu_paw_wtd, 1, pct=True):>9} {fmt(mu_awc_wtd, 1):>8}"
    )

    # --- Key results for dominant component ---
    dom_comp = comp_names[0]
    dom_rows = [r for r in horizons if r["compname"] == dom_comp]
    dom_pct  = comp_pct[dom_comp]
    bot_max  = max(r["hzdepb_r"] for r in dom_rows)

    print()
    print("=" * W)
    print(f"  KEY RESULTS — Dominant Component: {dom_comp} ({dom_pct}% of map unit)")
    print("=" * W)
    depths = [("0–30 cm", 30), ("0–100 cm", 100), (f"0–{bot_max} cm (full profile)", None)]
    for label, maxd in depths:
        rows_d = [r for r in dom_rows if r["hzdept_r"] < (maxd or 99999)]
        fc_d   = depth_weighted_avg(dom_rows, fc_vol,  max_depth=maxd)
        pwp_d  = depth_weighted_avg(dom_rows, pwp_vol, max_depth=maxd)
        paw_d  = (fc_d - pwp_d) if fc_d is not None and pwp_d is not None else None
        aw_d   = awc_mm(dom_rows, max_depth=maxd)
        print(f"  {label}:")
        print(f"    Field Capacity (vol):  {fmt(fc_d,  2, pct=True)}")
        print(f"    Wilting Point  (vol):  {fmt(pwp_d, 2, pct=True)}")
        print(f"    Plant Avail. Water:    {fmt(paw_d, 2, pct=True)}")
        print(f"    AWC (mm of water):     {fmt(aw_d, 1)} mm")

    # --- Component properties ---
    if comp_props:
        print()
        print("=" * W)
        print("  COMPONENT PROPERTIES")
        print(f"  {'Component':<14} {'%':>4}  {'Drainage':<18} {'Hydric':<7} "
              f"{'Hydro.Grp':>9} {'Slope%':>7}  {'Cap':>4}  Taxonomy")
        print("  " + "-" * 95)
        for cp in comp_props:
            slp = fmt(cp.get("slope_r"), 1) if cp.get("slope_r") is not None else "N/A"
            print(
                f"  {str(cp.get('compname','')):<14} {cp.get('comppct_r') or 0:>4.0f}  "
                f"{str(cp.get('drainagecl') or ''):<18} {str(cp.get('hydricrating') or ''):<7} "
                f"{str(cp.get('hydgrp') or ''):<6} {slp:>7}  "
                f"{str(cp.get('nirrcapcl') or ''):<5}  {str(cp.get('taxclname') or '')}"
            )

    # --- Soil physical & chemical characteristics (dominant component) ---
    print()
    print("=" * W)
    print(f"  SOIL PHYSICAL & CHEMICAL CHARACTERISTICS — {dom_comp}")
    print(f"  {'Hz':<8} {'Top':>4} {'Bot':>4}  {'Texture':<20}"
          f"{'Sand%':>6} {'Silt%':>6} {'Clay%':>6} {'OM%':>5}"
          f"  {'pH':>5} {'CEC':>6} {'Ksat(µm/s)':>11} {'Frags%':>7} {'LEP%':>5} {'Sat.WC%':>8} {'AWC(in/in)':>11}")
    print("  " + "-" * 117)
    for r in dom_rows:
        tex = str(r.get("texdesc") or "")[:19]
        print(
            f"  {r['hzname']:<8} {r['hzdept_r']:>4.0f} {r['hzdepb_r']:>4.0f}  "
            f"{tex:<20}"
            f"{fmt(r.get('sandtotal_r'), 1):>6} "
            f"{fmt(r.get('silttotal_r'), 1):>6} "
            f"{fmt(r.get('claytotal_r'), 1):>6} "
            f"{fmt(r.get('om_r'),        2):>5}  "
            f"{fmt(r.get('ph1to1h2o_r'),1):>5} "
            f"{fmt(r.get('cec7_r'),      1):>6} "
            f"{fmt(r.get('ksat_r'),      2):>11} "
            f"{fmt(r.get('fragvol_r'),   1):>7} "
            f"{fmt(r.get('lep_r'),       1):>5} "
            f"{fmt(r.get('wsatiated_r'), 1):>8} "
            f"{fmt(r.get('awc_r'),       3):>11}"
        )
    print()
    print("  Units: Sand/Silt/Clay/OM/Frags/LEP = %;  pH = std units;  CEC = meq/100g;")
    print("         Ksat = µm/s;  Sat.WC = gravimetric % (g/100g);  AWC (SSURGO) = in/in")

    print()
    print("  Definitions:")
    print("    FC  = wthirdbar_r   (gravimetric water at 1/3 bar = 33 kPa)")
    print("    PWP = wfifteenbar_r (gravimetric water at 15 bar  = 1500 kPa)")
    print("    FC_vol = (FC_wt% / 100) × Db  |  Db = bulk density at 1/3 bar")
    print("    AWC    = (FC_vol – PWP_vol) × horizon thickness × 10  [mm]")
    print("=" * W)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    args = sys.argv[1:]
    lat, lon = parse_coords(args)

    print(f"\nQuerying USDA SDA for ({lat:.6f}, {lon:.6f}) ...")

    mukey = get_mukey(lat, lon)
    if not mukey:
        print("ERROR: No soil map unit found at this location.")
        print("       Make sure coordinates are within a SSURGO-mapped area (contiguous US).")
        sys.exit(1)
    print(f"Map unit key: {mukey}")

    mu_info    = get_mapunit_info(mukey)
    comp_props = get_component_props(mukey)
    horizons   = get_horizon_data(mukey)

    if not horizons:
        print("ERROR: No horizon data returned for this map unit.")
        sys.exit(1)

    print_report(lat, lon, mukey, mu_info, horizons, comp_props)


if __name__ == "__main__":
    main()
