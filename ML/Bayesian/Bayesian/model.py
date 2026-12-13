"""Conjugate Bayesian lognormal severity, with explicit synthetic experiment."""
import numpy as np
import pandas as pd
from scipy.stats import invgamma

def fit_predict(losses, rng, draws=50000, mu0=np.log(100000), k0=.25, a0=3., b0=2.):
    x=np.asarray(losses,float)
    if len(x)<2 or not np.all(np.isfinite(x)&(x>0)):
        raise ValueError('Need at least two finite positive complete losses')
    y=np.log(x); n=len(y); mean=y.mean(); var=y.var()
    k=k0+n; mu=(k0*mu0+n*mean)/k; a=a0+n/2
    b=b0+((y-mean)**2).sum()/2+k0*n*(mean-mu0)**2/(2*k)
    v=invgamma.rvs(a,scale=b,size=draws,random_state=rng)
    m=rng.normal(mu,np.sqrt(v/k))
    return np.exp(rng.normal(mean,np.sqrt(var),draws)), np.exp(rng.normal(m,np.sqrt(v)))

def experiment(out):
    rng=np.random.default_rng(42); rows=[]
    for n in [5,10,25,100]:
        for rep in range(100):
            x=rng.lognormal(np.log(150000),1.4,n)
            for method,p in zip(['MLE','Bayesian'],fit_predict(x,rng,10000)):
                rows.append(dict(n=n,rep=rep,method=method,p95=np.quantile(p,.95),p99=np.quantile(p,.99)))
    df=pd.DataFrame(rows); df.to_csv(out/'synthetic_trials.csv',index=False)
    from scipy.stats import norm
    truth=np.exp(np.log(150000)+1.4*norm.ppf(.99))
    df['relative_error_p99']=abs(df.p99/truth-1)
    summary=df.groupby(['n','method']).agg(median_p95=('p95','median'),median_p99=('p99','median'),median_relative_error_p99=('relative_error_p99','median')).reset_index()
    summary.to_csv(out/'synthetic_summary.csv',index=False)
    import matplotlib.pyplot as plt
    for name,g in summary.groupby('method'): plt.plot(g.n,g.median_relative_error_p99,marker='o',label=name)
    plt.xlabel('Synthetic training sample size');plt.ylabel('Median absolute relative error (P99)');plt.legend();plt.tight_layout();plt.savefig(out/'synthetic_tail_error.png');plt.close()
    return summary
