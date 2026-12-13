# Bayesian Cyber Insurance Loss Modeling

The goal of this work is to extend the team's existing MLE model using Bayesian estimation. With limited historical loss data, I want to understand how uncertainty in the model parameters affects predicted losses, especially large losses.

## What the model does

- Compares Bayesian and MLE estimates of positive loss severity.
- Tests how different sample sizes and prior assumptions affect predictions.
- Uses Monte Carlo simulations to explore annual losses and tail risk.
- Estimates potential regulatory exposure using the seven US frameworks in the reference guide.

The sensitivity experiments include 2,560 model evaluations on synthetic data. The preliminary comparison using nine public HIPAA settlements gave mean absolute log errors of 1.0596 (MLE) and 1.0608 (Bayesian). Both models covered eight of the nine observations with nominal 90% predictive intervals. These settlements are not total incident losses, and company eligibility has not been verified.

## Connection to the scraping pipeline

The adapter reads `model_input_wide.csv` and `loss_observations.csv` from the team's existing scraper exports. It fits separate positive loss severity models for Business Interruption, Incident Response, Bricking, Privacy Liability, PCI DSS, Malicious System Failure and Ransomware.

The model uses a lognormal likelihood and a Normal–Inverse-Gamma prior. Exact losses update the posterior directly; upper and lower bounds are handled using censored likelihoods and importance sampling. The outputs include predictive median, P95 and P99, with an MLE comparison for suitable exact-only samples.

Before fitting, copy `approvals_template.csv` and review one observation per incident and category. Mark eligibility and loss verification as `yes` only after checking the US registered address, $10–100M annual revenue at the relevant date, source, currency, loss definition and potential overlap. Record the reasoning in `review_note`. Use a current, model-ready exact loss or a defensible current bound on the category loss. The adapter checks the approval fields but cannot independently verify the reviewer’s decisions. It uses individual observations rather than potentially overlapping wide-export totals. Missing costs are not zero losses.

## Folder structure

| File or folder | Purpose |
|---|---|
| `model.py` | Bayesian and MLE estimation |
| `team_adapter.py` | Integration with the team's exports and category-specific fitting |
| `risk.py` | Annual aggregate loss simulations |
| `regulatory.py` | Regulatory exposure scenarios |
| `pipeline.py` | Historical workbook audit and preprocessing |
| `experiments/` | Sensitivity analysis and preliminary settlement validation |
| `supporting/` | Optional source extraction prototype, not a replacement for the team scraper |
| `tests/` | Automated tests |
| `outputs/` | Results, figures and test logs |
| `PROTOTYPE_NOTES.md` | Additional methodology and assumptions |

## How to run

Run these commands from `ML/Bayesian/`:

```bash
python3 -m pip install -r requirements.txt
python3 -m unittest -v
python3 -m experiments.research
python3 risk.py
python3 -m experiments.real_validation
```

To fit the category models using reviewed scraper exports:

```bash
python3 team_adapter.py --exports /path/to/scraper/exports --approvals /path/to/reviewed_approvals.csv --output team_results
```

The adapter writes `approved_severity.csv`, `approval_audit.csv` and `category_predictions.csv`. The source files are read-only. The approval template is intentionally empty.

## Current status and next steps

All 31 unit tests passed after reorganizing the files. An earlier integration test also used the team's actual import and export functions with three synthetic incidents. The supplied scraper branch did not contain populated production exports, so the category models have not yet been calibrated on the team's real data.

The three prior medians ($30k, $150k and $750k), frequency assumptions and loss caps are illustrative. The exponentiated Student-t predictive distribution has no finite uncapped mean, so expected Bayesian dollar losses are reported for capped scenarios. Regulatory calculations use the supplied 2025 guide and still need legal and methodological review. The optional live scraper was blocked by network restrictions.

The next step is to use reviewed incident data from the team to calibrate the priors and evaluate the models on real losses. Company-specific regression, frequency estimation, category dependence, currency and inflation adjustments, and held-out validation remain open. Categories with fewer than two approved observations are marked insufficient, and even two observations are not enough for reliable calibration.

This contribution is separate from the team's scraping code and does not modify their files.
