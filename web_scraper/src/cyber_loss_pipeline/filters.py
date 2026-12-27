"""Scraper filters from the professor's brief (Guide sheet / "Filter Criteria" tab).

Keep these values in one place. If the brief changes, update the Filter
Criteria tab first, then this file.

Column Z ("Meets Scraper Filters?"):
    Yes      revenue is $10mn-$100mn AND the registered address is in the USA
    No       at least one rule clearly fails
    Unknown  a needed value is missing and no rule clearly fails
Rows are never dropped because of these filters.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

MIN_ANNUAL_REVENUE = Decimal("10000000")
MAX_ANNUAL_REVENUE = Decimal("100000000")
REQUIRED_COUNTRY = "USA"
# Team decision (Dec 18, 2026): incidents from this date on are in scope;
# older incidents are kept but looked up last.
PRIORITY_START_DATE = "2016-01-01"

# 50 states + DC. EDGAR uses other two-character codes for foreign countries
# and Canadian provinces (e.g. "K3" = Hong Kong, "A6" = Ontario).
US_STATE_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO "
    "MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)


def revenue_in_range(revenue: object) -> bool | None:
    value = _decimal(revenue)
    if value is None:
        return None
    return MIN_ANNUAL_REVENUE <= value <= MAX_ANNUAL_REVENUE


def meets_scraper_filters(revenue: object, country: str | None) -> str:
    revenue_ok = revenue_in_range(revenue)
    country_ok = None if not country else country.strip().upper() == REQUIRED_COUNTRY
    if revenue_ok is False or country_ok is False:
        return "No"
    if revenue_ok and country_ok:
        return "Yes"
    return "Unknown"


def _decimal(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None
