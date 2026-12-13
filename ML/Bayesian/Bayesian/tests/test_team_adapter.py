import tempfile, unittest
from pathlib import Path
import pandas as pd
from team_adapter import adapt, fit_category, CATEGORIES
class TeamTests(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory(); self.p=Path(self.tmp.name)
    self.w=dict(incident_id='i',company_name='Synthetic',revenue='50000000',revenue_currency='USD',country='US',**{c:'' for c in CATEGORIES})
    self.o=dict(observation_id='o',incident_id='i',category='Incident Response',amount='100000',currency='USD',operator='=',model_ready='1',current_snapshot='1')
    self.a=dict(incident_id='i',category='Incident Response',observation_id='o',eligible_verified='yes',loss_verified='yes',review_note='Synthetic test only')
 def tearDown(self): self.tmp.cleanup()
 def go(self):
    for name,row in [('model_input_wide',self.w),('loss_observations',self.o),('approvals',self.a)]: pd.DataFrame([row]).to_csv(self.p/(name+'.csv'),index=False)
    return adapt(self.p,self.p/'approvals.csv')[0]
 def test_accept(self): self.assertEqual(len(self.go()),1)
 def test_currency(self): self.o['currency']='EUR'; self.assertTrue(self.go().empty)
 def test_revenue(self): self.w['revenue']='100000001'; self.assertTrue(self.go().empty)
 def test_unverified(self): self.a['eligible_verified']='no'; self.assertTrue(self.go().empty)
 def test_stale(self): self.o['current_snapshot']='0'; self.assertTrue(self.go().empty)
 def test_missing(self): self.o['amount']=''; self.assertTrue(self.go().empty)
 def test_unapproved_exact(self): self.o['model_ready']='0'; self.assertTrue(self.go().empty)
 def test_bound(self): self.o.update(operator='<',model_ready='0'); self.assertEqual(len(self.go()),1)
 def test_censored(self):
    d=pd.DataFrame({'amount':[100000,200000,50000],'operator':['=','=','<']}); r=fit_category(d,draws=20000); self.assertEqual(r['status'],'exploratory'); self.assertGreater(r['p99'],r['p50'])
 def test_exact(self):
    d=pd.DataFrame({'amount':[100000,200000],'operator':['=','=']}); self.assertIn('mle_p99',fit_category(d,draws=20000))
