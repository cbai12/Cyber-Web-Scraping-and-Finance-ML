"""Export the research template: one row per incident, columns A-Z.

Columns follow the "Field definitions" on the Filter Criteria tab. Collectors
can supply values in two optional keys of a source record:

* ``template_fields``: column keys from ``TEMPLATE_COLUMNS`` (company, address,
  revenue, records, incident date, attack type, ...). For each incident the
  earliest source record that has a value wins (normally the incident 8-K).
* ``cost_candidates``: extracted dollar amounts with a ``template_field``.

Incidents from sources without these keys (e.g. California AG) still get a row
from the ``incidents`` table: company, incident date, records and source URL.

Cost columns (M-T) are a conservative, unverified reading of the filings:
* upper bounds ("less than $X") are not used;
* incurred amounts are preferred over estimates;
* for each cost type, the latest "to date" (cumulative) figure is used if there
  is one, otherwise the largest single figure (never a sum across filings, so a
  cost repeated in several 10-Qs is not double counted);
* amounts that name several cost types go to Other Costs (T) with a description;
* an unallocated total larger than the itemized costs adds the remainder to T.
Every candidate, used or not, is listed in ``incident_cost_evidence.csv``
so a reviewer can check it against the filing.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from .filters import meets_scraper_filters

TEMPLATE_COLUMNS = (
    ("A", "Company Name", "company_name"),
    ("B", "Industry (select)", "industry"),
    ("C", "NAICS Code", "naics_code"),
    ("D", "Registered Address", "registered_address"),
    ("E", "State (2-letter)", "state"),
    ("F", "Country", "country"),
    ("G", "Annual Revenue ($)", "annual_revenue"),
    ("H", "# of Employees", "employees"),
    ("I", "Total Data Records Stored", "total_records_stored"),
    ("J", "Types of Records Stored (PII / PCI / PHI)", "types_records_stored"),
    ("K", "Total Records Hacked / Exposed / Stolen", "records_exposed"),
    ("L", "Types of Records Exposed (PII / PCI / PHI)", "types_records_exposed"),
    ("M", "Business Interruption Cost ($)", "business_interruption_cost"),
    ("N", "Legal Costs ($)", "legal_costs"),
    ("O", "Forensic Costs ($)", "forensic_costs"),
    ("P", "PR & Communication Costs ($)", "pr_communication_costs"),
    ("Q", "Hardware Replacement & Repair Costs ($)", "hardware_costs"),
    ("R", "Fines & Penalties Paid ($)", "fines_penalties"),
    ("S", "Regulation(s) Fined Under (e.g. GDPR, NYDFS)", "regulations_fined_under"),
    ("T", "Other Costs ($) (per Coverage Cost Mapping)", "other_costs"),
    ("U", "Other Costs: Description", "other_costs_description"),
    ("V", "Total Known Incident Cost ($)", "total_known_cost"),
    ("W", "Incident Date", "incident_date"),
    ("X", "Attack Type", "attack_type"),
    ("Y", "Source URL(s)", "source_urls"),
    ("Z", "Meets Scraper Filters?", "meets_scraper_filters"),
    # Helper column (outside A-Z) to join rows to the evidence file.
    ("AA", "Pipeline Incident ID", "incident_id"),
)
TEMPLATE_KEYS = tuple(key for _, _, key in TEMPLATE_COLUMNS)
_LETTER = {key: letter for letter, _, key in TEMPLATE_COLUMNS}
_HEADER = {key: header for _, header, key in TEMPLATE_COLUMNS}
SPECIFIC_COST_FIELDS = (
    "business_interruption_cost", "legal_costs", "forensic_costs",
    "pr_communication_costs", "hardware_costs", "fines_penalties",
)
NUMERIC_KEYS = {
    "annual_revenue", "employees", "total_records_stored", "records_exposed",
    *SPECIFIC_COST_FIELDS, "other_costs", "total_known_cost",
}
EVIDENCE_COLUMNS = (
    "Incident ID", "Company", "Incident Date", "Form", "Filed", "Source URL",
    "Suggested Column", "Cost Type", "Amount", "Operator", "Amount Type",
    "Cumulative?", "Net of Insurance?", "Used in Template?", "Evidence Text",
)
_FILTER_ORDER = {"Yes": 0, "Unknown": 1, "No": 2}


def build_template(connection: sqlite3.Connection) -> tuple[list[dict], list[dict]]:
    connection.row_factory = sqlite3.Row
    sources: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in connection.execute(
        """
        SELECT incident_id, source_name, source_record_id, source_url, published_date,
               individuals_affected, raw_json
        FROM incident_sources
        ORDER BY COALESCE(published_date, '9999'), source_record_id
        """
    ):
        sources[row["incident_id"]].append(row)

    rows: list[dict] = []
    evidence: list[dict] = []
    for incident in connection.execute(
        "SELECT incident_id, company_name, incident_date FROM incidents"
    ):
        incident_id = incident["incident_id"]
        fields: dict[str, object] = {}
        candidates: list[dict] = []
        urls: list[str] = []
        affected: list[int] = []
        for source in sources.get(incident_id, []):
            raw = json.loads(source["raw_json"] or "{}")
            for key, value in (raw.get("template_fields") or {}).items():
                if key in TEMPLATE_KEYS and value not in (None, "") and key not in fields:
                    fields[key] = value
            candidates.extend(raw.get("cost_candidates") or [])
            if source["source_url"] not in urls:
                urls.append(source["source_url"])
            if source["individuals_affected"]:
                affected.append(int(source["individuals_affected"]))

        fields.setdefault("company_name", incident["company_name"])
        if incident["incident_date"]:
            fields.setdefault("incident_date", incident["incident_date"])
        if affected:
            fields.setdefault("records_exposed", max(affected))
        fields["source_urls"] = "; ".join(urls)
        fields["incident_id"] = incident_id

        costs, description, used = select_costs(candidates)
        fields.update(costs)
        if description:
            fields["other_costs_description"] = description
        if costs:
            fields["total_known_cost"] = sum(costs.values(), Decimal("0"))
        if fields.get("meets_scraper_filters") not in _FILTER_ORDER:
            fields["meets_scraper_filters"] = meets_scraper_filters(
                fields.get("annual_revenue"), fields.get("country")
            )
        rows.append(fields)

        for index, candidate in enumerate(candidates):
            field = candidate.get("template_field")
            evidence.append(
                {
                    "Incident ID": incident_id,
                    "Company": fields.get("company_name"),
                    "Incident Date": fields.get("incident_date"),
                    "Form": candidate.get("form"),
                    "Filed": candidate.get("filed"),
                    "Source URL": candidate.get("source_url"),
                    "Suggested Column": f"{_LETTER[field]} {_HEADER[field]}" if field else "(not a cost)",
                    "Cost Type": candidate.get("cost_label") or candidate.get("cost_type"),
                    "Amount": candidate.get("amount"),
                    "Operator": candidate.get("operator"),
                    "Amount Type": candidate.get("amount_type"),
                    "Cumulative?": "Yes" if candidate.get("cumulative") else "No",
                    "Net of Insurance?": "Yes" if candidate.get("net_of_insurance") else "No",
                    "Used in Template?": "Yes" if index in used else "No",
                    "Evidence Text": candidate.get("evidence_text"),
                }
            )

    # Yes first, then Unknown, then No; newest incidents first within each group.
    return _newest_first_within_groups(rows), evidence


def select_costs(candidates: list[dict]) -> tuple[dict[str, Decimal], str | None, set[int]]:
    """Pick one value per cost column from extracted candidates (see module doc)."""
    usable = [
        (index, item) for index, item in enumerate(candidates)
        if item.get("template_field") and item.get("operator", "=") in {"=", ">", ">="}
        and item.get("amount") not in (None, "")
    ]
    by_type: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    for index, item in usable:
        by_type[item.get("cost_type", "unallocated")].append((index, item))

    values: dict[str, Decimal] = {}
    used: set[int] = set()
    other = Decimal("0")
    parts: list[str] = []
    for index, item in usable:
        field = item["template_field"]
        if field in SPECIFIC_COST_FIELDS and field not in values:
            same_field = [pair for pair in usable if pair[1]["template_field"] == field]
            chosen_index, chosen = _pick(same_field)
            values[field] = Decimal(str(chosen["amount"]))
            used.add(chosen_index)

    for cost_type in ("notification", "ransom", "restoration", "combined"):
        if by_type.get(cost_type):
            chosen_index, chosen = _pick(by_type[cost_type])
            amount = Decimal(str(chosen["amount"]))
            other += amount
            used.add(chosen_index)
            label = chosen.get("cost_label") or cost_type
            if cost_type == "combined":
                label = f"Combined: {chosen.get('phrase')}"
            parts.append(f"{label} (${amount:,.0f})")

    if by_type.get("unallocated"):
        chosen_index, chosen = _pick(by_type["unallocated"])
        total = Decimal(str(chosen["amount"]))
        itemized = other + sum(
            (value for key, value in values.items() if key != "business_interruption_cost"),
            Decimal("0"),
        )
        if total > itemized:
            remainder = total - itemized
            other += remainder
            used.add(chosen_index)
            if itemized:
                parts.append(f"Unallocated remainder of reported incident costs (${remainder:,.0f} of ${total:,.0f})")
            else:
                parts.append(f"Incident costs, type not stated (${total:,.0f})")

    if other:
        values["other_costs"] = other
    return values, ("; ".join(parts) or None), used


def _pick(pairs: list[tuple[int, dict]]) -> tuple[int, dict]:
    actual = [pair for pair in pairs if pair[1].get("amount_type") != "Estimated"] or pairs
    cumulative = [pair for pair in actual if pair[1].get("cumulative")]
    if cumulative:
        latest = max(str(pair[1].get("filed") or "") for pair in cumulative)
        pool = [pair for pair in cumulative if str(pair[1].get("filed") or "") == latest]
    else:
        pool = actual
    return max(pool, key=lambda pair: Decimal(str(pair[1]["amount"])))


def _newest_first_within_groups(rows: list[dict]) -> list[dict]:
    groups: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        groups[_FILTER_ORDER.get(str(row.get("meets_scraper_filters")), 3)].append(row)
    ordered = []
    for key in sorted(groups):
        ordered.extend(sorted(groups[key], key=lambda row: str(row.get("incident_date") or ""), reverse=True))
    return ordered


def export_template(database_path: str | Path, output_dir: str | Path) -> list[Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    try:
        rows, evidence = build_template(connection)
    finally:
        connection.close()

    csv_path = output / "cyber_incident_template.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([header for _, header, _ in TEMPLATE_COLUMNS])
        for row in rows:
            writer.writerow([_csv_value(row.get(key)) for key in TEMPLATE_KEYS])

    evidence_path = output / "incident_cost_evidence.csv"
    with evidence_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=EVIDENCE_COLUMNS)
        writer.writeheader()
        writer.writerows(evidence)

    xlsx_path = output / "cyber_incident_template.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Incidents"
    sheet.append([header for _, header, _ in TEMPLATE_COLUMNS])
    for row in rows:
        sheet.append([_xlsx_value(key, row.get(key)) for key in TEMPLATE_KEYS])
    evidence_sheet = workbook.create_sheet("Cost Evidence")
    evidence_sheet.append(list(EVIDENCE_COLUMNS))
    for item in evidence:
        evidence_sheet.append([_xlsx_value("amount" if key == "Amount" else key, item.get(key)) for key in EVIDENCE_COLUMNS])
    for worksheet in (sheet, evidence_sheet):
        for cell in worksheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
        worksheet.freeze_panes = "B2"
        for column in worksheet.columns:
            worksheet.column_dimensions[column[0].column_letter].width = 22
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            if TEMPLATE_KEYS[cell.column - 1] in NUMERIC_KEYS and isinstance(cell.value, (int, float)):
                cell.number_format = "#,##0"
    workbook.save(xlsx_path)
    return [csv_path, evidence_path, xlsx_path]


def _csv_value(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value.quantize(Decimal("1")) if value == value.to_integral() else value, "f")
    return value


def _xlsx_value(key: str, value: object) -> object:
    if value in (None, ""):
        return None
    if key in NUMERIC_KEYS or key == "amount":
        try:
            number = Decimal(str(value))
        except Exception:
            return value
        return int(number) if number == number.to_integral() else float(number)
    return value
