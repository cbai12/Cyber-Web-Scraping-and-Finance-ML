# Cyber Insurance Loss Modeling

## Overview

This research extension explores financial losses from cybersecurity incidents when historical data is limited. It combines data collection, statistical modeling, Monte Carlo simulation and regulatory exposure estimation.

## Data collection and preprocessing

The target dataset covers US companies with annual revenue between $10 million and $100 million across 20 industries. Fields include company name, industry, registered address, revenue, employees, stored and exposed records (PII, PCI, PHI), business interruption, legal, forensic, PR, hardware and regulatory costs, applicable regulations and source URLs.

The pipeline audits the supplied workbooks and organizes available information. Missing costs are not treated as zero. Advisen tables contain aggregated historical losses, not individual incident records. The supplied incident template does not contain genuine populated incidents.

The scraping module extracts candidate revenue, employee, exposure and fine information from supplied public HTTPS URLs, retaining source URLs, hashes and timestamps. Live execution was attempted but blocked by DNS restrictions. Candidates require manual verification.

## Statistical modeling

The project compares lognormal maximum likelihood estimation (MLE) with Bayesian estimation that accounts for parameter uncertainty. Sensitivity experiments use synthetic lognormal and contaminated mixture data, four sample sizes, 80 repetitions and four estimators, totaling 2,560 evaluations. Prior centers ($30k, $150k and $750k) are illustrative, not calibrated.

Monte Carlo simulations explore annual aggregate losses, expected capped losses, 95th and 99th percentiles and tail risk. The Bayesian predictive log-loss follows a Student-t distribution; exponentiating it gives an infinite theoretical uncapped mean. Expected losses are therefore reported under explicit caps. Frequency assumptions and caps are illustrative, not validated forecasts or policy limits.

## Regulatory exposure

The regulatory module implements seven US frameworks from the supplied reference guide: FTC, SEC, HIPAA, OCC, CCPA, BIPA and NYDFS. It uses 2025 reference coefficients and modeling assumptions, not independently verified law. NYDFS normalization is an explicit interpretation of an inconsistent printed equation. CCPA civil damages and regulatory penalties are separate tracks; check overlap before combining them. Applicability is not automatically determined.

## Preliminary empirical validation

Nine publicly documented federal HIPAA settlements totaling $2,827,250 were collected through manual web research. A separate state settlement for Comstar is recorded separately to avoid confusing incidents with enforcement actions. None of the nine cases has been verified to meet both revenue and registered-address requirements. Affected people are not necessarily record counts, and settlements are not total cyber losses.

Leave-one-out settlement prediction produced the following results:

| Metric | MLE | Bayesian |
|---|---:|---:|
| Mean absolute log error | 1.0596 | 1.0608 |
| 90% predictive interval coverage | 88.9% | 88.9% |

The results are exploratory; nine selected positive settlements cannot establish population performance. The Bayesian prior has not been calibrated to settlements.

## Project structure

| File | Purpose |
|---|---|
| `pipeline.py` | Data preprocessing and validation |
| `model.py` | MLE and Bayesian estimation |
| `experiments/expand.py` | Statistical experiments |
| `experiments/research.py` | Sensitivity analysis |
| `risk.py` | Annual aggregate loss simulations |
| `regulatory.py` | Regulatory exposure calculations |
| `supporting/evidence.py` | Web scraping and source extraction |
| `experiments/real_validation.py` | Empirical validation |
| `test_pipeline.py`, `test_extended.py`, `test_regulatory.py` | Automated tests |
| `outputs/` | Data, figures, logs and results |

## Installation and execution

```bash
pip install numpy pandas scipy matplotlib openpyxl requests beautifulsoup4
python pipeline.py --input /path/to/source/workbooks --output outputs
python -m experiments.research
python risk.py
python -m experiments.real_validation
python -m unittest -v
```

To attempt live collection, supply public HTTPS URLs (one per line) in `supporting/urls.txt` and run `python -m supporting.evidence supporting/urls.txt`. Respect site terms and robots rules. The original source workbooks are not bundled. The earlier prototype passed 21 tests; the reorganized integration package passes 31.

## Next steps

- Expand individual incident data across the target industries and verify company eligibility.
- Collect financial losses beyond regulatory settlements and resolve duplicates.
- Test live scraping and verify extracted fields.
- Calibrate priors and incident frequencies and validate on a larger dataset.
- Verify regulatory calculations and applicability.
- Review code and integrate with the existing team interfaces on a feature branch.

This is a standalone research prototype. No upstream repository files have been modified.
