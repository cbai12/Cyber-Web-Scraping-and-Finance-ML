"""Scenario-based annual aggregate risk, not fitted incident frequency."""
import numpy as np
import pandas as pd
from pathlib import Path
from experiments.research import posterior

def annual(losses, frequency, cap, seed=42, years=50000):
    rng=np.random.default_rng(seed);m,k,a,b=posterior(losses,np.log(150000));v=1/rng.gamma(a,1/b,years);mu=rng.normal(m,np.sqrt(v/k));counts=rng.poisson(frequency,years);idx=np.repeat(np.arange(years),counts);severity=np.exp(np.minimum(rng.normal(mu[idx],np.sqrt(v[idx])),np.log(cap)));totals=np.bincount(idx,weights=severity,minlength=years);q=np.quantile(totals,.99)
    return dict(frequency=frequency,cap=cap,expected_annual_loss=totals.mean(),var95=np.quantile(totals,.95),var99=q,tail_mean=totals[totals>=q].mean(),probability_zero=(totals==0).mean())
if __name__=='__main__':
 x=np.random.default_rng(7).lognormal(np.log(150000),1.4,25);pd.DataFrame([annual(x,f,c) for f in [.1,.5,1,2] for c in [10e6,30e6,100e6]]).to_csv(Path('outputs')/'annual_scenarios.csv',index=False)
