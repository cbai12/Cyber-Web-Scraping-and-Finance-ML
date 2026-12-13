"""Read-only adapter for the scrapers branch export contract.
Explicit incident/category approval is required; wide totals alone are unsafe.
"""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import t, norm
from scipy.special import logsumexp

CATEGORIES = ('Business Interruption','Incident Response','Bricking','Privacy Liability','PCI DSS','Malicious System Failure','Ransomware')

def read_csv(path, columns):
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = set(columns)-set(df.columns)
    if missing: raise ValueError(f'{path}: missing {sorted(missing)}')
    return df

def adapt(folder, approvals):
    folder=Path(folder)
    wide=read_csv(folder/'model_input_wide.csv',['incident_id','company_name','revenue','revenue_currency','country',*CATEGORIES])
    obs=read_csv(folder/'loss_observations.csv',['observation_id','incident_id','category','amount','currency','operator','model_ready','current_snapshot'])
    approved=read_csv(approvals,['incident_id','category','observation_id','eligible_verified','loss_verified','review_note'])
    if wide.incident_id.duplicated().any() or obs.observation_id.duplicated().any() or approved.duplicated(['incident_id','category']).any():
        raise ValueError('Duplicate IDs or multiple approvals for an incident/category')
    w=wide.set_index('incident_id'); o=obs.set_index('observation_id'); rows=[]; audit=[]
    for a in approved.to_dict('records'):
        i,c,k=a['incident_id'],a['category'],a['observation_id']; reason='accepted'
        if i not in w.index or k not in o.index or c not in CATEGORIES: reason='unknown ID or category'
        elif a['eligible_verified']!='yes' or a['loss_verified']!='yes' or not a['review_note'].strip(): reason='manual verification required'
        else:
            x,y=w.loc[i],o.loc[k]; revenue=pd.to_numeric(x.revenue,errors='coerce'); amount=pd.to_numeric(y.amount,errors='coerce')
            if x.country.strip().lower() not in {'us','usa','united states','united states of america'} or x.revenue_currency!='USD' or not 1e7<=revenue<=1e8: reason='outside or unknown cohort'
            elif y.incident_id!=i or y.category!=c or y.currency!='USD' or y.current_snapshot!='1': reason='observation mismatch or stale/non-USD'
            elif not np.isfinite(amount) or amount<=0 or y.operator not in {'=','<','<=','>','>='}: reason='not a positive exact or bounded severity'
            elif y.operator=='=' and y.model_ready!='1': reason='exact observation not model ready'
            else: rows.append(dict(incident_id=i,category=c,amount=float(amount),operator=y.operator,observation_id=k,company_name=x.company_name,revenue=float(revenue)))
        audit.append(dict(incident_id=i,category=c,observation_id=k,status=reason))
    return pd.DataFrame(rows,columns=['incident_id','category','amount','operator','observation_id','company_name','revenue']),pd.DataFrame(audit,columns=['incident_id','category','observation_id','status'])

def fit_category(data, seed=42, draws=200000, prior_median=150000):
    """Exact conjugate update followed by importance weighting for censored losses.
    Positive severity conditional on a loss; no frequency or zero-loss inference.
    """
    from scipy.stats import invgamma
    exact=np.log(data.loc[data.operator=='=','amount'].to_numpy(float)); n=len(exact)
    k0=.25; mu0=np.log(prior_median); a0=3.; b0=2.; k=k0+n
    mean=exact.mean() if n else mu0
    mu=(k0*mu0+n*mean)/k; a=a0+n/2
    b=b0+np.sum((exact-mean)**2)/2+k0*n*(mean-mu0)**2/(2*k)
    rng=np.random.default_rng(seed); v=invgamma.rvs(a,scale=b,size=draws,random_state=rng); m=rng.normal(mu,np.sqrt(v/k)); s=np.sqrt(v)
    lw=np.zeros(draws)
    for r in data.loc[data.operator!='='].itertuples():
        z=(np.log(r.amount)-m)/s
        lw+=norm.logcdf(z) if r.operator in {'<','<='} else norm.logsf(z)
    weights=np.exp(lw-logsumexp(lw)); ess=1/np.sum(weights**2)
    if not np.isfinite(ess) or ess<1000: return {'status':'importance weights unstable','ess':ess,'n_exact':n,'n_bounded':len(data)-n}
    idx=rng.choice(draws,size=50000,p=weights); pred=rng.normal(m[idx],s[idx]); q=np.quantile(pred,[.5,.95,.99]); result=dict(status='exploratory',n_exact=n,n_bounded=len(data)-n,ess=ess,p50=np.exp(q[0]),p95=np.exp(q[1]),p99=np.exp(q[2]))
    if n>=2 and len(data)==n and exact.std()>0:
        for p in [.5,.95,.99]: result[f'mle_p{int(p*100)}']=np.exp(exact.mean()+exact.std()*norm.ppf(p))
    return result

def run(folder, approvals, output):
    data,audit=adapt(folder,approvals); output=Path(output); output.mkdir(parents=True,exist_ok=True)
    data.to_csv(output/'approved_severity.csv',index=False); audit.to_csv(output/'approval_audit.csv',index=False)
    results=[]
    for c in CATEGORIES:
        g=data[data.category==c]
        if len(g)<2: results.append(dict(category=c,status='insufficient observations',n=len(g))); continue
        for prior in [30000,150000,750000]: results.append(dict(category=c,n=len(g),prior_median=prior,**fit_category(g,prior_median=prior)))
    pd.DataFrame(results).to_csv(output/'category_predictions.csv',index=False)
    return results

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--exports',required=True); p.add_argument('--approvals',required=True); p.add_argument('--output',default='team_results'); a=p.parse_args(); print(run(a.exports,a.approvals,a.output))
