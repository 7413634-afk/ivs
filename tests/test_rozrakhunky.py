"""Автоматичні тести розрахункових алгоритмів ІВС.  Запуск:  python -m unittest discover -s tests -v"""
import csv
import math
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import termopara as tc
from analiz import runs_above, settle_index, verdict, analyze
from dzherela import SimSource, Esp32Source, parse_line
from kalibrovka import fit_line, calibrate, simulate_readings, correct, REF_POINTS
from konfig import CHANNELS, AIR, PART_NAMES
from neviznachenist import components, combine, budget, K
from vymiriuvannia import radiation_error, Hardware, Channel, MEAS
from zapys import Recorder, run_cycle

P = {"setpoint": 200.0, "load_min": 50, "door_s": 120, "after_load_min": 40, "Лист": 9, "Труба": 5, "Опора": 1}


class TestTermopara(unittest.TestCase):
    def test_nist_table(self):
        # Значення з таблиці NIST ITS-90 для типу K, мВ
        for t, e in ((0, 0.000), (50, 2.023), (100, 4.096), (150, 6.138), (200, 8.138), (250, 10.153)):
            self.assertAlmostEqual(tc.emf(t), e, places=3)

    def test_inverse(self):
        for t in (-20, 0, 25, 190, 250, 400):
            self.assertAlmostEqual(tc.temp(tc.emf(t)), t, places=5)

    def test_class1(self):
        self.assertEqual(tc.CLASS1(200), 1.5)
        self.assertAlmostEqual(tc.CLASS1(500), 2.0)


class TestKalibrovka(unittest.TestCase):
    def test_fit_exact(self):
        x = [1, 2, 3, 4, 5]
        a, b = fit_line(x, [0.5 + 2 * xi for xi in x])
        self.assertAlmostEqual(a, 0.5)
        self.assertAlmostEqual(b, 2.0)

    def test_recovers_linear_error(self):
        ref = list(REF_POINTS)
        shown = [0.6 + 1.003 * T for T in ref]
        rd = {"ref": ref, "samples": {n: [[s, s + 0.01, s - 0.01] for s in shown] for n in CHANNELS}}
        cal = calibrate(rd, save=False)
        for n in CHANNELS:
            self.assertLess(cal[n]["max_resid"], 1e-6)
            self.assertAlmostEqual(correct(n, 0.6 + 1.003 * 190, cal), 190, places=4)  # a, b зберігаються з округленням

    def test_simulated_errors_within_class1_and_corrected(self):
        cal = calibrate(simulate_readings(), save=False)
        for n, r in cal.items():
            self.assertTrue(all(abs(e) <= 1.5 + 0.3 for e in r["errors"]), n)   # клас 1 + похибки MAX31856
            self.assertLess(r["max_resid"], 0.15, n)

    def test_reproducible(self):
        self.assertEqual(simulate_readings(), simulate_readings())


