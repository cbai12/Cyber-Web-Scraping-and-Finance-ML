"""Source workbook audit and incident validation. Never impute undisclosed costs."""
from pathlib import Path
import pandas as pd
import numpy as np
import re
from model import experiment
COSTS=['business_interruption','legal','forensic','pr','hardware','fines','other']
FIELDS=['company','industry','naics','address','state','country','revenue','employees','stored','stored_types','exposed','exposed_types',*COSTS[:6],'regulations','other','other_description','reported_total','date','attack','sources','filter']
STATES=set('AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC'.split())
def validate(df, industries):
    df=df.copy(); df=df[df.company.notna() & ~df.company.astype(str).str.contains('EXAMPLE',case=False)].copy()
    for c in ['revenue','employees','stored','exposed',*COSTS]:
        raw=df[c]; df[c]=pd.to_numeric(raw,errors='coerce'); df[c+'_invalid']=raw.notna() & (df[c].isna() | ~np.isfinite(df[c]) | (df[c]<0)); df.loc[df[c+'_invalid'],c]=np.nan
    df['known_cost']=df[COSTS].sum(axis=1,min_count=1)
    df['cost_fields_reported']=df[COSTS].notna().sum(axis=1)
    df['complete_costs']=df.cost_fields_reported.eq(len(COSTS))
    df['eligible']=df.revenue.between(1e7,1e8)&df.country.astype(str).str.upper().isin(['USA','US','UNITED STATES'])&df.state.astype(str).str.upper().isin(STATES)&df.address.notna()
    df['industry_valid']=df.industry.isin(industries)
    df['source_present']=df.sources.astype(str).str.contains(r'https?://',regex=True)
    df['duplicate_candidate']=df.assign(company=df.company.astype(str).str.lower().str.replace(r'[^a-z0-9]','',regex=True)).duplicated(['company','date','attack'],keep=False)
    df['record_count_conflict']=df.exposed.gt(df.stored)
    df['fine_without_regulation']=df.fines.gt(0)&df.regulations.isna()
    df['other_without_description']=df.other.gt(0)&df.other_description.isna()
    df['ready_for_review']=df.eligible & df.industry_valid & df.source_present & ~df.duplicate_candidate & ~df.record_count_conflict & ~df.fine_without_regulation & ~df.other_without_description & ~df.filter(like='_invalid').any(axis=1)
    return df

def audit(root,out):
    industry_file=root/'Cyber_Loss_Research_Industries.xlsx'
    sectors=pd.read_excel(industry_file,sheet_name='Industries',header=3).iloc[:20]
    sectors.to_csv(out/'industry_reference.csv',index=False)
    raw=pd.read_excel(industry_file,sheet_name='Scrape Template',header=3);raw.columns=FIELDS
    checked=validate(raw,set(sectors['Industry Name']));checked.to_csv(out/'validated_incidents.csv',index=False)
    mapping=pd.read_excel(root/'Coverage cost mappings.xlsx',header=None,sheet_name='Sheet1').dropna(how='all');mapping.to_csv(out/'coverage_reference.csv',index=False,header=False)
    loss=pd.read_excel(next(root.glob('*Advisen*.xlsx')),sheet_name='Loss',header=None).iloc[5:19]
    loss.columns=['event','response_count','response_loss','economic_count','economic_loss','litigation_count','litigation_loss','fine_count','fine_loss','total_count','total_loss']
    for c in loss.columns[1:]:loss[c]=pd.to_numeric(loss[c],errors='coerce')
    for c in ['response','economic','litigation','fine','total']:loss[c+'_mean']=loss[c+'_loss']/loss[c+'_count'].replace(0,np.nan)
    loss.to_csv(out/'historical_benchmarks.csv',index=False)
    print('Real template rows:',len(checked)); print('Historical reported loss:',loss.iloc[-1].total_loss)
    print(experiment(out).to_string(index=False))
if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True);p.add_argument('--output',type=Path,default=Path('outputs'));a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True);audit(a.input,a.output)
