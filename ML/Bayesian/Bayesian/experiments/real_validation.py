"""Exploratory leave-one-out validation of settlement severity only, not target-population validation."""
from pathlib import Path
import numpy as np
import pandas as pd
from model import fit_predict

def run(out):
    df=pd.read_csv(out/'public_cases.csv'); rows=[]
    for i,row in df.iterrows():
        train=df.drop(i).settlement_usd.to_numpy(); actual=row.settlement_usd
        for name,p in zip(['MLE','Bayesian'],fit_predict(train,np.random.default_rng(42+i),100000)):
            lo,med,hi=np.quantile(p,[.05,.5,.95]); rows.append(dict(company=row.company,method=name,actual=actual,p05=lo,median=med,p95=hi,absolute_log_error=abs(np.log(med/actual)),covered=lo<=actual<=hi))
    r=pd.DataFrame(rows);r.to_csv(out/'public_case_validation.csv',index=False)
    r.groupby('method').agg(mean_absolute_log_error=('absolute_log_error','mean'),interval_coverage=('covered','mean')).to_csv(out/'public_case_summary.csv')
if __name__=='__main__':run(Path(__file__).resolve().parents[1]/'outputs')