class TestKalibrovkaV20(unittest.TestCase):
    def test_control_point_and_id(self):
        from kalibrovka import CONTROL_POINT
        d = tempfile.mkdtemp()
        import kalibrovka as kb
        old = kb.cal_file
        kb.cal_file = lambda mode: os.path.join(d, f"k_{mode}.json")
        try:
            res = calibrate(mode="sim")
            full = kb.load_calibration("sim", full=True)
        finally:
            kb.cal_file = old
        self.assertEqual(len(res), 12)
        self.assertTrue(full["id"].startswith("CAL-sim-"))
        self.assertTrue(full["source"].startswith("model"))
        for n in CHANNELS:
            self.assertEqual(len(res[n]["resid"]), 5)
            self.assertLess(abs(res[n]["control"]["error"]), 0.30)      # незалежна точка 190 °C
            self.assertAlmostEqual(res[n]["control"]["T_ref"], CONTROL_POINT, delta=0.2)

    def test_real_mode_rejects_model_data(self):
        with self.assertRaises(ValueError):
            calibrate(mode="real", save=False)                        # без файлу — не генерувати
        with self.assertRaises(ValueError):
            calibrate(simulate_readings(), mode="real", save=False)   # модельні відліки — заборонено

    def test_csv_completeness(self):
        from kalibrovka import readings_from_csv, ALL_POINTS
        d = tempfile.mkdtemp()
        path = os.path.join(d, "cal.csv")

        def write(n_per_point, bad=False):
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["T_еталон"] + CHANNELS)
                for T in ALL_POINTS:
                    for k in range(n_per_point):
                        row = [f"{T + 0.01:.3f}"] + [f"{T + 0.3:.3f}"] * 12
                        if bad and T == 100 and k == 5:
                            row[3] = "nan"
                        w.writerow(row)
        write(60)
        r = readings_from_csv(path)
        self.assertTrue(r["source"].startswith("csv"))
        calibrate(r, mode="real", save=False)
        write(30)
        with self.assertRaises(ValueError):
            readings_from_csv(path)                                   # неповна точка
        write(60, bad=True)
        with self.assertRaises(ValueError):
            readings_from_csv(path)                                   # недостовірний відлік

    def test_budget_assumptions_hold_for_model_calibration(self):
        from neviznachenist import check_calibration
        import kalibrovka as kb
        calibrate(simulate_readings(), save=False)
        cal = calibrate(simulate_readings(), save=False)
        full = {"channels": cal, "conditions": kb.CAL}
        self.assertTrue(check_calibration(full)["ok"])


class TestNeviznachenist(unittest.TestCase):
    def test_combine(self):
        rows = [("a", "", "A", "", 0, 0.3, 9), ("b", "", "B", "", 0, 0.4, math.inf)]
        r = combine(rows)
        self.assertAlmostEqual(r["uc"], 0.5)
        self.assertAlmostEqual(r["U"], K * 0.5)
        self.assertAlmostEqual(r["nu_eff"], 0.5 ** 4 / (0.3 ** 4 / 9))

    def test_groups_have_specific_components(self):
        air = {r[0] for r in components("air")}
        metal = {r[0] for r in components("metal")}
        self.assertIn("u_вип", air)
        self.assertNotIn("u_вип", metal)
        self.assertIn("u_конт", metal)
        for sym in ("u_A", "u_ет", "u_неод", "u_кал", "u_ХС", "u_др", "u_q"):
            self.assertIn(sym, air & metal)

    def test_budget_values(self):
        """Узгоджений бюджет: U ≈ 1,426 і 2,044 °C, прийнято 1,5 і 2,1 °C, межа 2,5 °C, пороги."""
        b = budget("sim", save=False)
        self.assertAlmostEqual(b["air"]["U_calc"], 1.426, places=3)
        self.assertAlmostEqual(b["metal"]["U_calc"], 2.044, places=3)
        self.assertEqual((b["air"]["U"], b["metal"]["U"]), (1.5, 2.1))
        self.assertTrue(b["air"]["U_calc"] <= b["air"]["U"] <= 2.5 and b["metal"]["U_calc"] <= b["metal"]["U"] <= 2.5)
        th = b["thresholds"]
        self.assertAlmostEqual(th["air_limit"], 191.5)
        self.assertAlmostEqual(th["lower"], 192.1)
        self.assertAlmostEqual(th["upper"], 187.9)

    def test_budget_scope(self):
        from neviznachenist import scope
        self.assertTrue(scope(P)[0])
        self.assertFalse(scope(dict(P, setpoint=210))[0])
        self.assertFalse(scope(dict(P, field_factor=2))[0])
        self.assertFalse(scope(dict(P, extra_doors=[(1620, 90)]))[0])

    def test_radiation_sign_and_size(self):
        self.assertLess(radiation_error(200, 190), 0)       # холодніші стінки -> датчик показує менше
        self.assertGreater(radiation_error(190, 200), 0)
        self.assertLess(abs(radiation_error(190, 180)), 3)

    def test_threshold_uses_U(self):
        cal = calibrate(simulate_readings(), save=False)
        b = budget("sim", cal, save=False)
        self.assertAlmostEqual(b["threshold"], 190 + b["metal"]["U"])


