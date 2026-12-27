"""Offline tests for the SEC cyber-incident collector and the A-Z template export.

All SEC responses are fixtures shaped like the real endpoints (EDGAR full-text
search, submissions, company facts, archived documents). No network access.
"""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from openpyxl import load_workbook

from cyber_loss_pipeline import sec_text
from cyber_loss_pipeline.collectors import RunContext, SkipSource
from cyber_loss_pipeline.collectors.sec_cyber import (
    SECCyberIncidentCollector,
    _Filing,
    choose_revenue,
    annual_revenues,
    cluster_incidents,
    company_profile,
    name_at,
)
from cyber_loss_pipeline.filters import meets_scraper_filters
from cyber_loss_pipeline.industry import naics_sector_for_sic
from cyber_loss_pipeline.storage import Store
from cyber_loss_pipeline.taxonomy import Taxonomy
from cyber_loss_pipeline.template_export import export_template, select_costs

ROOT = Path(__file__).resolve().parents[1]
TAXONOMY = ROOT / "config" / "taxonomy_mapping.csv"
UA = "Test Researcher test@example.edu"

# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #

ACME, BIGCO, FOREIGN, LARGE = "0000111111", "0000222222", "0000333333", "0000444444"


def hit(cik, name, adsh, document, form, filed, items=(), period=None, state="TN"):
    return {
        "_id": f"{adsh}:{document}",
        "_source": {
            "ciks": [cik], "display_names": [f"{name}  (CIK {cik})"], "adsh": adsh,
            "form": form, "root_forms": [form], "file_date": filed, "period_ending": period,
            "items": list(items), "biz_states": [state], "sics": ["8062"],
        },
    }


EIGHT_K_HITS = [
    hit(ACME, "ACME HEALTH INC", "0000111111-24-000010", "acme-8k.htm", "8-K", "2024-03-08", ["1.05", "9.01"], "2024-03-05"),
    hit(ACME, "ACME HEALTH INC", "0000111111-24-000020", "acme-8ka.htm", "8-K/A", "2024-05-20", ["1.05"], "2024-03-05"),
    hit(BIGCO, "BIGCO CORP", "0000222222-24-000001", "bigco-8k.htm", "8-K", "2024-04-02", ["8.01"], "2024-04-01"),
    hit(BIGCO, "BIGCO CORP", "0000222222-24-000002", "bigco-earn.htm", "8-K", "2024-05-02", ["2.02", "9.01"], "2024-05-01"),
    hit(FOREIGN, "GLOBEX LTD", "0000333333-24-000005", "globex-8k.htm", "8-K", "2024-06-10", ["1.05"], "2024-06-07", state="L3"),
]
PERIODIC_HITS = [
    hit(LARGE, "MEGACORP INC", "0000444444-24-000030", "mega-10q.htm", "10-Q", "2024-08-01", period="2024-06-30"),
]

