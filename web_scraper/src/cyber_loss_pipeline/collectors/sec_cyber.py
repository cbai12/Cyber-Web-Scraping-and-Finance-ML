"""SEC EDGAR cyber-incident collector (incident first, then company data).

Follows the project principle: start from companies that actually disclosed a
cyber incident, and only then look up company data for those companies.

1. Discover incident filings with EDGAR full-text search (efts.sec.gov):
   * 8-K / 8-K/A filings: Item 1.05 "Material Cybersecurity Incidents"
     (required since Dec 18, 2023) and earlier or voluntary disclosures under
     Item 8.01 / 7.01. 8-Ks are kept only when the item code is relevant and the
     text narrates an actual incident (risk-factor boilerplate is rejected).
   * 10-K / 10-Q filings whose text ties costs to an incident ("costs related to
     the cybersecurity incident"), which catches companies that never filed an 8-K.
2. Group filings into incidents per company (CIK + date proximity).
3. For each incident company only: SEC submissions (name at the time, business
   address, SIC, ticker) and XBRL company facts (revenue for the incident year).
4. Follow-up 10-Q / 10-K filings after the incident: cost amounts, employees.
5. Yield one ``SourceRecord`` per filing, all sharing the incident key, with
   ``template_fields`` and ``cost_candidates`` for the A-Z template export.

Every extracted amount is a review candidate (``needs_review``), never model-ready
by itself. Filters (revenue $10mn-$100mn, USA) are evaluated and written to the
template's column Z; rows are never dropped because of them.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request

from .. import sec_text
from ..filters import PRIORITY_START_DATE, US_STATE_CODES, meets_scraper_filters
from ..industry import naics_sector_for_sic
from ..models import SourceRecord
from ..normalization import stable_identifier
from .base import STAGE_INCIDENT_LIST, Collector, SkipSource, register
from .http import fetch_bytes

SOURCE_NAME = "sec_cyber_incidents"
EFTS_URL = "https://efts.sec.gov/LATEST/search-index"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
PROJECT_ROOT = Path(__file__).resolve().parents[3]  # web_scraper/

EIGHT_K_FORMS = ("8-K", "8-K/A")
PERIODIC_FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A", "10-KT")
INCIDENT_ITEMS = ("1.05", "8.01", "7.01")

DEFAULT_INCIDENT_QUERIES = (
    '"Material Cybersecurity Incidents"',
    '"cybersecurity incident"',
    '"cyber incident"',
    '"cyberattack"',
    '"cyber attack"',
    '"ransomware"',
    '"data security incident"',
    '"network security incident"',
)
DEFAULT_PERIODIC_QUERIES = (
    '"related to the cybersecurity incident"',
    '"related to the cyber incident"',
    '"related to the ransomware attack"',
    '"in connection with the cybersecurity incident"',
    '"associated with the cybersecurity incident"',
    '"as a result of the cybersecurity incident"',
)

_REVENUE_TAGS = (
    ("us-gaap", "Revenues"),
    ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax"),
    ("us-gaap", "SalesRevenueNet"),
    ("us-gaap", "SalesRevenueGoodsNet"),
    ("us-gaap", "SalesRevenueServicesNet"),
    ("us-gaap", "RevenuesNetOfInterestExpense"),
    ("ifrs-full", "Revenue"),
)
_ANNUAL_FORMS = ("10-K", "10-K/A", "10-KT", "20-F", "40-F")
_EFTS_PAGE = 100
_EFTS_MAX = 10_000
_MAX_RESPONSE_BYTES = 40_000_000


@dataclass
class _Filing:
    accession: str
    cik: str
    form: str
    filed: str
    report_date: str | None
    items: tuple[str, ...]
    display_name: str
    kind: str  # "8k" | "periodic" | "followup"
    files: set[str] = field(default_factory=set)
    matched_queries: set[str] = field(default_factory=set)
    body: str = ""
    incident_date: str | None = None

    @property
    def date_key(self) -> str:
        return self.incident_date or self.report_date or self.filed

    def url(self, document: str) -> str:
        return ARCHIVES_URL.format(
            cik=int(self.cik), accession=self.accession.replace("-", ""), document=document
        )

    @property
    def documents(self) -> list[str]:
        # Main document first, exhibits (ex99...) after.
        return sorted(self.files, key=lambda name: (name.lower().startswith("ex") or "ex99" in name.lower(), name))


@dataclass
class _Incident:
    cik: str
    filings: list[_Filing] = field(default_factory=list)

    @property
    def anchor(self) -> _Filing:
        return min(self.filings, key=lambda item: (item.filed, item.accession))

    @property
    def incident_date(self) -> str | None:
        eight_ks = [item for item in self.filings if item.kind == "8k"]
        parsed = [item.incident_date for item in eight_ks if item.incident_date]
        if parsed:
            return min(parsed)
        reported = [item.report_date for item in eight_ks if item.report_date]
        if reported:
            return min(reported)
        parsed = [item.incident_date for item in self.filings if item.incident_date]
        return min(parsed) if parsed else None

    @property
    def reference_date(self) -> str:
        return self.incident_date or self.anchor.filed


@register(SOURCE_NAME)
class SECCyberIncidentCollector(Collector):
    """Discover cyber incidents in SEC filings, then enrich only those companies."""

    stage = STAGE_INCIDENT_LIST

    @classmethod
    def from_config(cls, source, context) -> "SECCyberIncidentCollector":
        user_agent = context.environment.get("SEC_USER_AGENT", "")
        if not user_agent.strip() or "@" not in user_agent:
            raise SkipSource("Set SEC_USER_AGENT to a descriptive name and contact email.")
        cache_dir = source.get("cache_dir", "data/raw/sec_cache")
        cache_path = Path(cache_dir)
        if not cache_path.is_absolute():
            cache_path = PROJECT_ROOT / cache_path
        return cls(
            user_agent,
            start_date=source.get("start_date", PRIORITY_START_DATE),
            end_date=source.get("end_date"),
            incident_queries=source.get("incident_queries", DEFAULT_INCIDENT_QUERIES),
            periodic_queries=source.get("periodic_queries", DEFAULT_PERIODIC_QUERIES),
            followup_months=int(source.get("followup_months", 24)),
            max_followup_filings=int(source.get("max_followup_filings", 10)),
            followup_scope=source.get("followup_scope", "in_scope"),
            window_months=int(source.get("window_months", 3)),
            in_scope_only=bool(source.get("in_scope_only", False)),
            cache_dir=cache_path if source.get("use_cache", True) else None,
        )

    def __init__(
        self,
        user_agent: str,
        *,
        start_date: str = PRIORITY_START_DATE,
        end_date: str | None = None,
        incident_queries=DEFAULT_INCIDENT_QUERIES,
        periodic_queries=DEFAULT_PERIODIC_QUERIES,
        followup_months: int = 24,
        max_followup_filings: int = 10,
        followup_scope: str = "in_scope",
        window_months: int = 3,
        in_scope_only: bool = False,
        cache_dir: Path | None = None,
        timeout: int = 60,
        request_delay: float = 0.12,
    ) -> None:
        if not user_agent.strip() or "@" not in user_agent:
            raise ValueError("SEC_USER_AGENT must include a descriptive name and contact email")
        if followup_scope not in {"in_scope", "all", "none"}:
            raise ValueError("followup_scope must be 'in_scope', 'all' or 'none'")
        self.user_agent = user_agent.strip()
        self.start_date = date.fromisoformat(start_date)
        self.end_date = date.fromisoformat(end_date) if end_date else datetime.now(timezone.utc).date()
        self.incident_queries = tuple(incident_queries)
        self.periodic_queries = tuple(periodic_queries)
        self.followup_months = followup_months
        self.max_followup_filings = max_followup_filings
        self.followup_scope = followup_scope
        self.window_months = max(1, window_months)
        self.in_scope_only = in_scope_only
        self.cache_dir = cache_dir
        self.timeout = timeout
        self.request_delay = request_delay
        self.skipped_rows = 0  # discovered filings rejected as not describing an incident
        self.stats: dict[str, int] = {}
        self._company_cache: dict[str, tuple[Mapping, Mapping]] = {}

    # ------------------------------------------------------------------ #
    # Main flow
    # ------------------------------------------------------------------ #

    def collect(self) -> Iterator[SourceRecord]:
        self.skipped_rows = 0
        self.stats = {"discovered_filings": 0, "incident_filings": 0, "incidents": 0, "followup_filings": 0}
        discovered = self.discover()
        self.stats["discovered_filings"] = len(discovered)

        events: list[_Filing] = []
        for filing in sorted(discovered.values(), key=lambda item: (item.filed, item.accession)):
            if filing.kind == "8k" and not _relevant_items(filing.items):
                self.skipped_rows += 1
                continue
            if self.in_scope_only and not self._could_be_in_scope(filing):
                self.stats["out_of_scope_filings"] = self.stats.get("out_of_scope_filings", 0) + 1
                continue
            text = "\n".join(self._get_text(filing.url(name)) for name in filing.documents)
            body = sec_text.incident_text(text) if filing.kind == "8k" else _incident_paragraphs(text)
            if not ("1.05" in filing.items or sec_text.describes_incident(body)):
                self.skipped_rows += 1
                continue
            filing.body = body
            filing.incident_date = sec_text.incident_date(body, filing.filed)
            events.append(filing)
        self.stats["incident_filings"] = len(events)

        incidents = cluster_incidents(events, self.followup_months)
        self.stats["incidents"] = len(incidents)
        for incident in incidents:
            yield from self._incident_records(incident)

    def _could_be_in_scope(self, filing: _Filing) -> bool:
        """False when no fiscal year near the filing can pass the revenue / USA filter."""
        submissions, facts = self._company(filing.cik)
        filed = date.fromisoformat(filing.filed)
        low, high = _add_months(filed, -48).isoformat(), _add_months(filed, 24).isoformat()
        revenues = annual_revenues(facts)
        near = [item for end, item in revenues.items() if low <= end <= high] or list(revenues.values())
        country = company_profile(submissions, {}, filing.filed, filing.cik)["country"]
        if not near:
            return meets_scraper_filters(None, country) != "No"
        return any(meets_scraper_filters(item["value"], country) != "No" for item in near)

    def discover(self) -> dict[str, _Filing]:
        found: dict[str, _Filing] = {}
        plans = [(query, EIGHT_K_FORMS, "8k") for query in self.incident_queries]
        plans += [(query, PERIODIC_FORMS, "periodic") for query in self.periodic_queries]
        for query, forms, kind in plans:
            for window_start, window_end in _windows(self.start_date, self.end_date, self.window_months):
                for hit in self._search(query, forms, window_start, window_end):
                    filing = _filing_from_hit(hit, kind)
                    if filing is None or filing.form not in forms:
                        continue
                    existing = found.setdefault(filing.accession, filing)
                    existing.files |= filing.files
                    existing.matched_queries.add(query)
        return found

    def _incident_records(self, incident: _Incident) -> Iterator[SourceRecord]:
        submissions, facts = self._company(incident.cik)
        profile = company_profile(submissions, facts, incident.reference_date, incident.cik)
        incident_fields = _incident_fields(incident)

        followups: list[tuple[_Filing, str]] = []
        scope_ok = self.followup_scope == "all" or (
            self.followup_scope == "in_scope" and profile["meets_scraper_filters"] != "No"
        )
        if scope_ok:
            followups = self._followups(incident, submissions)
            if profile["employees"] is None:
                for filing, text in followups:
                    if filing.form.startswith("10-K"):
                        count = sec_text.employee_count(text)
                        if count:
                            profile["employees"] = count
                            profile["employees_basis"] = f"{filing.form} filed {filing.filed} (text)"
                            break

        incident_key = stable_identifier(SOURCE_NAME, incident.cik, incident.anchor.accession)
        company_name = profile["company_name"] or incident.anchor.display_name
        event = f"{company_name} cyber incident ({incident.incident_date or 'date not stated'})"
        primary = {filing.accession for filing in incident.filings}

        for filing in incident.filings:
            yield self._record(filing, filing.body, incident, incident_key, event, profile, incident_fields)
        for filing, text in followups:
            if filing.accession in primary:
                continue
            body = _incident_paragraphs(text)
            if not body:
                continue
            self.stats["followup_filings"] += 1
            yield self._record(filing, body, incident, incident_key, event, profile, incident_fields, text)

    def _record(
        self,
        filing: _Filing,
        body: str,
        incident: _Incident,
        incident_key: str,
        event: str,
        profile: dict,
        incident_fields: dict,
        full_text: str | None = None,
    ) -> SourceRecord:
        document = filing.documents[0]
        url = filing.url(document)
        costs = sec_text.extract_costs(body)
        for cost in costs:
            cost.update({"form": filing.form, "filed": filing.filed, "source_url": url})
        regulations = sorted(
            {reg for cost in costs if cost["cost_type"] == "fines" for reg in sec_text.regulations_mentioned(cost["evidence_text"])}
        )
        template_fields = {key: profile[key] for key in _PROFILE_TEMPLATE_KEYS}
        if filing.kind in {"8k", "periodic"}:
            template_fields.update(incident_fields)
        else:
            template_fields["incident_date"] = incident_fields["incident_date"]
        if regulations:
            template_fields["regulations_fined_under"] = "; ".join(regulations)

        losses = [
            {
                "amount": cost["amount"],
                "currency": "USD",
                "reported_term": cost["cost_label"],
                "evidence_text": cost["evidence_text"],
                "evidence_locator": f"{filing.form} filed {filing.filed}, {document}",
                "observation_date": filing.filed,
                "period_end": filing.report_date if filing.kind == "followup" else None,
                "operator": cost["operator"],
                "amount_type": cost["amount_type"],
                "cumulative": cost["cumulative"],
                "review_status": "needs_review",
                "classification_confidence": "Low",
            }
            for cost in costs
            if cost["template_field"]  # insurance recoveries are not losses
        ]
        features = {
            "company_cik": incident.cik,
            "ticker": profile["ticker"],
            "publicly_traded": True,
            "industry": profile["industry"],
            "industry_code": profile["sic_code"],
            "naics_code": profile["naics_code"],
            "revenue": profile["annual_revenue"],
            "revenue_currency": "USD" if profile["annual_revenue"] else None,
            "revenue_period": profile["revenue_period_end"],
            "revenue_fy_minus_1": profile["revenue_fy_minus_1"],
            "revenue_fy_minus_2": profile["revenue_fy_minus_2"],
            "employees": profile["employees"],
            "location": profile["location"],
            "country": profile["country"],
            "state_or_province": profile["state"],
            "as_of_date": incident.reference_date,
            "source_url": FACTS_URL.format(cik=incident.cik),
        }
        raw = {
            "cik": incident.cik,
            "form": filing.form,
            "accession_number": filing.accession,
            "filing_date": filing.filed,
            "report_date": filing.report_date,
            "items": list(filing.items),
            "documents": filing.documents,
            "role": {"8k": "incident disclosure", "periodic": "incident cost disclosure", "followup": "follow-up filing"}[filing.kind],
            "matched_queries": sorted(filing.matched_queries),
            "incident_anchor_accession": incident.anchor.accession,
            "revenue_basis": profile["revenue_basis"],
            "employees_basis": profile["employees_basis"],
            "sic_description": profile["sic_description"],
            "state_of_incorporation": profile["state_of_incorporation"],
            "item_1c_present": sec_text.has_item_1c(full_text) if full_text and filing.form.startswith("10-K") else None,
            "incident_excerpt": body[:1500],
        }
        return SourceRecord.from_mapping(
            {
                "source_name": SOURCE_NAME,
                "source_record_id": filing.accession,
                "incident_key": incident_key,
                "source_url": url,
                "company_name": profile["company_name"] or filing.display_name,
                "event": event,
                "incident_type": incident_fields["attack_type"],
                "incident_date": incident.incident_date,
                "published_date": filing.filed,
                "individuals_affected": incident_fields["records_exposed"] if filing.kind != "followup" else None,
                "company_features": features,
                "losses": losses,
                "template_fields": template_fields,
                "cost_candidates": costs,
                "raw": raw,
            }
        )

    # ------------------------------------------------------------------ #
    # SEC endpoints
    # ------------------------------------------------------------------ #

    def _search(self, query: str, forms, start: date, end: date) -> Iterator[Mapping]:
        offset = 0
        while True:
            params = {
                "q": query,
                # Base forms only: EDGAR includes amendments automatically, but a listed
                # "/A" form is treated as "amendments only" and drops every original.
                "forms": ",".join(form for form in forms if not form.endswith("/A")),
                "dateRange": "custom",
                "startdt": start.isoformat(),
                "enddt": end.isoformat(),
            }
            if offset:
                params["from"] = str(offset)
            payload = self._get_json(f"{EFTS_URL}?{urlencode(params)}")
            hits_root = payload.get("hits") or {}
            total = (hits_root.get("total") or {}).get("value", 0)
            if offset == 0 and total >= _EFTS_MAX and end > start:
                # Too many results for one query window: split it in half.
                middle = start + (end - start) / 2
                yield from self._search(query, forms, start, middle)
                yield from self._search(query, forms, middle + timedelta(days=1), end)
                return
            hits = hits_root.get("hits") or []
            yield from hits
            offset += len(hits)
            if not hits or offset >= min(total, _EFTS_MAX):
                return

    def _company(self, cik: str) -> tuple[Mapping, Mapping]:
        if cik not in self._company_cache:
            submissions = self._get_json(f"{SUBMISSIONS_URL}CIK{cik}.json")
            try:
                facts = self._get_json(FACTS_URL.format(cik=cik))
            except RuntimeError:
                facts = {}  # companies without XBRL facts (HTTP 404)
            self._company_cache[cik] = (submissions, _slim_facts(facts))
        return self._company_cache[cik]

    def _followups(self, incident: _Incident, submissions: Mapping) -> list[tuple[_Filing, str]]:
        start = date.fromisoformat(incident.reference_date)
        end = _add_months(start, self.followup_months)
        rows = self._filing_rows(submissions, start, end)
        selected = []
        for row in rows:
            if row["form"] not in PERIODIC_FORMS or not row["primaryDocument"]:
                continue
            filed = date.fromisoformat(row["filingDate"])
            if start < filed <= end:
                selected.append(row)
        selected.sort(key=lambda row: (row["filingDate"], row["accessionNumber"]))
        results = []
        for row in selected[: self.max_followup_filings]:
            filing = _Filing(
                accession=row["accessionNumber"],
                cik=incident.cik,
                form=row["form"],
                filed=row["filingDate"],
                report_date=row.get("reportDate") or None,
                items=(),
                display_name=str(submissions.get("name") or ""),
                kind="followup",
                files={row["primaryDocument"]},
            )
            results.append((filing, self._get_text(filing.url(row["primaryDocument"]))))
        return results

    def _filing_rows(self, submissions: Mapping, start: date, end: date) -> list[dict]:
        blocks = [submissions.get("filings", {}).get("recent", {})]
        for extra in submissions.get("filings", {}).get("files", []) or []:
            if extra.get("filingTo", "9999") >= start.isoformat() and extra.get("filingFrom", "0000") <= end.isoformat():
                blocks.append(self._get_json(SUBMISSIONS_URL + extra["name"]))
        rows = []
        for block in blocks:
            names = ("accessionNumber", "filingDate", "reportDate", "form", "primaryDocument")
            columns = {name: block.get(name, []) for name in names}
            for index in range(len(columns["accessionNumber"])):
                rows.append({name: (columns[name][index] if index < len(columns[name]) else None) for name in names})
        return rows

    def _get_json(self, url: str) -> Mapping:
        try:
            value = json.loads(self._get_bytes(url))
        except json.JSONDecodeError as exc:
            raise ValueError(f"SEC returned invalid JSON for {url}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"SEC returned an unexpected JSON object for {url}")
        return value

    def _get_text(self, url: str) -> str:
        """Visible text of an archived filing document."""
        cache_file = None
        payload = None
        if self.cache_dir is not None and "/Archives/" in url:
            # Archived filing documents never change, so they are cached on disk.
            cache_file = self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".html.gz")
            if cache_file.exists():
                payload = gzip.decompress(cache_file.read_bytes())
        if payload is None:
            payload = self._get_bytes(url)
            if cache_file is not None:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_bytes(gzip.compress(payload))
        return sec_text.html_to_text(payload.decode("utf-8", errors="replace"))

    def _get_bytes(self, url: str) -> bytes:
        time.sleep(self.request_delay)  # SEC fair access: at most 10 requests per second
        request = Request(url, headers={"User-Agent": self.user_agent, "Accept-Encoding": "identity"})
        return fetch_bytes(request, timeout=self.timeout, max_bytes=_MAX_RESPONSE_BYTES)


# ---------------------------------------------------------------------- #
# Pure helpers (unit-tested without network access)
# ---------------------------------------------------------------------- #

_PROFILE_TEMPLATE_KEYS = (
    "company_name", "industry", "naics_code", "registered_address", "state", "country",
    "annual_revenue", "employees", "meets_scraper_filters",
)


def _slim_facts(facts: Mapping) -> dict:
    """Keep only the XBRL tags used here (full company facts can be tens of MB)."""
    wanted = {*_REVENUE_TAGS, ("us-gaap", "InterestAndDividendIncomeOperating"),
              ("us-gaap", "NoninterestIncome"), ("dei", "EntityNumberOfEmployees")}
    root = facts.get("facts") or {}
    slim: dict[str, dict] = {}
    for taxonomy, tag in wanted:
        if tag in (root.get(taxonomy) or {}):
            slim.setdefault(taxonomy, {})[tag] = root[taxonomy][tag]
    return {"facts": slim}


def _relevant_items(items: tuple[str, ...]) -> bool:
    # Very old 8-K full-text records can lack item metadata; let the text decide.
    return not items or any(item in INCIDENT_ITEMS for item in items)


def _filing_from_hit(hit: Mapping, kind: str) -> _Filing | None:
    source = hit.get("_source") or {}
    hit_id = str(hit.get("_id") or "")
    accession, _, document = hit_id.partition(":")
    accession = source.get("adsh") or accession
    ciks = source.get("ciks") or []
    if not accession or not document or not ciks:
        return None
    file_type = str(source.get("file_type") or "").upper()
    if kind == "8k" and file_type and not file_type.startswith(("8-K", "EX-99")):
        return None  # merger / credit agreements etc.: contract boilerplate, not disclosures
    names = source.get("display_names") or [""]
    return _Filing(
        accession=accession,
        cik=str(ciks[0]).zfill(10),
        form=str(source.get("form") or source.get("root_forms", [""])[0]),
        filed=str(source.get("file_date") or ""),
        report_date=source.get("period_ending") or None,
        items=tuple(str(item) for item in (source.get("items") or [])),
        display_name=_clean_display_name(str(names[0])),
        kind=kind,
        files={document},
    )


def _clean_display_name(value: str) -> str:
    # "MARINEMAX INC  (HZO)  (CIK 0001057060)" -> "MARINEMAX INC"
    return value.split("(")[0].strip() or value


def cluster_incidents(events: list[_Filing], followup_months: int = 24) -> list[_Incident]:
    """Group incident filings by company and date.

    8-Ks within 120 days of each other are one incident; an 8-K/A joins the
    closest earlier incident within a year. A 10-K/10-Q mention joins the
    company's latest incident that started before it (within the follow-up
    window); otherwise it starts its own incident.
    """
    by_cik: dict[str, list[_Filing]] = {}
    for event in events:
        by_cik.setdefault(event.cik, []).append(event)

    incidents: list[_Incident] = []
    for cik, filings in by_cik.items():
        clusters: list[_Incident] = []
        for filing in sorted((f for f in filings if f.kind == "8k"), key=lambda f: (f.date_key, f.filed)):
            day = date.fromisoformat(filing.date_key)
            limit = 365 if filing.form.endswith("/A") else 120
            target = None
            for cluster in clusters:
                start = date.fromisoformat(cluster.reference_date)
                if abs((day - start).days) <= limit and (target is None or start > date.fromisoformat(target.reference_date)):
                    target = cluster
            if target is None:
                target = _Incident(cik)
                clusters.append(target)
            target.filings.append(filing)

        for filing in sorted((f for f in filings if f.kind == "periodic"), key=lambda f: (f.filed, f.accession)):
            filed = date.fromisoformat(filing.filed)
            own = date.fromisoformat(filing.incident_date) if filing.incident_date else None
            target = None
            for cluster in clusters:
                start = date.fromisoformat(cluster.reference_date)
                if own is not None:
                    fits = abs((own - start).days) <= 120
                else:
                    fits = start <= filed <= _add_months(start, followup_months)
                if fits and (target is None or start > date.fromisoformat(target.reference_date)):
                    target = cluster
            if target is None:
                target = _Incident(cik)
                clusters.append(target)
            target.filings.append(filing)
        incidents.extend(clusters)
    return sorted(incidents, key=lambda item: (item.reference_date, item.cik))


def _incident_fields(incident: _Incident) -> dict:
    texts = [filing.body for filing in incident.filings if filing.kind == "8k"] or [
        filing.body for filing in incident.filings
    ]
    combined = "\n".join(texts)
    data_types = sec_text.data_types_exposed(combined)
    return {
        "incident_date": incident.incident_date,
        "attack_type": sec_text.attack_type(combined),
        "records_exposed": sec_text.records_exposed(combined),
        "types_records_exposed": ", ".join(data_types) or None,
    }


def _incident_paragraphs(text: str) -> str:
    """Paragraphs of a 10-Q/10-K that narrate the incident or tie costs to it."""
    keep = []
    for paragraph in text.split("\n"):
        if sec_text.CYBER_EVENT.search(paragraph) and (
            "$" in paragraph or sec_text.describes_incident(paragraph)
        ):
            keep.append(paragraph)
    return "\n".join(keep)


def company_profile(submissions: Mapping, facts: Mapping, reference_date: str, cik: str) -> dict:
    """Company-level template fields as of the incident (or nearest) date."""
    sic = _text(submissions.get("sic"))
    naics_code, sector = naics_sector_for_sic(sic)
    address = (submissions.get("addresses") or {}).get("business") or {}
    state_code = (_text(address.get("stateOrCountry")) or "").upper() or None
    if state_code in US_STATE_CODES:
        country, state = "USA", state_code
    elif state_code:
        country = _text(address.get("stateOrCountryDescription")) or state_code
        state = None
    elif address.get("isForeignLocation") == 0:
        country, state = "USA", None
    else:
        country, state = None, None
    street = ", ".join(
        part for part in (_text(address.get("street1")), _text(address.get("street2")), _text(address.get("city"))) if part
    )
    zip_code = _text(address.get("zipCode"))
    tail = " ".join(part for part in (state_code if state else _text(address.get("stateOrCountryDescription")), zip_code) if part)
    registered_address = ", ".join(part for part in (street, tail) if part) or None
    location = ", ".join(part for part in (_text(address.get("city")), state or country) if part) or None

    revenues = annual_revenues(facts)
    chosen, basis = choose_revenue(revenues, reference_date)
    prior = sorted((end for end in revenues if chosen and end < chosen["end"]), reverse=True)
    employees, employees_basis = _employees_from_facts(facts, reference_date)
    revenue_value = str(chosen["value"]) if chosen else None

    return {
        "company_name": name_at(submissions, reference_date),
        "ticker": next(iter(submissions.get("tickers") or []), None),
        "industry": sector,
        "naics_code": naics_code,
        "sic_code": sic,
        "sic_description": _text(submissions.get("sicDescription")),
        "state_of_incorporation": _text(submissions.get("stateOfIncorporation")),
        "registered_address": registered_address,
        "state": state,
        "country": country,
        "location": location,
        "annual_revenue": revenue_value,
        "revenue_period_end": chosen["end"] if chosen else None,
        "revenue_basis": basis,
        "revenue_fy_minus_1": str(revenues[prior[0]]["value"]) if len(prior) > 0 else None,
        "revenue_fy_minus_2": str(revenues[prior[1]]["value"]) if len(prior) > 1 else None,
        "employees": employees,
        "employees_basis": employees_basis,
        "meets_scraper_filters": meets_scraper_filters(revenue_value, country),
        "cik": cik,
    }


def name_at(submissions: Mapping, reference_date: str) -> str | None:
    for former in submissions.get("formerNames") or []:
        start = str(former.get("from") or "")[:10]
        end = str(former.get("to") or "")[:10]
        if start and end and start <= reference_date <= end:
            return _text(former.get("name"))
    return _text(submissions.get("name"))


def annual_revenues(facts: Mapping) -> dict[str, dict]:
    """Fiscal-year revenue by period end date, as originally reported.

    Per tag the earliest filing wins, so later recasts (e.g. discontinued
    operations) do not replace the size the company had at the time. Across tags
    a reported "Revenues" total wins, else the largest value, because the
    narrower tags can cover only part of revenue. Lenders often report no total: there, interest and dividend income
    plus noninterest income is used.
    """
    root = facts.get("facts") or {}

    def by_end(taxonomy: str, tag: str) -> dict[str, dict]:
        first: dict[str, dict] = {}
        units = ((root.get(taxonomy) or {}).get(tag) or {}).get("units") or {}
        for entry in units.get("USD", []):
            start, end, value = entry.get("start"), entry.get("end"), entry.get("val")
            if not (start and end) or value is None or entry.get("form") not in _ANNUAL_FORMS:
                continue
            if not 300 <= (date.fromisoformat(end) - date.fromisoformat(start)).days <= 400:
                continue
            filed = entry.get("filed", "")
            if end not in first or filed < first[end]["filed"]:
                first[end] = {
                    "start": start, "end": end, "value": Decimal(str(value)), "tag": tag,
                    "filed": filed, "accn": entry.get("accn"),
                }
        return first

    best: dict[str, dict] = {}
    candidates = [by_end(taxonomy, tag) for taxonomy, tag in _REVENUE_TAGS]
    interest = by_end("us-gaap", "InterestAndDividendIncomeOperating")
    other = by_end("us-gaap", "NoninterestIncome")
    candidates.append({
        end: {**item, "value": item["value"] + (other[end]["value"] if end in other else 0),
              "tag": "InterestAndDividendIncomeOperating + NoninterestIncome"}
        for end, item in interest.items()
    })
    for group in candidates:
        for end, item in group.items():
            if end not in best or item["value"] > best[end]["value"]:
                best[end] = item
    # A reported "Revenues" total beats larger tags, which can be gross of allowances.
    best.update(candidates[0])
    return best


def choose_revenue(revenues: dict[str, dict], reference_date: str) -> tuple[dict | None, str | None]:
    """Revenue for the fiscal year containing the incident, else the nearest year."""
    if not revenues:
        return None, None
    day = date.fromisoformat(reference_date)
    containing = [item for item in revenues.values() if item["start"] <= reference_date <= item["end"]]
    if containing:
        item = max(containing, key=lambda value: value["end"])
        return item, f"Fiscal year {item['start']} to {item['end']} (contains incident date); XBRL {item['tag']}"
    item = min(
        revenues.values(),
        key=lambda value: min(abs((date.fromisoformat(value["end"]) - day).days), abs((date.fromisoformat(value["start"]) - day).days)),
    )
    gap = min(abs((date.fromisoformat(item["end"]) - day).days), abs((date.fromisoformat(item["start"]) - day).days))
    return item, f"Nearest fiscal year {item['start']} to {item['end']} ({gap} days from incident date); XBRL {item['tag']}"


def _employees_from_facts(facts: Mapping, reference_date: str) -> tuple[int | None, str | None]:
    root = facts.get("facts") or {}
    units = ((root.get("dei") or {}).get("EntityNumberOfEmployees") or {}).get("units") or {}
    entries = [entry for values in units.values() for entry in values if entry.get("val") is not None and entry.get("end")]
    if not entries:
        return None, None
    day = date.fromisoformat(reference_date)
    entry = min(entries, key=lambda item: abs((date.fromisoformat(item["end"]) - day).days))
    return int(entry["val"]), f"XBRL dei:EntityNumberOfEmployees as of {entry['end']}"


def _windows(start: date, end: date, months: int) -> Iterator[tuple[date, date]]:
    current = start
    while current <= end:
        nxt = _add_months(current, months)
        yield current, min(end, nxt - timedelta(days=1))
        current = nxt


def _add_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    for candidate_day in (day.day, 30, 29, 28):
        try:
            return date(year, month, candidate_day)
        except ValueError:
            continue
    raise ValueError(day)


def _neg(filed: str) -> str:
    # Sort helper: later filing dates first.
    return "".join(chr(255 - ord(char)) for char in filed)


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