class TestAnaliz(unittest.TestCase):
    def test_runs_above(self):
        xs = [1, 5, 5, 1, 5, 5, 5, None, 5]
        self.assertEqual(runs_above(xs, 4), [(1, 3), (4, 7), (8, 9)])

    def test_settle(self):
        s = [[0, 5, 9, 10, 10, 10], [0, 0, 10, 10, 11, 10]]
        self.assertEqual(settle_index(s, [10, 10], 1.0), 2)
        self.assertIsNone(settle_index([[0, 0, 0]], [10], 1.0))

    def test_verdict(self):
        from analiz import ST_OK, ST_NOT, ST_OVER, ST_SEPARATE
        self.assertEqual(verdict(11.9), ST_NOT)
        self.assertEqual(verdict(12.1), ST_OK)
        self.assertEqual(verdict(19.9), ST_OK)
        self.assertEqual(verdict(20.1), ST_OVER)
        self.assertEqual(verdict(12.0), ST_SEPARATE)          # на межі в межах невизначеності часу (2 с)

    def test_classify_boundaries(self):
        from analiz import classify, ST_OK, ST_NOT, ST_OVER, ST_SEPARATE, ST_EXCL
        self.assertEqual(classify(12.05, 19.95), ST_OK)
        self.assertEqual(classify(12.05, 20.5), ST_SEPARATE)   # нижня ≥ 12, верхня > 20, перевищення не підтверджене
        self.assertEqual(classify(20.5, 22.0), ST_OVER)
        self.assertEqual(classify(11.9, 15.0), ST_NOT)
        self.assertEqual(classify(15.0, 16.0, excluded=["немає калібрування"]), ST_EXCL)
        self.assertEqual(classify(15.0, 16.0, complete=False), ST_EXCL)
        self.assertEqual(classify(25.0, 26.0, complete=False), ST_OVER)

    def test_estimates_timestamps_and_gaps(self):
        from analiz import metal_estimates
        # 20 хв при 195 °C, з 5-ї хв провал до 191 °C на 60 с: нижня оцінка — найдовший інтервал, верхня — сума
        t = list(range(0, 1500))
        x = [195.0 if 60 <= ti < 1260 else 150.0 for ti in t]
        for i in range(360, 420):
            x[i] = 191.0
        e = metal_estimates(t, x, 192.1, 187.9)
        # межі за центрованим ковзним середнім (10 відліків): 417,5 і 1254,5 с
        self.assertAlmostEqual(e["lower_min"], (1254.5 - 417.5 + 1) / 60, places=3)
        self.assertAlmostEqual(e["upper_min"], 20.0, places=3)
        self.assertTrue(e["complete"])
        # пропуск 30 с (немає відліків) розриває інтервал і робить дані неповними
        t2 = [ti for ti in t if not 700 <= ti < 730]
        x2 = [195.0 if 60 <= ti < 1260 else 150.0 for ti in t2]
        e2 = metal_estimates(t2, x2, 192.1, 187.9)
        self.assertAlmostEqual(e2["lower_min"], (694.5 - 64.5 + 1) / 60, places=3)   # найдовша частина до пропуску
        self.assertFalse(e2["complete"])
        # недостовірний відлік (None / поза діапазоном) також розриває інтервал
        x3 = list(x)
        x3[800] = None
        x3[900] = 999.0
        e3 = metal_estimates(t, x3, 192.1, 187.9)
        self.assertFalse(e3["complete"])
        self.assertEqual(e3["n_invalid"], 2)

    def test_uneven_timestamps(self):
        from analiz import metal_estimates
        # той самий процес, відліки кожні 1,0…1,4 с: тривалість — за мітками, а не за кількістю відліків
        rnd = random.Random(3)
        t, ti = [], 0.0
        while ti < 1500:
            t.append(ti)
            ti += 1.0 + 0.4 * rnd.random()
        x = [195.0 if 60 <= v < 1260 else 150.0 for v in t]
        e = metal_estimates(t, x, 192.1, 187.9, period=1.0)
        self.assertAlmostEqual(e["upper_min"], 20.0, delta=0.05)
        self.assertLess(len(t), 1300)

    def test_filter(self):
        from analiz import moving_average
        t = list(range(100))
        tf, xf = moving_average(t, [float(v) for v in t])
        self.assertIsNone(xf[3])                                # неповне вікно на початку
        self.assertAlmostEqual(xf[50], tf[50])                  # лінійний ряд: середнє = значення в середині вікна
        self.assertAlmostEqual(tf[50], 50.5)
        x = [190.0] * 100
        x[40] = None
        tf, xf = moving_average(t, x)
        self.assertTrue(all(xf[i] is None for i in range(35, 45)))   # вікна з пропуском не формуються
        self.assertIsNotNone(xf[34])
        self.assertIsNotNone(xf[45])

    def test_synthetic_file(self):
        """Δt, σ_t, нижня/верхня оцінки витримки на штучних даних з відомою відповіддю."""
        from analiz import ST_OK
        d = tempfile.mkdtemp()
        path = os.path.join(d, "x.csv")
        n = 60 * 60
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["t_s"] + CHANNELS)
            for t in range(1, n + 1):
                air = [192 + i + (0.5 if t % 2 else -0.5) for i in range(9)]
                metal = [20.0] * 3
                if t >= 600:                                   # завантаження на 10 хв
                    metal = [195.0 if 600 + 300 <= t < 600 + 300 + 15 * 60 else 150.0] * 3
                w.writerow([t] + [f"{v:.3f}" for v in air + metal])
        r = analyze(path, use_cal=False, meta={"mode": "sim", "params": {"load_min": 10, "setpoint": 200}})
        self.assertAlmostEqual(r["dT"], 8.0, places=2)
        self.assertAlmostEqual(r["sigma_t"], 0.5, places=2)
        self.assertTrue(r["steady"]["ok"])
        self.assertEqual(r["cold_points"], [])                  # мінімум П1 = 191,5 °C — не нижче порогу
        self.assertIsNone(r["ctrl"])                            # немає показів регулятора — відхилення не рахується
        for p in PART_NAMES:
            self.assertAlmostEqual(r["parts"][p]["reach_min"], 5.0 + 4.5 / 60, places=3)
            self.assertAlmostEqual(r["parts"][p]["lower_min"], 15.0 - 9 / 60, places=3)
            self.assertAlmostEqual(r["parts"][p]["upper_min"], 15.0, places=3)
            self.assertEqual(r["parts"][p]["status"], ST_OK)
        # без калібрування підтвердження неможливе
        r2 = analyze(path, use_cal=True, mode="real", meta={"mode": "real", "params": {"load_min": 10, "setpoint": 200}})
        self.assertIn("немає калібрування", r2["excluded"])


