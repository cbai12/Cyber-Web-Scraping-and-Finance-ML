import unittest
from regulatory import estimate
class TestRegulatory(unittest.TestCase):
    def test_ftc(self): self.assertEqual(estimate('FTC',score=.5,revenue=1e7,exposed=100),0)
    def test_hipaa(self): self.assertEqual(estimate('HIPAA',score=.5,revenue=1e7,violations=[100000,1],rate=1000),2191294)
    def test_occ(self): self.assertEqual(estimate('OCC',score=.1,revenue=1e7,assets=1e7),100000)
    def test_ccpa(self): self.assertEqual(estimate('CCPA_reg',score=.5,revenue=1e7,exposed=10),26630)
    def test_bipa(self): self.assertEqual(estimate('BIPA',score=.5,revenue=1e7,exposed=10),1500)
    def test_invalid(self):
        with self.assertRaises(ValueError): estimate('HIPAA',score=2,revenue=1e7)
