"""Regression tests for problems found in the first live SEC run (Dec 2026)."""

from datetime import date
from urllib.parse import parse_qs, urlsplit

from cyber_loss_pipeline import sec_text
from cyber_loss_pipeline.collectors import sec_cyber


def _collector():
    return sec_cyber.SECCyberIncidentCollector("Test test@example.com", request_delay=0)


def _fact(value, filed="2025-03-01"):
    return {"start": "2024-01-01", "end": "2024-12-31", "val": value, "form": "10-K", "filed": filed}


def _facts(**tags):
    return {"facts": {"us-gaap": {tag: {"units": {"USD": rows}} for tag, rows in tags.items()}}}


def _revenue(**tags):
    return int(sec_cyber.annual_revenues(_facts(**tags))["2024-12-31"]["value"])


def test_search_sends_base_forms_only(monkeypatch):
    # EDGAR treats a listed "/A" form as "amendments only".
    urls = []
    collector = _collector()
    monkeypatch.setattr(collector, "_get_json", lambda url: urls.append(url) or {"hits": {}})
    list(collector._search("x", sec_cyber.EIGHT_K_FORMS, date(2024, 1, 1), date(2024, 3, 31)))
    assert parse_qs(urlsplit(urls[0]).query)["forms"] == ["8-K"]


def test_contract_exhibits_are_ignored():
    def hit(file_type):
        source = {"adsh": "1", "ciks": ["1"], "form": "8-K", "file_date": "2024-01-01", "file_type": file_type}
        return {"_id": "1:a.htm", "_source": source}

    assert sec_cyber._filing_from_hit(hit("EX-2.1"), "8k") is None
    assert sec_cyber._filing_from_hit(hit("EX-99.1"), "8k") is not None
    assert sec_cyber._filing_from_hit(hit("8-K"), "8k") is not None


def test_negated_contract_language_is_not_an_incident():
    assert not sec_text.describes_incident("None of the Company has experienced any unauthorized access.")
    assert sec_text.describes_incident("On May 1, 2024, the Company experienced a ransomware attack.")


def test_revenue_keeps_originally_reported_value():
    assert _revenue(Revenues=[_fact(900), _fact(100, "2026-03-01")]) == 900


def test_bank_revenue_is_interest_plus_noninterest_income():
    tags = {
        "RevenueFromContractWithCustomerExcludingAssessedTax": [_fact(4)],
        "InterestAndDividendIncomeOperating": [_fact(30)],
        "NoninterestIncome": [_fact(10)],
    }
    assert _revenue(**tags) == 40


def test_reported_total_beats_gross_revenue_tag():
    gross = "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert _revenue(Revenues=[_fact(24)], **{gross: [_fact(53)]}) == 24


def test_size_prefilter(monkeypatch):
    collector = _collector()
    address = {"addresses": {"business": {"stateOrCountry": "NY"}}}
    filing = sec_cyber._Filing("1", "1", "8-K", "2025-02-01", None, (), "X", "8k")
    for value, expected in ((50_000_000, True), (5_000_000_000, False)):
        monkeypatch.setattr(collector, "_company", lambda cik, v=value: (address, _facts(Revenues=[_fact(v)])))
        assert collector._could_be_in_scope(filing) is expected
