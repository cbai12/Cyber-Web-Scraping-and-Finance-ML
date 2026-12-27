from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from ..models import SourceRecord
from .base import STAGE_INCIDENT_LIST, Collector, SkipSource, register
from .http import fetch_bytes

REQUIRED_COLUMNS = {
    "Name of Covered Entity",
    "State",
    "Covered Entity Type",
    "Individuals Affected",
    "Breach Submission Date",
    "Type of Breach",
}


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned in {r"\N", "N/A", "Unknown"}:
        return None
    return cleaned


def _parse_date(value: str | None) -> str | None:
    """Normalize MM/DD/YYYY or YYYY-MM-DD dates to ISO YYYY-MM-DD."""
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
        try:
            return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_int(value: str | None) -> int | None:
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    digits = re.sub(r"[^\d]", "", cleaned)
    return int(digits) if digits else None


def _build_stable_id(
    company_name: str,
    submission_date: str | None,
    individuals_affected: int | None,
    breach_type: str | None,
) -> str:
    normalized_company = re.sub(r"\s+", " ", company_name.strip().lower())
    fingerprint = "|".join(
        [
            normalized_company,
            submission_date or "",
            str(individuals_affected) if individuals_affected is not None else "",
            (breach_type or "").strip().lower(),
        ]
    )
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:16]
    return f"hhs-ocr-{digest}"


@register("hhs_ocr")
class HhsOcrCollector(Collector):
    """Collects HIPAA breach reports (500+ individuals) from HHS OCR CSV exports."""

    stage = STAGE_INCIDENT_LIST

    def __init__(self, data_url: str, landing_url: str) -> None:
        self.data_url = data_url
        self.landing_url = landing_url

    @classmethod
    def from_config(cls, source: dict[str, Any], context: Any) -> HhsOcrCollector:
        data_url = source.get("data_url")
        landing_url = source.get(
            "landing_url",
            "https://ocrportal.hhs.gov/ocr/breach/breach_frontpage.jsf",
        )
        if not data_url:
            raise SkipSource("hhs_ocr requires data_url in config/sources.toml")
        return cls(data_url=data_url, landing_url=landing_url)

    def collect(self) -> Iterator[SourceRecord]:
        raw_bytes = fetch_bytes(self.data_url)
        text = raw_bytes.decode("utf-8-sig", errors="replace")

        reader = csv.DictReader(io.StringIO(text))
        if reader.fieldnames is None:
            raise ValueError("HHS OCR CSV response is empty or missing a header row.")

        headers = {h.strip() for h in reader.fieldnames if h}
        missing = REQUIRED_COLUMNS - headers
        if missing:
            raise ValueError(
                f"HHS OCR CSV schema changed; missing required columns: {sorted(missing)}"
            )

        for row in reader:
            # Normalize keys in case upstream headers contain trailing whitespace
            clean_row = {
                (k.strip() if k else ""): v for k, v in row.items()
            }

            company_name = _clean_text(clean_row.get("Name of Covered Entity"))
            if not company_name:
                # Skip blank/malformed trailing rows without a covered entity name
                continue

            state = _clean_text(clean_row.get("State"))
            entity_type = _clean_text(clean_row.get("Covered Entity Type"))
            individuals_affected = _parse_int(clean_row.get("Individuals Affected"))
            submission_date = _parse_date(clean_row.get("Breach Submission Date"))
            breach_type = _clean_text(clean_row.get("Type of Breach"))
            breach_location = _clean_text(
                clean_row.get("Location of Breached Information")
            )
            ba_present = _clean_text(clean_row.get("Business Associate Present"))
            web_description = _clean_text(clean_row.get("Web Description"))

            record_id = _build_stable_id(
                company_name=company_name,
                submission_date=submission_date,
                individuals_affected=individuals_affected,
                breach_type=breach_type,
            )

            event_parts = [p for p in (breach_type, breach_location) if p]
            event_label = (
                f"HHS OCR HIPAA Breach ({' - '.join(event_parts)})"
                if event_parts
                else "HHS OCR HIPAA Breach"
            )

            company_features: dict[str, Any] = {}
            if state:
                company_features["state"] = state
                company_features["country"] = "USA"

            yield SourceRecord.from_mapping(
                {
                    "source_name": "hhs_ocr",
                    "source_record_id": record_id,
                    "incident_key": record_id,
                    "source_url": self.landing_url,
                    "company_name": company_name,
                    "event": event_label,
                    "incident_type": breach_type,
                    "incident_date": None,  # OCR portal reports submission date, not occurrence date
                    "published_date": submission_date,
                    "individuals_affected": individuals_affected,
                    "company_features": company_features or None,
                    "losses": [],
                    "raw": {
                        "landing_url": self.landing_url,
                        "data_url": self.data_url,
                        "covered_entity_type": entity_type,
                        "state": state,
                        "breach_location": breach_location,
                        "business_associate_present": ba_present,
                        "web_description": web_description,
                    },
                }
            )