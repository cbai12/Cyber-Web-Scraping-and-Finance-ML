import unittest
import numpy as np
from experiments.research import posterior,predict
from risk import annual
from supporting.evidence import extract
class Extended(unittest.TestCase):
 def test_posterior(self): self.assertGreater(posterior([10,20],2)[3],0)
 def test_cap(self): self.assertTrue(np.all(predict([10,20],'weak',15,(2,.25,3,2),np.array([.1,.9,.999]))<=15.00001))
 def test_monotone(self): self.assertTrue(np.all(np.diff(predict([10,20],'MLE',100,(2,.25,3,2),np.array([.1,.5,.9])))>=0))
 def test_zero_frequency(self): self.assertEqual(annual([10,20],0,100,years=100)['expected_annual_loss'],0)
 def test_extract(self): self.assertEqual(extract('HIPAA')[0]['status'],'unverified_candidate')
 def test_no_claim(self): self.assertEqual(extract('nothing disclosed'),[])
