"""Калібрування 12 каналів у точках 50, 100, 150, 200, 250 °C. Поправка: T' = a + b·T.

Незалежна контрольна точка 190 °C у МНК не входить і перевіряє поправку.
Симуляція (режим sim): усі 12 термопар у блоці сухоблочного калібратора разом з еталонним Pt100,
у кожній точці 60 відліків з частотою 1 Гц. Реальні вимірювання (режим real): лише імпорт CSV
(T_еталон;П1;…;Опора — один рядок на відлік), модельні дані в цьому режимі не генеруються.
Файл калібрування містить коефіцієнти, залишкові відхилення, контрольну точку, походження даних та ідентифікатор.
"""
import csv
import hashlib
import json
import math
import os
import random

from konfig import CHANNELS, cal_file, read_json, write_json
from vymiriuvannia import Hardware, Channel, MEAS

REF_POINTS = [50.0, 100.0, 150.0, 200.0, 250.0]
CONTROL_POINT = 190.0         # незалежна контрольна точка: не входить у МНК, перевіряє поправку
CAL = {
    "n_samples": 60,          # відліків у кожній точці (1 хв при 1 Гц)
    "U_ref": 0.10,            # розширена невизначеність еталона Pt100 + вимірювача, °C (k = 2)
    "block_nonunif": 0.05,    # межа неоднорідності поля блоку калібратора (модель), °C
    "block_stab": 0.02,       # межа нестабільності калібратора за час відліку (модель), °C
    "max_ref_dev": 5.0,       # допустиме відхилення показу еталона від номінальної точки, °C
}
ALL_POINTS = REF_POINTS + [CONTROL_POINT]


def mean(xs):
    return sum(xs) / len(xs)


def stdev(xs):
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def fit_line(x, y):
    """МНК: y = a + b·x."""
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    b = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y)) / sum((xi - mx) ** 2 for xi in x)
    return my - b * mx, b


def simulate_readings(seed=7, hw_seed=None):
    """Модельне калібрування (лише режим sim): {"ref": [...], "samples": {канал: [[відліки точки], ...]},
    "points": [...], "source": "model"}; останній елемент — контрольна точка 190 °C."""
    from dzherela import HW_SEED
    hw = Hardware(hw_seed or HW_SEED)
    rng = random.Random(seed)
    ref_meas, samples = [], {n: [] for n in CHANNELS}
    chans = {n: Channel(n, hw, rng) for n in CHANNELS}
    for T in ALL_POINTS:
        T_block = T + rng.uniform(-CAL["block_stab"], CAL["block_stab"])
        ref_meas.append(T_block + rng.gauss(0, CAL["U_ref"] / 2))
        for n in CHANNELS:
            T_well = T_block + rng.uniform(-CAL["block_nonunif"], CAL["block_nonunif"])
            samples[n].append([chans[n].max31856(T_well, MEAS["T_cj_cal"])[0] for _ in range(CAL["n_samples"])])
    return {"ref": ref_meas, "samples": samples, "points": list(ALL_POINTS),
            "source": f"model (HW_SEED = {hw_seed or HW_SEED}, seed = {seed})"}


def _num(s):
    s = (s or "").strip().replace(",", ".")
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def readings_from_csv(path):
    """Реальне калібрування: CSV «T_еталон;П1;…;Опора», один рядок на відлік. Відліки групуються за
    найближчою номінальною точкою (50…250 °C і контрольна 190 °C). Перевіряються повнота і достовірність."""
    import hashlib
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter=";"))
    head, rows = rows[0], rows[1:]
    idx = {h.strip(): i for i, h in enumerate(head)}
    missing = [n for n in CHANNELS if n not in idx]
    if missing:
        raise ValueError("у файлі калібрування немає каналів: " + ", ".join(missing))
    groups = {T: [] for T in ALL_POINTS}
    for r in rows:
        if not r or not r[0].strip():
            continue
        t_ref = _num(r[0])
        if t_ref is None:
            raise ValueError("недостовірний показ еталона: " + r[0])
        T = min(ALL_POINTS, key=lambda P: abs(P - t_ref))
        if abs(T - t_ref) > CAL["max_ref_dev"]:
            raise ValueError(f"показ еталона {t_ref} °C не належить жодній точці калібрування")
        groups[T].append(r)
    ref, samples = [], {n: [] for n in CHANNELS}
    for T in ALL_POINTS:
        g = groups[T]
        if len(g) < CAL["n_samples"]:
            raise ValueError(f"точка {T:g} °C: {len(g)} відліків, потрібно {CAL['n_samples']}")
        ref.append(mean([_num(r[0]) for r in g]))
        for n in CHANNELS:
            xs = [_num(r[idx[n]]) if idx[n] < len(r) else None for r in g]
            bad = sum(x is None or not (-10.0 <= x <= 300.0) for x in xs)
            if bad:
                raise ValueError(f"точка {T:g} °C, канал {n}: {bad} недостовірних відліків")
            samples[n].append(xs)
    return {"ref": ref, "samples": samples, "points": list(ALL_POINTS),
            "source": f"csv {os.path.basename(path)} sha256 {digest[:16]}"}