DOCS = {
    "acme-8k.htm": """<html><body><ix:header>hidden</ix:header>
        <p>Item 1.05 Material Cybersecurity Incidents.</p>
        <p>On March 3, 2024, Acme Health Inc. (the "Company") detected unauthorized access to its network
        by a threat actor who deployed ransomware that encrypted certain systems.</p>
        <p>The Company activated its incident response plan and engaged third-party cybersecurity experts.</p>
        <p>Based on its investigation, the incident affected approximately 1.2 million patients whose names,
        dates of birth and protected health information were accessed. The Company does not believe payment card
        information was involved.</p>
        <p>Item 9.01 Financial Statements and Exhibits.</p>
        <p>Forward-Looking Statements</p><p>A future cyber attack could cost us $90 million.</p></body></html>""",
    "acme-8ka.htm": """<p>Item 1.05 Material Cybersecurity Incidents.</p>
        <p>This amendment updates the Company's disclosure of the cybersecurity incident detected on March 3, 2024.
        To date, the Company has incurred approximately $1.5 million of costs related to the cybersecurity incident.</p>""",
    "bigco-8k.htm": """<p>Item 8.01 Other Events.</p>
        <p>If we experienced a cybersecurity incident, our business could suffer. We maintain cyber insurance.</p>""",
    "globex-8k.htm": """<p>Item 1.05 Material Cybersecurity Incidents.</p>
        <p>On June 1, 2024, Globex Ltd. identified a cybersecurity incident involving unauthorized access to email accounts
        through a phishing campaign.</p>""",
    "mega-10q.htm": """<p>Note 12. Cybersecurity Incident</p>
        <p>In April 2024 we experienced a ransomware attack. We incurred $12.0 million of costs related to the ransomware attack
        during the quarter.</p>""",
    "acme-10q.htm": """<p>PART I</p>
        <p>Revenue of $13.2 million for the quarter.</p>
        <p>As previously disclosed, on March 3, 2024 we detected a ransomware attack (the cybersecurity incident).</p>
        <p>During the six months ended June 30, 2024, we incurred approximately $2.1 million of legal and forensic fees related to the
        cybersecurity incident, and $0.8 million in notification and credit monitoring costs. We estimate lost revenue of $3.5 million
        as a result of the cybersecurity incident. We recorded insurance recoveries of $1.0 million related to the cybersecurity incident.
        Total costs incurred to date related to the cybersecurity incident are $4.4 million.</p>
        <p>Our cyber insurance policy for the cybersecurity incident has a $1 million retention.</p>""",
    "acme-10k.htm": """<p>Item 1. Business</p>
        <p>As of December 31, 2024, we had approximately 420 full-time employees.</p>
        <p>Item 1C. Cybersecurity</p><p>We maintain a cybersecurity program.</p>
        <p>In January 2025 we agreed to pay a civil money penalty of $250,000 to the HHS Office for Civil Rights to resolve
        HIPAA violations related to the cybersecurity incident.</p>
        <p>As of December 31, 2024, total costs incurred to date related to the cybersecurity incident were $5.0 million,
        net of insurance recoveries.</p>""",
}


def submissions(cik, name, state, sic, recent=None, former=None):
    recent = recent or []
    return {
        "cik": cik, "name": name, "sic": sic, "sicDescription": "Hospitals", "tickers": ["ACME"],
        "stateOfIncorporation": "DE", "formerNames": former or [],
        "addresses": {"business": {
            "street1": "1 Main St", "street2": None, "city": "Nashville", "stateOrCountry": state,
            "zipCode": "37201", "stateOrCountryDescription": "TN" if state == "TN" else "ISRAEL",
        }},
        "filings": {"recent": {
            "accessionNumber": [row[0] for row in recent],
            "filingDate": [row[1] for row in recent],
            "reportDate": [row[2] for row in recent],
            "form": [row[3] for row in recent],
            "primaryDocument": [row[4] for row in recent],
        }, "files": []},
    }


def facts(revenues, employees=None):
    entries = [
        {"start": start, "end": end, "val": value, "form": "10-K", "fp": "FY", "filed": filed, "accn": "x"}
        for start, end, value, filed in revenues
    ]
    root = {"us-gaap": {"Revenues": {"units": {"USD": entries}}}}
    if employees:
        root["dei"] = {"EntityNumberOfEmployees": {"units": {"pure": employees}}}
    return {"facts": root}


SUBMISSIONS = {
    ACME: submissions(ACME, "ACME HEALTH INC", "TN", "8062", recent=[
        ("0000111111-25-000003", "2025-03-01", "2024-12-31", "10-K", "acme-10k.htm"),
        ("0000111111-24-000040", "2024-08-09", "2024-06-30", "10-Q", "acme-10q.htm"),
        ("0000111111-24-000020", "2024-05-20", "2024-03-05", "8-K/A", "acme-8ka.htm"),
        ("0000111111-24-000010", "2024-03-08", "2024-03-05", "8-K", "acme-8k.htm"),
        ("0000111111-23-000099", "2023-11-09", "2023-09-30", "10-Q", "old-10q.htm"),
    ], former=[{"name": "ACME HOSPITALS CORP", "from": "2010-01-01T00:00:00.000Z", "to": "2022-06-30T00:00:00.000Z"}]),
    FOREIGN: submissions(FOREIGN, "GLOBEX LTD", "L3", "7372"),
    LARGE: submissions(LARGE, "MEGACORP INC", "TN", "3711", recent=[
        ("0000444444-24-000040", "2024-11-01", "2024-09-30", "10-Q", "mega-q3.htm"),
    ]),
}
FACTS = {
    ACME: facts([
        ("2023-01-01", "2023-12-31", 48_000_000, "2024-03-01"),
        ("2024-01-01", "2024-12-31", 52_000_000, "2025-03-01"),
        ("2024-01-01", "2024-03-31", 13_000_000, "2024-05-01"),  # quarter: ignored
    ]),
    FOREIGN: facts([("2023-07-01", "2024-06-30", 30_000_000, "2024-09-01")]),
    LARGE: facts([("2024-01-01", "2024-12-31", 500_000_000, "2025-02-01")]),
}