class TestModel(unittest.TestCase):
    def test_reproducible(self):
        a, b = SimSource(P, seed=5), SimSource(P, seed=5)
        ra, rb = a.read_batch(300), b.read_batch(300)
        self.assertEqual([r.values for r in ra], [r.values for r in rb])

    def test_heats_to_setpoint_and_parts_ordered(self):
        d = tempfile.mkdtemp()
        rec = Recorder("sim", "c", d, {"params": P, "threshold": 190.6, "U_air": 1.5})
        path = run_cycle(SimSource(P, seed=3), rec)
        r = analyze(path, use_cal=False)
        self.assertTrue(185 < r["T_mean"] < 205)
        self.assertIsNotNone(r["heat_min"])
        self.assertLess(r["heat_min"], P["load_min"])
        reach = {p: r["parts"][p]["reach_min"] for p in PART_NAMES}
        self.assertLess(reach["Лист"], reach["Труба"])          # тонкий лист гріється швидше за трубу
        self.assertTrue(os.path.exists(path[:-4] + "_true.csv"))

    def test_measurement_error_bounded(self):
        hw = Hardware(2026)
        ch = Channel("П1", hw, random.Random(0))
        for T in (50, 190, 250):
            v, _ = ch.max31856(T, MEAS["T_cj_work"])
            self.assertLess(abs(v - T), 2.5)


