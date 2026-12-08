"""Перевірки незалежності додаткових сценаріїв від базової моделі."""
import unittest
from model_pechi import Oven, part_geometry
from oven import DEFAULTS
from konfig import PART_NAMES

class TestScenarios(unittest.TestCase):
    def test_same_geometry_on_three_channels(self):
        p=dict(DEFAULTS,sample_types={n:'Труба' for n in PART_NAMES})
        self.assertTrue(all(g==part_geometry()['Труба'] for g in Oven(p).d['parts'].values()))
        self.assertEqual(Oven(DEFAULTS).d['parts'],part_geometry())

    def test_second_door_interval(self):
        o=Oven(dict(DEFAULTS,extra_doors=[(1620,90)]))
        t=DEFAULTS['load_min']*60
        for dt, expected in [(0,True),(120,False),(1619,False),(1620,True),(1709,True),(1710,False)]:
            o.t=t+dt
            self.assertEqual(o.door_open(),expected)

    def test_field_factor_increases_spread(self):
        o1=Oven(dict(DEFAULTS,empty=True),seed=101)
        o2=Oven(dict(DEFAULTS,empty=True,field_factor=2),seed=101)
        for _ in range(5400): o1.step(); o2.step()
        spread=lambda o:max(o.local)-min(o.local)
        self.assertAlmostEqual(spread(o2),2*spread(o1),delta=0.001)
        self.assertAlmostEqual(o1.T_a,o2.T_a,places=8)
