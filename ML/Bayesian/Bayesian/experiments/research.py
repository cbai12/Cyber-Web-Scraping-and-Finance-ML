"""Reproducible severity experiments. Synthetic data only; no empirical validation implied."""
import numpy as np
import pandas as pd
from scipy.stats import norm, t, lognorm
from pathlib import Path

# Proper bounded predictive model: cap losses at a scenario-specific amount.
# This is a modeling scenario, not a claim that losses cannot exceed revenue.
def posterior(x, mu0, k0=.25, a0=3., b0=2.):
    y=np.log(np.asarray(x,float)); n=len(y); m=y.mean(); k=k0+n
    return (k0*mu0+n*m)/k, k, a0+n/2, b0+((y-m)**2).sum()/2+k0*n*(m-mu0)**2/(2*k)

def predict(x, method, cap, prior, grid):
    y=np.log(x)
    if method=='MLE': z=norm.ppf(grid,y.mean(),max(y.std(),1e-9))
    else:
        m,k,a,b=posterior(x,*prior); z=t.ppf(grid,2*a,loc=m,scale=np.sqrt(b*(k+1)/(a*k)))
    return np.exp(np.minimum(z,np.log(cap)))

def metrics(pred, truth, grid):
    return {**{f'p{int(q*100)}':float(np.interp(q,grid,pred)) for q in [.5,.95,.99]},'mean_capped':pred.mean(),'p99_error':abs(np.interp(.99,grid,pred)/np.interp(.99,grid,truth)-1),'quantile_mae':np.mean(abs(pred-truth))/truth.mean()}

def run(out):
    rng=np.random.default_rng(2026); grid=(np.arange(2000)+.5)/2000; rows=[]
    priors={'weak':(np.log(150000),.25,3.,2.),'low':(np.log(30000),2.,3.,2.),'high':(np.log(750000),2.,3.,2.)}
    for scenario in ['lognormal','mixture']:
      for n in [5,10,25,100]:
       cap=30e6
       truth_sample=rng.lognormal(np.log(150000),1.4,200000)
       if scenario=='mixture': truth_sample*=np.where(rng.random(len(truth_sample))<.08,20,1)
       truth=np.quantile(np.minimum(truth_sample,cap),grid)
       for rep in range(80):
        x=rng.lognormal(np.log(150000),1.4,n)
        if scenario=='mixture': x*=np.where(rng.random(n)<.08,20,1)
        for method,prior in [('MLE',priors['weak'])]+list(priors.items()):
         pred=predict(x,method,cap,prior,grid)
         rows.append(dict(scenario=scenario,n=n,rep=rep,method=method,**metrics(pred,truth,grid)))
    df=pd.DataFrame(rows);df.to_csv(out/'sensitivity_trials.csv',index=False)
    summary=df.groupby(['scenario','n','method']).agg(p99_error=('p99_error','median'),quantile_mae=('quantile_mae','median'),mean_capped=('mean_capped','median')).reset_index();summary.to_csv(out/'sensitivity_summary.csv',index=False)
    import matplotlib.pyplot as plt
    for scenario,g in summary.groupby('scenario'):
      for method,h in g.groupby('method'):plt.plot(h.n,h.p99_error,marker='o',label=method)
      plt.xlabel('Training observations');plt.ylabel('Median relative P99 error');plt.legend();plt.tight_layout();plt.savefig(out/f'sensitivity_{scenario}.png');plt.close()
    return summary
if __name__=='__main__': print(run(Path('outputs')).to_string(index=False))
