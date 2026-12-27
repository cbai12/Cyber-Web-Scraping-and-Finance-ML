# SEC EDGAR cyber incident collector (`sec_cyber_incidents`)

Source 3 of the research plan: publicly traded US company cyber disclosures in
SEC Forms 8-K (Item 1.05) and 10-K / 10-Q.

Code: `src/cyber_loss_pipeline/collectors/sec_cyber.py` (collector),
`sec_text.py` (text extraction), `filters.py` (scraper filters),
`industry.py` (SIC to NAICS sector), `template_export.py` (A-Z template).

## How it works (incident first)

1. **Find incidents.** EDGAR full-text search (`efts.sec.gov`) over the configured
   phrases, quarter by quarter from `start_date`:
   - 8-K / 8-K/A: kept only for Item **1.05** (Material Cybersecurity Incidents,
     required since Dec 18, 2023) or Items **8.01 / 7.01** (voluntary and
     pre-2023 disclosures), and only if the text narrates an actual incident.
     Risk-factor sentences ("if we experienced a cyber incident...") are rejected.
   - 10-K / 10-Q: phrases that tie costs to an incident ("costs related to the
     cybersecurity incident"). This finds companies that never filed an 8-K.
2. **Group into incidents** per CIK: 8-Ks within 120 days are one incident; an
   8-K/A joins the closest earlier incident within a year; a 10-K/10-Q joins the
   latest incident before it (within `followup_months`).
3. **Company data, for incident companies only**: SEC submissions (name at the
   time of the incident, business address, SIC, ticker) and XBRL company facts
   (revenue for the fiscal year containing the incident, else the nearest year).
4. **Follow-up 10-Q / 10-K** filings after the incident (up to
   `max_followup_filings` within `followup_months`): cost amounts, employee
   count (10-K text), Item 1C presence. With `followup_scope = "in_scope"`, only
   for companies whose filter result is Yes or Unknown.
5. Each filing becomes one source record sharing the incident key.

## What it fills in the template

| Col | Field | Source |
|---|---|---|
| A | Company Name | SEC conformed name valid at the incident date |
| B, C | Industry, NAICS | SIC code mapped to the 20 NAICS sectors (approximate at the edges) |
| D, E, F | Address, State, Country | Business address (principal executive office) |
| G | Annual Revenue | XBRL revenue, fiscal year of the incident or nearest |
| H | # Employees | XBRL `dei:EntityNumberOfEmployees`, else 10-K text |
| I, J | Records stored, types | Rarely disclosed: left blank |
| K, L | Records exposed, types | 8-K text ("approximately 1.2 million individuals", PII/PHI/PCI keywords; negated mentions skipped) |
| M-R, T | Costs | Dollar amounts near cost keywords in 8-K / 10-Q / 10-K text |
| S | Regulations | Regulator names in sentences with fines |
| W | Incident Date | Earliest date in the sentences that narrate the incident, else the 8-K event date |
| X | Attack Type | Keywords (ransomware, BEC, phishing, vendor breach, ...) |
| Y | Source URLs | Every filing used |
| Z | Meets Scraper Filters? | Yes / No / Unknown (revenue $10mn-$100mn and USA); rows are never dropped |

## Cost columns: read this before using them

Extracted amounts are **unverified heuristics**. Each one is stored as a
`needs_review` loss observation (never model-ready by itself) and listed in
`incident_cost_evidence.csv` with the sentence it came from. Rules for the
template values:

- upper bounds ("less than $1 million") are not used; incurred amounts are
  preferred over estimates;
- per cost type: the latest "to date" figure, otherwise the largest single
  figure. Amounts are never summed across filings, so a cost repeated in
  several 10-Qs is not double counted (values are a lower bound);
- an amount naming several types ("legal and forensic fees of $2.1 million")
  goes to Other Costs (T) with a description;
- an unallocated "total costs incurred" larger than the itemized costs adds the
  remainder to T; business interruption is not counted against that total;
- insurance recoveries are listed as evidence but never counted as costs.

## Running

```bash
export SEC_USER_AGENT="Your Name your.email@georgetown.edu"
python -m cyber_loss_pipeline --mode weekly
```

The first run downloads every candidate filing, which can take a while (SEC allows
10 requests per second; the collector waits 0.12 s between requests). Archived
documents are cached in `data/raw/sec_cache/`, so later runs only re-query search
results and company data. Outputs in `data/processed/`:
`cyber_incident_template.csv` / `.xlsx` (A-Z, plus helper column AA = incident
ID), and `incident_cost_evidence.csv`.

## Known limits

- First full live run: Dec 20, 2026 (2016 to date, about 35 minutes with
  parallel downloads; this collector downloads one file at a time, so expect longer).
  Of 72 "Yes" or "Unknown" rows, fewer than half were real, distinct, in-scope
  incidents: **review every row against its
  filing**. Common errors: risk-factor or forward-looking text read as an incident,
  one incident split into several rows, and follow-up filings of the same attack.
- Filings that report "in thousands" are not rescaled ("$3,000" can mean $3 million).
- Incidents described only by month or year ("in July 2021") get no incident date, so
  revenue can come from the wrong fiscal year.
- With `in_scope_only = true`, companies that cannot pass the filter are skipped
  before download, so they do not appear as "No" rows.
- Companies that disclosed an incident only in a press release, never in an SEC
  filing, are not found here (other sources cover them).
- The SIC-to-NAICS sector mapping is approximate for SIC 73 (business services);
  correct by hand if needed. If the Industries tab uses different sector names,
  edit `NAICS_SECTORS` in `industry.py`.
- USA = 50 states + DC (EDGAR state code). US territories count as not USA.
- The older `sec_edgar` collector (CIK list, recent filings only) is unchanged.
  It writes under a different source name, so don't run both on the same
  companies or their incidents will be duplicated.
