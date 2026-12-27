"""Map SEC SIC codes to the 20 NAICS sectors used in the template (column B/C).

SEC EDGAR reports a 4-digit SIC code, not NAICS. This is a sector-level
crosswalk (2-digit NAICS), good enough to label a row with one of the 20
sectors. It is approximate at the edges (for example SIC 73 business services
splits across NAICS 51, 54 and 56), so the template keeps the SIC code in the
evidence and the sector can be corrected by hand.

Sector names follow the official NAICS titles; if the team's Industries tab
uses different wording, change ``NAICS_SECTORS`` only.
"""

from __future__ import annotations

NAICS_SECTORS: dict[str, str] = {
    "11": "Agriculture, Forestry, Fishing and Hunting",
    "21": "Mining, Quarrying, and Oil and Gas Extraction",
    "22": "Utilities",
    "23": "Construction",
    "31-33": "Manufacturing",
    "42": "Wholesale Trade",
    "44-45": "Retail Trade",
    "48-49": "Transportation and Warehousing",
    "51": "Information",
    "52": "Finance and Insurance",
    "53": "Real Estate and Rental and Leasing",
    "54": "Professional, Scientific, and Technical Services",
    "55": "Management of Companies and Enterprises",
    "56": "Administrative and Support and Waste Management and Remediation Services",
    "61": "Educational Services",
    "62": "Health Care and Social Assistance",
    "71": "Arts, Entertainment, and Recreation",
    "72": "Accommodation and Food Services",
    "81": "Other Services (except Public Administration)",
    "92": "Public Administration",
}

# (first SIC, last SIC, NAICS sector). Specific ranges first; first match wins.
_SIC_RANGES: tuple[tuple[int, int, str], ...] = (
    (100, 999, "11"),
    (1000, 1499, "21"),
    (1500, 1799, "23"),
    (2000, 3999, "31-33"),
    (4000, 4799, "48-49"),
    (4800, 4899, "51"),  # communications
    (4950, 4959, "56"),  # sanitary services / waste management
    (4900, 4999, "22"),
    (5000, 5199, "42"),
    (5800, 5899, "72"),  # eating and drinking places
    (5200, 5999, "44-45"),
    (6500, 6599, "53"),
    (6798, 6798, "53"),  # REITs
    (6000, 6799, "52"),
    (7000, 7099, "72"),  # hotels
    (7200, 7299, "81"),
    (7310, 7319, "54"),  # advertising
    (7320, 7329, "56"),  # credit reporting / collection
    (7330, 7339, "56"),
    (7340, 7349, "56"),  # building services
    (7350, 7359, "53"),  # equipment rental
    (7360, 7369, "56"),  # employment / help supply
    (7371, 7371, "54"),  # computer programming services
    (7372, 7372, "51"),  # prepackaged software (software publishers)
    (7373, 7373, "54"),  # integrated systems design
    (7374, 7374, "51"),  # data processing / hosting
    (7370, 7379, "54"),
    (7380, 7389, "56"),
    (7500, 7699, "81"),  # auto and miscellaneous repair
    (7800, 7899, "51"),  # motion pictures
    (7900, 7999, "71"),
    (8000, 8099, "62"),
    (8100, 8199, "54"),  # legal services
    (8200, 8299, "61"),
    (8300, 8399, "62"),
    (8400, 8499, "71"),
    (8600, 8699, "81"),
    (8700, 8999, "54"),
    (9100, 9799, "92"),
)


def naics_sector_for_sic(sic: object) -> tuple[str | None, str | None]:
    """Return ``(naics_code, sector_name)`` for a SIC code, or ``(None, None)``."""
    try:
        code = int(str(sic).strip())
    except (TypeError, ValueError):
        return None, None
    for first, last, naics in _SIC_RANGES:
        if first <= code <= last:
            return naics, NAICS_SECTORS[naics]
    return None, None