class FakeSEC:
    """Answers collector requests from fixtures and records requested URLs."""

    def __init__(self):
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        parsed = urlparse(url)
        if parsed.netloc == "efts.sec.gov":
            query = parse_qs(parsed.query)
            pool = EIGHT_K_HITS if "8-K" in query["forms"][0] else PERIODIC_HITS
            start, end = query["startdt"][0], query["enddt"][0]
            hits = [item for item in pool if start <= item["_source"]["file_date"] <= end]
            return json.dumps({"hits": {"total": {"value": len(hits), "relation": "eq"}, "hits": hits}}).encode()
        if "/submissions/" in url:
            cik = url.rsplit("CIK", 1)[1][:10]
            return json.dumps(SUBMISSIONS[cik]).encode()
        if "/companyfacts/" in url:
            cik = url.rsplit("CIK", 1)[1][:10]
            return json.dumps(FACTS[cik]).encode()
        document = url.rsplit("/", 1)[1]
        if document not in DOCS:
            raise AssertionError(f"Unexpected document request: {url}")
        return DOCS[document].encode()


def make_collector(**kwargs):
    options = dict(
        start_date="2024-01-01", end_date="2024-12-31",
        incident_queries=['"cybersecurity incident"'],
        periodic_queries=['"related to the ransomware attack"'],
        request_delay=0, cache_dir=None,
    )
    options.update(kwargs)
    return SECCyberIncidentCollector(UA, **options)


def run_collector(**kwargs):
    collector = make_collector(**kwargs)
    fake = FakeSEC()
    with patch.object(SECCyberIncidentCollector, "_get_bytes", side_effect=fake):
        records = list(collector.collect())
    return collector, records, fake


# --------------------------------------------------------------------------- #
# Collector
# --------------------------------------------------------------------------- #


class SECCyberCollectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.collector, cls.records, cls.fake = run_collector()
        cls.by_company = {}
        for record in cls.records:
            cls.by_company.setdefault(record.company_name, []).append(record)

    def test_incident_first_discovery_and_rejection_of_non_incidents(self):
        self.assertEqual(set(self.by_company), {"ACME HEALTH INC", "GLOBEX LTD", "MEGACORP INC"})
        # Bigco: one 8.01 risk-factor filing rejected by text, one 2.02 filing rejected by item code.
        self.assertEqual(self.collector.skipped_rows, 2)
        self.assertFalse(any("bigco-earn.htm" in url for url in self.fake.urls))
        # No company data is requested for the company without an incident.
        self.assertFalse(any(BIGCO in url for url in self.fake.urls if "data.sec.gov" in url))

    def test_filings_of_one_incident_share_one_incident_key(self):
        acme = self.by_company["ACME HEALTH INC"]
        self.assertEqual(
            sorted(record.raw["raw"]["form"] for record in acme), ["10-K", "10-Q", "8-K", "8-K/A"]
        )
        self.assertEqual(len({record.incident_key for record in acme}), 1)
        self.assertEqual({record.incident_date for record in acme}, {"2024-03-03"})

    def test_incident_and_company_fields_for_the_template(self):
        record = next(r for r in self.by_company["ACME HEALTH INC"] if r.raw["raw"]["form"] == "8-K")
        fields = record.raw["template_fields"]
        self.assertEqual(fields["industry"], "Health Care and Social Assistance")
        self.assertEqual(fields["naics_code"], "62")
        self.assertEqual(fields["registered_address"], "1 Main St, Nashville, TN 37201")
        self.assertEqual((fields["state"], fields["country"]), ("TN", "USA"))
        self.assertEqual(fields["annual_revenue"], "52000000")  # FY2024 contains March 2024
        self.assertEqual(fields["employees"], 420)  # from the follow-up 10-K text
        self.assertEqual(fields["meets_scraper_filters"], "Yes")
        self.assertEqual(fields["records_exposed"], 1_200_000)
        self.assertEqual(fields["types_records_exposed"], "PII, PHI")  # PCI is negated
        self.assertEqual(fields["attack_type"], "Ransomware")
        self.assertEqual(record.individuals_affected, 1_200_000)
        self.assertEqual(record.losses, ())  # the 8-K's forward-looking $90 million is excluded

    def test_followup_costs_are_review_candidates(self):
        ten_q = next(r for r in self.by_company["ACME HEALTH INC"] if r.raw["raw"]["form"] == "10-Q")
        types = {(c["cost_type"], c["amount"]) for c in ten_q.raw["cost_candidates"]}
        self.assertIn(("combined", "2100000"), types)
        self.assertIn(("notification", "800000"), types)
        self.assertIn(("business_interruption", "3500000"), types)
        self.assertIn(("insurance_recovery", "1000000"), types)
        self.assertIn(("unallocated", "4400000"), types)
        amounts = {c["amount"] for c in ten_q.raw["cost_candidates"]}
        self.assertNotIn("13200000", amounts)  # quarterly revenue
        self.assertEqual(sum(1 for c in ten_q.raw["cost_candidates"] if c["amount"] == "1000000"), 1)  # retention skipped
        self.assertTrue(all(loss.review_status == "needs_review" for loss in ten_q.losses))
        self.assertTrue(all(loss.classification_confidence == "Low" for loss in ten_q.losses))
        self.assertEqual(len(ten_q.losses), 4)  # the insurance recovery is not a loss
        ten_k = next(r for r in self.by_company["ACME HEALTH INC"] if r.raw["raw"]["form"] == "10-K")
        self.assertTrue(ten_k.raw["raw"]["item_1c_present"])
        self.assertEqual(ten_k.raw["template_fields"]["regulations_fined_under"], "HIPAA (HHS OCR)")
        net = next(c for c in ten_k.raw["cost_candidates"] if c["amount"] == "5000000")
        self.assertEqual(net["cost_type"], "unallocated")
        self.assertTrue(net["net_of_insurance"])

    def test_filters_mark_rows_without_dropping_them(self):
        globex = self.by_company["GLOBEX LTD"][0].raw["template_fields"]
        self.assertEqual(globex["country"], "ISRAEL")
        self.assertEqual(globex["meets_scraper_filters"], "No")
        self.assertEqual(globex["attack_type"], "Phishing")
        mega = self.by_company["MEGACORP INC"]
        self.assertEqual(mega[0].raw["template_fields"]["meets_scraper_filters"], "No")
        # Out-of-scope company: no follow-up filings are downloaded.
        self.assertFalse(any("mega-q3.htm" in url for url in self.fake.urls))
        self.assertEqual(len(mega), 1)

    def test_repeated_runs_give_identical_records(self):
        _, again, _ = run_collector()
        self.assertEqual(
            [(r.source_record_id, r.incident_key, r.raw) for r in self.records],
            [(r.source_record_id, r.incident_key, r.raw) for r in again],
        )

    def test_from_config_requires_user_agent(self):
        with self.assertRaises(SkipSource):
            SECCyberIncidentCollector.from_config({}, RunContext(environment={}))
        collector = SECCyberIncidentCollector.from_config(
            {"start_date": "2020-01-01", "use_cache": False}, RunContext(environment={"SEC_USER_AGENT": UA})
        )
        self.assertIsNone(collector.cache_dir)

    def test_full_text_search_window_is_split_when_results_are_capped(self):
        collector = make_collector()
        calls = []

        def fake(url):
            query = parse_qs(urlparse(url).query)
            calls.append((query["startdt"][0], query["enddt"][0]))
            total = 10_000 if query["startdt"][0] == "2024-01-01" and query["enddt"][0] == "2024-01-31" else 1
            return json.dumps({"hits": {"total": {"value": total}, "hits": [] if total > 1 else [
                hit(ACME, "ACME", f"adsh-{len(calls)}", "a.htm", "8-K", query["startdt"][0], ["1.05"])
            ]}}).encode()

        with patch.object(SECCyberIncidentCollector, "_get_bytes", side_effect=fake):
            hits = list(collector._search('"x"', ("8-K",), __import__("datetime").date(2024, 1, 1), __import__("datetime").date(2024, 1, 31)))
        self.assertEqual(calls[0], ("2024-01-01", "2024-01-31"))
        self.assertEqual(len(calls), 3)  # whole window, then two halves
        self.assertEqual(len(hits), 2)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


