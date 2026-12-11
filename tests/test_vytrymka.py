"""Згладжування, дві оцінки витримки, стани точок повітря і захист реального калібрування."""
import unittest
from analiz import smooth, runs, metal_estimates, verdict
from kalibrovka import calibrate, simulate_readings


class TestVytrymka(unittest.TestCase):
    def test_gap_breaks_interval(self):
        self.assertEqual(runs([1, 2, 5, 6], [True] * 4), [(0, 2, 2), (2, 4, 2)])
        self.assertEqual(smooth([1, 2, 5, 6], [1, 1, 1, 1], n=2), [None, 1, None, 1])

    def test_invalid_sample_breaks_interval(self):
        self.assertEqual(smooth([1, 2, 3, 4], [1, None, 1, 1], n=2), [None, None, None, 1])

    def test_two_estimates(self):
        r = metal_estimates(list(range(1201)), [191] * 1201, 0.5, 0)
        self.assertAlmostEqual(r["hold_min"], 1192 / 60)
        self.assertEqual(r["verdict"], "норма")

    def test_interruption_detected(self):
        """Падіння нижче межі на 2 хв: нижня оцінка — найдовший інтервал, верхня — сума."""
        ts = list(range(1800))
        xs = [195.0 if not 600 <= t < 720 else 185.0 for t in ts]
        r = metal_estimates(ts, xs, 1.0, 0)
        self.assertLess(r["hold_min"], r["upper_min"])
        self.assertAlmostEqual(r["hold_min"], (1800 - 725) / 60, places=3)

    def test_possible_overhold(self):
        self.assertEqual(verdict(15, 24), "можлива перетримка")

    def test_incomplete_data(self):
        xs = [195.0 if t % 5 else None for t in range(1200)]
        self.assertEqual(metal_estimates(list(range(1200)), xs, 0.9, 0)["verdict"], "оцінювання неможливе")

    def test_real_guard(self):
        with self.assertRaises(ValueError):
            calibrate(mode="real", save=False)
        with self.assertRaises(ValueError):
            calibrate(simulate_readings(), mode="real", save=False)
