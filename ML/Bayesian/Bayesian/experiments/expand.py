from pathlib import Path
import pandas as pd
from experiments.real_validation import run
from supporting.evidence import collect
out=Path(__file__).resolve().parents[1]/'outputs'
base=pd.read_csv(out/'public_cases.csv')
new=[('Syracuse ASC LLC',24891,250000,'New York','https://www.hhs.gov/press-room/ocr-hipaa-racap-syracuse-asc.html'),('Comstar LLC',585621,75000,'Massachusetts','https://www.hhs.gov/press-room/hhs-hipaa-comstar-agreement.html'),('Elgon Inc',31248,80000,'Massachusetts','https://www.hhs.gov/sites/default/files/breach-report-to-congress-2024.pdf#page=33'),('Green Ridge Behavioral Health LLC',None,40000,'Washington DC metropolitan area','https://www.hhs.gov/sites/default/files/compliance-report-to-congress-2023.pdf#page=10'),('Lafourche Medical Group',None,480000,'Louisiana','https://www.hhs.gov/sites/default/files/breach-report-to-congress-2023.pdf#page=26')]
df=pd.concat([base,pd.DataFrame(new,columns=['company','affected_people','settlement_usd','location_reported','source_url']).assign(regulation='HIPAA',eligibility='unverified')],ignore_index=True).drop_duplicates('company')
df['affected_count_note']='Reported individuals, not necessarily unique records or confirmed exfiltration'
df.loc[df.company.str.startswith('Green Ridge'),'affected_count_note']='More than 14,000 patients; exact count not established'
df.loc[df.company.str.startswith('Lafourche'),'affected_count_note']='34,862 notified; actual affected count unknown'
df['registered_address_source']='';df['revenue_evidence']='';df['revenue_source']='';df['operating_address']='';df['operating_address_source']=''
m=df.company.str.startswith('Electrostim');df.loc[m,'registered_address']='3504 Cragmont Dr Suite 100, Tampa FL 33619 USA (2021 filing)';df.loc[m,'registered_address_source']='https://search.sunbiz.org/Inquiry/CorporationSearch/GetDocument?aggregateId=domp-p95000046475-356e5e8e-b598-402a-988f-16a6d0d71e42&formatType=PDF&transactionId=p95000046475-278bbc16-32b0-4464-b29a-849dca9e412d';df.loc[m,'revenue_evidence']='Third-party estimates $100M–500M and $41.2M–326M; not verified, not incident-year';df.loc[m,'revenue_source']='https://www.signalhire.com/companies/emsi-electrostim-medical-services-inc ; https://www.tamtam.ai/c/emsi-electrostim-medical-services-inc'
m=df.company.str.startswith('Comstar');df.loc[m,'operating_address']='8 Turcotte Memorial Drive, Rowley MA 01969 USA';df.loc[m,'operating_address_source']='https://www.needhamma.gov/DocumentCenter/View/16632'
for c in ['business_interruption_usd','legal_usd','forensic_usd','pr_usd','hardware_usd','records_stored','employees']:df[c]=None
df.to_csv(out/'public_cases.csv',index=False)
pd.DataFrame([dict(company='Comstar LLC',amount_usd=515000,source_url='https://www.mass.gov/news/ag-campbell-secures-515000-settlement-with-ambulance-billing-vendor-for-failing-to-safeguard-sensitive-patient-medical-information',note='Separate joint state settlement for same incident; not another incident; not included in federal-only model')]).to_csv(out/'additional_enforcement.csv',index=False)
run(out)
print(df[['company','settlement_usd']].to_string(index=False));print(pd.read_csv(out/'public_case_summary.csv').to_string(index=False))
