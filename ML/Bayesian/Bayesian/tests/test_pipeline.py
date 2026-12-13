import unittest
import pandas as pd
import numpy as np
from pipeline import validate,FIELDS
from model import fit_predict
class Tests(unittest.TestCase):
    def row(self,**kwargs):
        r=dict.fromkeys(FIELDS);r.update(company='Test Co',industry='Test',address='1 Test St',state='NY',country='USA',revenue=1e7,sources='https://example.org',date='2025-01-01');r.update(kwargs);return r
    def check(self,**kw):return validate(pd.DataFrame([self.row(**kw)]),{'Test'}).iloc[0]
    def test_bounds(self):
        for x in [1e7,1e8]:self.assertTrue(self.check(revenue=x).eligible)
        for x in [9999999,100000001]:self.assertFalse(self.check(revenue=x).eligible)
    def test_missing(self):self.assertTrue(pd.isna(self.check().known_cost))
    def test_zero(self):self.assertEqual(self.check(legal=0).known_cost,0)
    def test_negative(self):self.assertFalse(self.check(legal=-1).ready_for_review)
    def test_foreign(self):self.assertFalse(self.check(country='Canada').eligible)
    def test_fine(self):self.assertFalse(self.check(fines=100).ready_for_review)
    def test_duplicate(self):self.assertTrue(validate(pd.DataFrame([self.row(),self.row()]),{'Test'}).duplicate_candidate.all())
    def test_model(self):
        for x in fit_predict([100,200,300],np.random.default_rng(1),100):self.assertTrue(np.all(np.isfinite(x)&(x>0)))
    def test_invalid_model(self):
        with self.assertRaises(ValueError):fit_predict([0,1],np.random.default_rng(1))
if __name__=='__main__':unittest.main()