class FakeSerial:
    def __init__(self, lines):
        self.lines = [l.encode() for l in lines]

    def readline(self):
        return self.lines.pop(0) if self.lines else b""

    def close(self):
        pass


class TestEsp32(unittest.TestCase):
    def line(self, ms, T, fault=0):
        return "D;%d;%s;%s;%X\n" % (ms, ";".join(f"{x:.4f}" for x in T), ";".join(["25.00"] * 12), fault)

    def test_parse(self):
        ms, T, cj, fault = parse_line(self.line(1000, [190.0 + i for i in range(12)], fault=0b100))
        self.assertEqual((ms, fault), (1000, 4))
        self.assertIsNone(T[2])
        self.assertAlmostEqual(T[3], 193.0)
        self.assertEqual(len(cj), 12)
        self.assertIsNone(parse_line("# коментар"))
        self.assertIsNone(parse_line("D;1;2"))

    def test_parse_bad_values(self):
        T = [190.0] * 12
        line = self.line(1000, T).replace("190.0000", "nan", 1).replace("190.0000", "inf", 1).replace("190.0000", "abc", 1)
        ms, vals, cj, fault = parse_line(line)
        self.assertEqual(vals[:3], [None, None, None])
        self.assertEqual(vals[3], 190.0)
        self.assertIsNone(parse_line(self.line(1000, T).replace(";0\n", ";ZZ\n")))       # маска не hex
        self.assertIsNone(parse_line(self.line(1000, T).replace("D;1000", "D;x")))         # мс не число
        self.assertIsNone(parse_line(self.line(1000, T).rsplit(";", 1)[0] + ";1FFFF"))     # біти поза 12 каналами

    def test_source_rows(self):
        lines = ["# IVS start\n"] + [self.line(5000 + 1000 * k, [100.0] * 12) for k in range(3)] + ["garbage\n"]
        src = Esp32Source(P, "fake", serial_obj=FakeSerial(lines))
        rows = src.read_batch(10)
        self.assertEqual([r.t for r in rows], [1, 2, 3])
        self.assertEqual(rows[0].values, [100.0] * 12)
        self.assertEqual(rows[0].ms, 5000)
        self.assertIsNone(rows[0].ctrl)
        self.assertEqual(src.info["format_errors"], 1)

    def test_counter_wrap_and_restart(self):
        W = 2 ** 32
        clock = iter([0.0, 1.0, 2.0, 3.0, 10.0, 11.0]).__next__
        lines = [self.line(W - 2000, [100.0] * 12), self.line(W - 1000, [100.0] * 12),
                 self.line(0, [100.0] * 12), self.line(1000, [100.0] * 12),
                 "# IVS MAX31856 x12, present mask: FFF\n", self.line(800, [100.0] * 12), self.line(1800, [100.0] * 12)]
        src = Esp32Source(P, "fake", serial_obj=FakeSerial(lines), clock=clock)
        rows = src.read_batch(10)
        self.assertEqual([r.t for r in rows[:4]], [1, 2, 3, 4])               # переповнення millis()
        self.assertEqual(src.info["wraps"], 1)
        self.assertEqual(len(src.info["restarts"]), 1)                        # перезапуск ESP32
        self.assertAlmostEqual(rows[4].t, 4 + 7.0)                            # 7 с за годинником ПК
        self.assertAlmostEqual(rows[5].t, rows[4].t + 1.0)

    def test_recorder_keeps_raw_fields(self):
        from analiz import load_csv
        d = tempfile.mkdtemp()
        lines = [self.line(5000 + 1000 * k, [100.0] * 12, fault=1 if k == 1 else 0) for k in range(3)]
        src = Esp32Source(dict(P, load_min=0, after_load_min=1), "fake", serial_obj=FakeSerial(lines))
        rec = Recorder("real", "r", d, {"params": P})
        for r in src.read_batch(10):
            rec.write(r)
        path = rec.close(source_info=src.info)
        data = load_csv(path)
        self.assertEqual(data["ms"], [5000, 6000, 7000])
        self.assertEqual(data["fault_hex"], [0, 1, 0])
        self.assertEqual(data["CJ_П1"], [25.0] * 3)
        self.assertIsNone(data["П1"][1])
        import json
        with open(path[:-4] + ".json", encoding="utf-8") as f:
            self.assertIn("source_info", json.load(f))