def calibrate(readings=None, mode="sim", save=True):
    """Лінійні індивідуальні поправки 12 каналів. У режимі real модельні дані не генеруються і не приймаються."""
    if readings is None:
        if mode != "sim":
            raise ValueError("реальне калібрування: потрібен файл відліків (readings_from_csv), модельні дані не генеруються")
        readings = simulate_readings()
    src = readings.get("source", "model")
    if mode == "real" and src.startswith("model"):
        raise ValueError("модельні відліки не можна використовувати для реального калібрування")
    points = readings.get("points", REF_POINTS[:len(readings["ref"])])
    fit_i = [i for i, T in enumerate(points) if T in REF_POINTS]
    ctl_i = next((i for i, T in enumerate(points) if T == CONTROL_POINT), None)
    if sorted(points[i] for i in fit_i) != REF_POINTS:
        raise ValueError("неповний набір точок калібрування: потрібні " + ", ".join(f"{T:g}" for T in REF_POINTS))
    ref = [readings["ref"][i] for i in fit_i]
    result = {}
    for name in CHANNELS:
        pts = [readings["samples"][name][i] for i in fit_i]
        if any(len(p) < 2 for p in pts):
            raise ValueError(f"канал {name}: недостатньо відліків")
        shown = [mean(p) for p in pts]
        s_pts = [stdev(p) for p in pts]
        n = len(pts[0])
        a, b = fit_line(shown, ref)
        resid = [a + b * x - r for x, r in zip(shown, ref)]
        result[name] = {
            "a": round(a, 5), "b": round(b, 7),
            "shown": [round(x, 4) for x in shown],
            "errors": [round(x - r, 3) for x, r in zip(shown, ref)],
            "s": [round(s, 4) for s in s_pts],
            "s_pooled": round(math.sqrt(mean([s * s for s in s_pts])), 4),
            "n": n,
            "resid": [round(x, 4) for x in resid],
            "s_res": round(math.sqrt(sum(x * x for x in resid) / (len(ref) - 2)), 4),
            "max_resid": round(max(abs(x) for x in resid), 4),
        }
        if ctl_i is not None:
            shown_c = mean(readings["samples"][name][ctl_i])
            result[name]["control"] = {"T_ref": round(readings["ref"][ctl_i], 4), "shown": round(shown_c, 4),
                                       "error": round(a + b * shown_c - readings["ref"][ctl_i], 4)}
    data = {"mode": mode, "source": src, "ref_points": REF_POINTS, "control_point": CONTROL_POINT,
            "ref_measured": [round(x, 4) for x in ref], "formula": "T' = a + b*T", "conditions": CAL,
            "channels": result}
    data["id"] = f"CAL-{mode}-" + hashlib.sha1(json.dumps(data, sort_keys=True, ensure_ascii=False)
                                              .encode("utf-8")).hexdigest()[:10]
    if save:
        write_json(cal_file(mode), data)
    return result


def load_calibration(mode="sim", full=False):
    d = read_json(cal_file(mode))
    if d is None:
        return {}
    return d if full else d["channels"]


def calibration_id(mode="sim"):
    d = read_json(cal_file(mode))
    return d.get("id") if d else None


def correct(name, T, cal):
    if T is None or name not in cal:
        return T
    return cal[name]["a"] + cal[name]["b"] * T


if __name__ == "__main__":
    for name, r in calibrate().items():
        print(name, r["errors"], r["a"], r["b"], r["s_res"])