class SECHelperTests(unittest.TestCase):
    def test_revenue_for_incident_year_or_nearest(self):
        revenues = annual_revenues(FACTS[ACME])
        self.assertEqual(sorted(revenues), ["2023-12-31", "2024-12-31"])
        chosen, basis = choose_revenue(revenues, "2023-06-15")
        self.assertEqual(chosen["value"], 48_000_000)
        self.assertIn("contains incident date", basis)
        chosen, basis = choose_revenue(revenues, "2026-02-01")
        self.assertEqual(chosen["end"], "2024-12-31")
        self.assertIn("Nearest fiscal year", basis)
        self.assertEqual(choose_revenue({}, "2024-01-01"), (None, None))

    def test_company_name_at_the_time_of_the_incident(self):
        self.assertEqual(name_at(SUBMISSIONS[ACME], "2021-05-01"), "ACME HOSPITALS CORP")
        self.assertEqual(name_at(SUBMISSIONS[ACME], "2024-05-01"), "ACME HEALTH INC")

    def test_missing_company_data_stays_blank(self):
        profile = company_profile({"name": "X"}, {}, "2024-01-01", "0000000001")
        self.assertIsNone(profile["annual_revenue"])
        self.assertIsNone(profile["country"])
        self.assertEqual(profile["meets_scraper_filters"], "Unknown")

    def test_filter_rule(self):
        self.assertEqual(meets_scraper_filters("10000000", "USA"), "Yes")
        self.assertEqual(meets_scraper_filters("100000000", "USA"), "Yes")
        self.assertEqual(meets_scraper_filters("100000001", "USA"), "No")
        self.assertEqual(meets_scraper_filters("50000000", "CANADA"), "No")
        self.assertEqual(meets_scraper_filters(None, "USA"), "Unknown")
        self.assertEqual(meets_scraper_filters("5000000", None), "No")

    def test_sic_to_naics_sector(self):
        self.assertEqual(naics_sector_for_sic("8062"), ("62", "Health Care and Social Assistance"))
        self.assertEqual(naics_sector_for_sic("5812")[0], "72")
        self.assertEqual(naics_sector_for_sic("6798")[0], "53")
        self.assertEqual(naics_sector_for_sic("7372")[0], "51")
        self.assertEqual(naics_sector_for_sic(None), (None, None))

    def test_clustering_separates_incidents_far_apart(self):
        def filing(accession, form, filed, kind="8k", incident=None):
            return _Filing(accession, ACME, form, filed, filed, ("1.05",), "ACME", kind, incident_date=incident)

        incidents = cluster_incidents([
            filing("a1", "8-K", "2022-01-10"),
            filing("a2", "8-K/A", "2022-09-01"),
            filing("b1", "8-K", "2024-03-08"),
            filing("p1", "10-Q", "2024-08-09", kind="periodic"),
            filing("p2", "10-Q", "2019-05-01", kind="periodic", incident="2019-02-01"),
        ])
        groups = sorted(sorted(f.accession for f in incident.filings) for incident in incidents)
        self.assertEqual(groups, [["a1", "a2"], ["b1", "p1"], ["p2"]])

    def test_risk_factor_language_is_not_an_incident(self):
        self.assertFalse(sec_text.describes_incident(
            "If we experienced a cybersecurity incident, our business could be harmed."
        ))
        self.assertTrue(sec_text.describes_incident(
            "On May 2, 2024, the Company detected a cybersecurity incident."
        ))

    def test_cost_extraction_skips_bounds_policy_terms_and_revenue(self):
        text = (
            "Costs related to the cybersecurity incident were less than $1 million. "
            "Our insurance policy for the cyber incident has a $2 million deductible. "
            "Revenue of $40 million was reported in the quarter of the cyber attack."
        )
        costs = sec_text.extract_costs(text)
        self.assertEqual([(c["amount"], c["operator"]) for c in costs], [("1000000", "<")])