if __name__ == "__main__":
    unittest.main()


class TestFizyka(unittest.TestCase):
    def test_energy_balance_closes(self):
        from model_pechi import Oven
        o = Oven(P, seed=1)
        for _ in range(o.total_seconds()):
            o.step()
        eb = o.energy_balance()
        self.assertLess(abs(eb["rel"]), 1e-9)
        self.assertGreater(eb["losses"], 0)

    def test_steady_power_equals_losses(self):
        from model_pechi import Oven, PHYS, derived
        o = Oven(dict(P, empty=True, empty_min=150), seed=1)
        for _ in range(o.total_seconds()):
            o.step()
        d = derived()
        loss = d["UA_ins"] * (o.T_w - 20) + PHYS["G_exhaust"] * PHYS["cp_air"] * (o.T_a - 20)
        self.assertAlmostEqual(o.power, loss, delta=0.03 * loss)
        self.assertLess(o.T_w, o.T_a)                      # обшивка холодніша за повітря

    def test_part_geometry(self):
        from model_pechi import part_geometry
        g = part_geometry()
        self.assertAlmostEqual(g["Лист"][0], 7850 * 0.5 * 0.5 * 0.0015, places=6)
        self.assertAlmostEqual(g["Труба"][0], 7850 * (0.04 ** 2 - 0.036 ** 2), places=6)
        self.assertAlmostEqual(g["Опора"][0], 7850 * 0.2 * 0.2 * 0.016, places=6)
        mA = {p: m / A for p, (m, A) in g.items()}
        self.assertLess(mA["Лист"], mA["Труба"])
        self.assertLess(mA["Труба"], mA["Опора"])

    def test_contact_beta_physics(self):
        from vymiriuvannia import contact_beta, contact_resistances
        r = contact_resistances(190)
        b = contact_beta(190)
        self.assertAlmostEqual(b, r["R_c"] / (r["R_c"] + r["R_air"]))
        self.assertTrue(0 < b < 1)
        # кращий контакт або більша площадка -> менший β
        self.assertLess(contact_beta(190, dict(MEAS, h_contact=3000)), b)
        self.assertLess(contact_beta(190, dict(MEAS, d_pad=0.015)), b)
        # оболонка без площадки -> датчик переважно показує повітря
        self.assertGreater(contact_beta(190, dict(MEAS, d_pad=0.0011, h_contact=2000, h_pad=1e-9)), 0.5)


