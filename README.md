# USDASoilWebServiceDataRetrieval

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