class TemplateCostSelectionTests(unittest.TestCase):
    def test_latest_cumulative_wins_and_amounts_are_not_summed_across_filings(self):
        candidates = [
            {"cost_type": "legal", "template_field": "legal_costs", "amount": "1000000", "operator": "=",
             "amount_type": "Actual / incurred", "cumulative": True, "filed": "2024-05-01"},
            {"cost_type": "legal", "template_field": "legal_costs", "amount": "1500000", "operator": "=",
             "amount_type": "Actual / incurred", "cumulative": True, "filed": "2024-08-01"},
            {"cost_type": "legal", "template_field": "legal_costs", "amount": "9000000", "operator": "<",
             "amount_type": "Actual / incurred", "cumulative": False, "filed": "2024-08-01"},
            {"cost_type": "insurance_recovery", "template_field": None, "amount": "500000", "operator": "=",
             "amount_type": "Actual / incurred", "cumulative": False, "filed": "2024-08-01"},
        ]
        values, description, used = select_costs(candidates)
        self.assertEqual(values, {"legal_costs": 1500000})
        self.assertIsNone(description)
        self.assertEqual(used, {1})


# --------------------------------------------------------------------------- #
# End to end: collector -> SQLite -> A-Z template
# --------------------------------------------------------------------------- #


class TemplateExportTests(unittest.TestCase):
    def test_template_row_for_an_incident(self):
        _, records, _ = run_collector()
        taxonomy = Taxonomy.from_csv(TAXONOMY)
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "db.sqlite"
            with Store(database) as store:
                for record in records:
                    store.upsert(record, taxonomy)
                review_count = store.connection.execute("SELECT COUNT(*) FROM review_queue").fetchone()[0]
                ready = store.connection.execute("SELECT COUNT(*) FROM loss_observations WHERE model_ready = 1").fetchone()[0]
            self.assertGreater(review_count, 0)
            self.assertEqual(ready, 0)  # heuristic amounts are never model-ready by themselves

            paths = export_template(database, tmp)
            with open(paths[0], newline="", encoding="utf-8") as handle:
                rows = list(csv.reader(handle))
            header, body = rows[0], rows[1:]
            self.assertEqual(header[0], "Company Name")
            self.assertEqual(header[25], "Meets Scraper Filters?")
            self.assertEqual(len(header), 27)  # A-Z plus the helper incident ID
            self.assertEqual(len(body), 3)
            acme = dict(zip(header, body[0]))  # "Yes" rows come first
            self.assertEqual(acme["Company Name"], "ACME HEALTH INC")
            self.assertEqual(acme["Meets Scraper Filters?"], "Yes")
            self.assertEqual(acme["Incident Date"], "2024-03-03")
            self.assertEqual(acme["Business Interruption Cost ($)"], "3500000")
            self.assertEqual(acme["Legal Costs ($)"], "")  # combined legal+forensic goes to Other
            self.assertEqual(acme["Fines & Penalties Paid ($)"], "250000")
            self.assertEqual(acme["Regulation(s) Fined Under (e.g. GDPR, NYDFS)"], "HIPAA (HHS OCR)")
            # Other = notification 0.8 + combined 2.1 + remainder of the latest to-date total 5.0
            self.assertEqual(acme["Other Costs ($) (per Coverage Cost Mapping)"], "4750000")
            self.assertIn("Combined: Forensic / incident response, Legal", acme["Other Costs: Description"])
            self.assertEqual(acme["Total Known Incident Cost ($)"], "8500000")
            self.assertEqual(acme["Source URL(s)"].count("https://www.sec.gov/Archives/"), 4)

            with open(paths[1], newline="", encoding="utf-8") as handle:
                evidence = list(csv.DictReader(handle))
            self.assertTrue(any(row["Cost Type"].startswith("Insurance recovery") and row["Used in Template?"] == "No" for row in evidence))
            workbook = load_workbook(paths[2])
            self.assertEqual(workbook.sheetnames, ["Incidents", "Cost Evidence"])
            self.assertEqual(workbook["Incidents"]["G2"].value, 52000000)


if __name__ == "__main__":
    unittest.main()