class TestModelV20(unittest.TestCase):
    def test_parts_mass_area_tau(self):
        from model_pechi import part_geometry, time_constant, PHYS
        g = part_geometry()
        for name, (m, A, tau) in {"Лист": (2.944, 0.503, 75), "Труба": (2.386, 0.2032, 151),
                                  "Опора": (5.024, 0.0928, 695)}.items():
            self.assertAlmostEqual(g[name][0], m, places=3)
            self.assertAlmostEqual(g[name][1], A, places=4)
            self.assertAlmostEqual(time_constant(name), tau, delta=0.02 * tau)
        # чутливість: труба без внутрішньої поверхні (0 %) — τ ≈ 191 с
        self.assertAlmostEqual(time_constant("Труба", ph=dict(PHYS, tube_inner_eff=0.0)), 191, delta=2)

    def test_chamber(self):
        from model_pechi import derived
        d = derived()
        self.assertAlmostEqual(d["V"], 12.96, places=6)
        self.assertAlmostEqual(d["A_in"], 34.56, places=6)
        self.assertAlmostEqual(d["P_max"], 30000.0)

    def test_integration_step(self):
        """Устійливість інтегрування: при кроці 0,25 с замість 0,5 с результати відрізняються < 0,05 °C."""
        from model_pechi import Oven
        res = []
        for dt in (0.5, 0.25):
            o = Oven(P, seed=11)
            o.DT = dt
            for _ in range((P["load_min"] + 20) * 60):
                o.step()
            res.append((o.T_a, o.T_w, *o.parts.values()))
            self.assertLess(abs(o.energy_balance()["rel"]), 1e-9)
        for a, b in zip(*res):
            self.assertLess(abs(a - b), 0.05)

    def test_sensor_coords(self):
        from skhema import COORDS
        self.assertEqual(COORDS[1], (0.36, 0.18, 0.2))
        self.assertEqual(COORDS[8], (3.24, 1.62, 1.8))
        self.assertEqual(COORDS[9], (1.8, 0.9, 1.0))
        for x, y, z in COORDS.values():
            self.assertTrue(0 < x < 3.6 and 0 < y < 1.8 and 0 < z < 2.0)

    def test_method_errors_within_budget(self):
        """Методичні похибки моделі каналу в базовому режимі не перевищують меж u_вип = 0,80 і u_конт = 1,50 °C."""
        from doslidzhennia import regime_budget
        cal = calibrate(simulate_readings(), save=False)
        b, _ = regime_budget(dict(P, after_load_min=70), cal)
        self.assertTrue(b["applicable"])
        self.assertTrue(b["model_check"]["air"]["ok"], b["model_check"])
        self.assertTrue(b["model_check"]["metal"]["ok"], b["model_check"])


class TestDoslidzhennia(unittest.TestCase):
    def test_hold_within(self):
        from doslidzhennia import hold_within
        xs = [100] * 60 + [195] * 1200 + [100] * 60          # 20 хв вище порогу, починаючи з 1-ї хв
        # центроване ковзне середнє 10 відліків: межі 64,5 с і (для D = 11 хв) 655,5 с — далі вікно виходить за D
        self.assertAlmostEqual(hold_within(xs, 191, 1.0, 11), (655.5 - 64.5 + 1) / 60, places=6)
        self.assertAlmostEqual(hold_within(xs, 191, 1.0, 30), (1254.5 - 64.5 + 1) / 60, places=6)

    def test_windows_and_best_set(self):
        import doslidzhennia as ds
        # лист досягає порогу на 5-й, труба на 10-й, опора на 40-й хв і далі тримається (нижня = верхня)
        reach = {"Лист": 5, "Труба": 10, "Опора": 40}
        holds = {D: {p: [max(0, D - reach[p])] * 3 for p in PART_NAMES} for D in ds.D_GRID}
        # підтвердження: 12 + 2 с ≤ витримка ≤ 20 − 2 с -> цілі D − reach від 13 до 19
        self.assertEqual(ds.windows(holds, ["Лист"]), list(range(18, 25)))
        self.assertEqual(ds.windows(holds, PART_NAMES), [])
        parts, win = ds.best_set(holds)
        self.assertEqual(parts, ["Лист", "Труба"])
        self.assertEqual(win, [23, 24])

    def test_regime_budget_not_extended(self):
        from doslidzhennia import regime_budget
        cal = calibrate(simulate_readings(), save=False)
        b, _ = regime_budget(dict(P, setpoint=210, after_load_min=70), cal)
        self.assertAlmostEqual(b["threshold"], 190 + b["metal"]["U"], places=6)
        self.assertFalse(b["applicable"])
        self.assertGreater(b["regime"]["dT_air_metal"], 0)
