"""Аналіз циклу: просторова неоднорідність Δt, часова нестабільність σ_t, сталий режим, прогрів порожньої камери
і відновлення після завантаження, нижня та верхня оцінки витримки металу і класифікація виконання режиму.
Розрахунок не залежить від джерела даних і виконується за збереженими параметрами конкретного циклу.

Метал: ковзне середнє 10 послідовних достовірних відліків, віднесене до середини вікна (компенсація затримки
фільтра); вікно з пропуском або недостовірним відліком не формується, тому пропуски розривають інтервали.
Тривалості — за фактичними часовими мітками. Нижня оцінка — найдовший неперервний інтервал T ≥ T_фарби + U_мет,
верхня — сумарний можливий час T ≥ T_фарби − U_мет.
"""
import csv
import glob
import math
import os

from konfig import AIR, PART_NAMES, PAINT, CTRL, read_json
from kalibrovka import load_calibration, correct, calibration_id
from neviznachenist import THR, scope

STEADY_MIN = 15          # вікно сталого режиму, хв
HEAT_TOL = 2.0           # сталий режим / прогрів / відновлення: усі точки в межах ±2 °C від своїх середніх
FILTER_N = 10            # ковзне середнє металу, відліків
PERIOD_S = 1.0           # номінальний період реєстрації, с
GAP_FACTOR = 1.5         # інтервал між мітками > 1,5 періоду вважається пропуском
T_RANGE = (0.0, 250.0)   # діапазон вимірювання, °C
TIME_U_PERIODS = 2       # невизначеність тривалості інтервалу: по одному періоду на кожній межі

ST_OK = "Підтверджено"
ST_OVER = "Підтверджене перевищення"
ST_SEPARATE = "Потрібна окрема оцінка"
ST_NOT = "Не підтверджено"
ST_EXCL = "Підтвердження неможливе"
STATUSES = (ST_OK, ST_OVER, ST_SEPARATE, ST_NOT, ST_EXCL)


def to_float(s):
    s = (s or "").strip().replace(",", ".")
    if s == "":
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def is_valid(x, rng=T_RANGE):
    return x is not None and math.isfinite(x) and rng[0] <= x <= rng[1]


def load_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f, delimiter=";"))
    header, rows = rows[0], rows[1:]
    data = {name: [] for name in header}
    for r in rows:
        for name, cell in zip(header, r):
            if name == "fault_hex":
                data[name].append(int(cell, 16) if cell.strip() else 0)
            else:
                data[name].append(to_float(cell))
    return data


def meta_path(csv_path):
    return os.path.splitext(csv_path)[0] + ".json"


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def std(xs):
    xs = [x for x in xs if x is not None]
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def period_of(t):
    """Номінальний період реєстрації — медіана різниць міток."""
    d = sorted(b - a for a, b in zip(t, t[1:]) if b > a)
    return d[len(d) // 2] if d else PERIOD_S


def runs(ts, cond, period, gap_factor=GAP_FACTOR):
    """Неперервні інтервали за мітками ts: (i0, i1, тривалість, с). Інтервал розривається, якщо умова
    не виконана (зокрема значення відсутнє) або різниця міток > gap_factor·period. Тривалість = t_last − t_first + period."""
    out, start = [], None
    lim = gap_factor * period
    for i, ok in enumerate(cond):
        cont = start is not None and ok and ts[i] - ts[i - 1] <= lim
        if ok and start is None:
            start = i
        elif start is not None and not cont:
            out.append((start, i, ts[i - 1] - ts[start] + period))
            start = i if ok else None
    if start is not None:
        out.append((start, len(cond), ts[-1] - ts[start] + period))
    return out


def runs_above(xs, limit):
    """Індексні інтервали (початок, кінець), де xs ≥ limit (рівномірні відліки)."""
    return [(a, b) for a, b, _ in runs(list(range(len(xs))), [x is not None and x >= limit for x in xs], 1)]


def moving_average(t, xs, n=FILTER_N, period=None, gap_factor=GAP_FACTOR):
    """Ковзне середнє n послідовних достовірних відліків. Повертає (мітки, значення) тієї ж довжини:
    мітка — середня мітка вікна (затримку фільтра скомпенсовано), значення None, якщо вікно неповне,
    містить недостовірний відлік або пропуск міток."""
    period = period or period_of(t)
    lim = gap_factor * period
    lo, hi = (n - 1) // 2, n // 2
    tf, xf = list(t), [None] * len(xs)
    for i in range(lo, len(xs) - hi):
        w = range(i - lo, i + hi + 1)
        if all(is_valid(xs[j]) for j in w) and all(t[j + 1] - t[j] <= lim for j in w if j + 1 <= w[-1]):
            xf[i] = sum(xs[j] for j in w) / n
            tf[i] = sum(t[j] for j in w) / n
    return tf, xf


def metal_estimates(t, xs, thr_lower=THR["lower"], thr_upper=THR["upper"], t0=None, t_end=None, period=None):
    """Нижня/верхня оцінки витримки (хв), момент досягнення нижнього порогу від t0 (хв), Tmax, повнота даних.
    xs — виправлені покази металу; аналізуються відліки з t0 ≤ t ≤ t_end."""
    t0 = t[0] if t0 is None else t0
    idx = [i for i, ti in enumerate(t) if ti >= t0 and (t_end is None or ti <= t_end)]
    ts, vs = [t[i] for i in idx], [xs[i] for i in idx]
    if not ts:
        return {"lower_min": 0.0, "upper_min": 0.0, "reach_min": None, "Tmax": None, "complete": False,
                "n_invalid": 0, "n_gaps": 0}
    period = period or period_of(t)
    tf, xf = moving_average(ts, vs, period=period)
    lo = runs(tf, [x is not None and x >= thr_lower for x in xf], period)
    up_cond = [(is_valid(v) and v >= thr_upper) or (f is not None and f >= thr_upper) for v, f in zip(vs, xf)]
    up = runs(ts, up_cond, period)
    lower = max((d for _, _, d in lo), default=0.0) / 60
    upper = sum(d for _, _, d in up) / 60
    first = lo[0][0] if lo else None
    n_invalid = sum(not is_valid(v) for v in vs)
    n_gaps = sum(b - a > GAP_FACTOR * period for a, b in zip(ts, ts[1:]))
    vals = [v for v in vs if is_valid(v)]
    return {"lower_min": lower, "upper_min": upper,
            "reach_min": (tf[first] - t0) / 60 if first is not None else None,
            "Tmax": max(vals) if vals else None, "complete": n_invalid == 0 and n_gaps == 0,
            "n_invalid": n_invalid, "n_gaps": n_gaps}


def estimates_by_end(t, xs, ends, thr_lower=THR["lower"], thr_upper=THR["upper"], t0=None, period=None):
    """Оцінки витримки для кількох моментів закінчення циклу t_end (с): фільтр обчислюється один раз;
    для кожного t_end використовуються лише відліки t ≤ t_end (вікна, що виходять за t_end, не формуються)."""
    t0 = t[0] if t0 is None else t0
    idx = [i for i, ti in enumerate(t) if ti >= t0]
    ts, vs = [t[i] for i in idx], [xs[i] for i in idx]
    period = period or period_of(t)
    tf, xf = moving_average(ts, vs, period=period)
    hi = FILTER_N // 2
    out = {}
    for end in ends:
        n = sum(1 for x in ts if x <= end)
        f = xf[:max(n - hi, 0)] + [None] * min(hi, n)
        lo = runs(tf[:n], [x is not None and x >= thr_lower for x in f], period)
        up = runs(ts[:n], [(is_valid(v) and v >= thr_upper) or (g is not None and g >= thr_upper)
                           for v, g in zip(vs[:n], f)], period)
        vals = [v for v in vs[:n] if is_valid(v)]
        out[end] = {"lower_min": max((d for _, _, d in lo), default=0.0) / 60,
                    "upper_min": sum(d for _, _, d in up) / 60,
                    "reach_min": (tf[lo[0][0]] - t0) / 60 if lo else None,
                    "Tmax": max(vals) if vals else None}
    return out


def classify(lower, upper, period=PERIOD_S, lo=PAINT["hold_min"], hi=PAINT["hold_max"], excluded=(), complete=True):
    """Класифікація виконання режиму за нижньою та верхньою оцінками (хв) з урахуванням невизначеності часу."""
    d = TIME_U_PERIODS * period / 60
    if excluded:
        return ST_EXCL
    if lower - d > hi:
        return ST_OVER
    if not complete:
        return ST_EXCL
    if lower < lo:
        return ST_NOT
    if lower - d >= lo and upper + d <= hi:
        return ST_OK
    return ST_SEPARATE


def verdict(hold, lo=PAINT["hold_min"], hi=PAINT["hold_max"]):
    """Спрощена класифікація за однією тривалістю (нижня = верхня)."""
    return classify(hold, hold, lo=lo, hi=hi)


def settle_index(series, targets, tol, i0=0, i1=None):
    """Перший індекс ≥ i0, після якого всі ряди до i1 лишаються в межах ±tol від своїх targets."""
    i1 = len(series[0]) if i1 is None else i1
    last_bad = i0 - 1
    for i in range(i0, i1):
        if any(s[i] is None or abs(s[i] - tg) > tol for s, tg in zip(series, targets)):
            last_bad = i
    k = last_bad + 1
    return k if k < i1 else None


def steady_window(t, data, names, t_end, period, minutes=STEADY_MIN, tol=HEAT_TOL):
    """Сталий режим у вікні (t_end − minutes, t_end]: повне достовірне вікно і всі точки в межах ±tol від своїх середніх."""
    idx = [i for i, ti in enumerate(t) if t_end - minutes * 60 < ti <= t_end]
    full = bool(idx) and (t[idx[-1]] - t[idx[0]] + period) >= minutes * 60 - 1e-9 and \
        all(t[b] - t[a] <= GAP_FACTOR * period for a, b in zip(idx, idx[1:])) and \
        all(is_valid(data[n][i]) for n in names for i in idx)
    means = {n: mean([data[n][i] for i in idx if is_valid(data[n][i])]) for n in names}
    within = full and all(abs(data[n][i] - means[n]) <= tol for n in names for i in idx)
    dev = max((abs(data[n][i] - means[n]) for n in names for i in idx
               if is_valid(data[n][i]) and means[n] is not None), default=None)
    return {"idx": idx, "means": means, "full": full, "within_tol": within, "ok": full and within, "max_dev": dev}


def newest_file(folder):
    files = sorted(glob.glob(os.path.join(folder, "*.csv")), key=os.path.getmtime)
    files = [f for f in files if not f.endswith("_true.csv")]
    return files[-1] if files else None


def cycle_thresholds(meta):
    """Пороги, збережені в метаданих циклу; для старих файлів — поточні узгоджені."""
    th = dict(THR)
    th.update(meta.get("thresholds") or {})
    if "thresholds" not in meta and "threshold" in meta:
        th["lower"] = meta["threshold"]
    return th


def analyze(path, use_cal=True, mode=None, threshold=None, U_air=None, meta=None):
    meta = meta or read_json(meta_path(path), {}) or {}
    mode = mode or meta.get("mode", "sim")
    params = meta.get("params", {})
    th = cycle_thresholds(meta)
    if threshold is not None:
        th["lower"] = threshold
    if U_air is not None:
        th["air_limit"] = PAINT["T_metal"] + U_air
    data = load_csv(path)
    t = data["t_s"]
    period = period_of(t)
    cal = load_calibration(mode) if use_cal else {}
    for name in AIR + PART_NAMES:
        if name in data:
            data[name] = [correct(name, T, cal) if is_valid(T) else None for T in data[name]]
    empty = bool(params.get("empty")) or not any(p in data for p in PART_NAMES)

    excluded = []
    if use_cal and not cal:
        excluded.append("немає калібрування")
    cid = calibration_id(mode) if cal else None
    if use_cal and cal and meta.get("cal_id") and cid != meta["cal_id"]:
        excluded.append("калібрування не відповідає циклу")
    applicable = meta.get("budget_applicable")
    notes = meta.get("scope_notes", [])
    if applicable is None:
        applicable, notes = scope(params)
    if not applicable:
        excluded.append("бюджет невизначеності не поширюється на умови циклу: " + "; ".join(notes))

    res = {"file": os.path.basename(path), "mode": mode, "calibrated": bool(cal), "cal_id": cid, "empty": empty,
           "duration_min": (t[-1] - t[0] + period) / 60, "period_s": period, "thresholds": th,
           "threshold": th["lower"], "U_air": th["air_limit"] - PAINT["T_metal"], "air_limit": th["air_limit"],
           "budget_applicable": applicable, "excluded": excluded}

    # момент завантаження — за збереженими параметрами циклу
    load_i = None
    if not empty:
        if "load_min" in params:
            load_i = next((i for i, ti in enumerate(t) if ti >= params["load_min"] * 60), None)
        else:
            for i in range(len(t)):
                if any(data[p][i] is not None and data[p][0] is not None and data[p][i] > data[p][0] + 5
                       for p in PART_NAMES if p in data):
                    load_i = i
                    break
    res["load_min"] = t[load_i] / 60 if load_i is not None else None

    # повітря: вікно сталого режиму — останні 15 хв
    names = [n for n in AIR if n in data and any(x is not None for x in data[n])]
    res["missing_channels"] = [n for n in AIR + PART_NAMES if n not in data or all(x is None for x in data[n])]
    sw = steady_window(t, data, names, t[-1], period)
    res["steady"] = {k: sw[k] for k in ("full", "within_tol", "ok", "max_dev")}
    idx = sw["idx"]
    points = {}
    for name in names:
        vals = [data[name][i] for i in idx if data[name][i] is not None]
        if vals:
            points[name] = {"mean": mean(vals), "min": min(vals), "max": max(vals), "sigma": std(vals)}
    res["points"] = points
    means = {n: p["mean"] for n, p in points.items()}
    res["T_mean"] = mean(list(means.values()))
    res["coldest"] = min(means, key=means.get)
    res["hottest"] = max(means, key=means.get)
    res["dT"] = means[res["hottest"]] - means[res["coldest"]]
    spreads = [max(v) - min(v) for v in ([data[n][i] for n in points] for i in idx) if None not in v]
    res["dT_inst"] = max(spreads) if spreads else None
    res["sigma_t"] = max(p["sigma"] for p in points.values() if p["sigma"] is not None)
    res["sigma_t_point"] = max(points, key=lambda n: points[n]["sigma"] or 0)
    # повітря оцінюється окремо — за мінімальною температурою кожної точки
    res["cold_points"] = [n for n, p in points.items() if p["min"] < res["air_limit"]]
    res["air_status"] = ("усі точки ≥ діагностичного порогу" if not res["cold_points"]
                         else "нижче діагностичного порогу: " + ", ".join(res["cold_points"]))
    ctrl_vals = [data[CTRL][i] for i in idx if data[CTRL][i] is not None] if CTRL in data else []
    res["ctrl"] = mean(ctrl_vals) if ctrl_vals else None
    res["ctrl_dev"] = (res["ctrl"] - res["T_mean"]) if res["ctrl"] is not None else None

    # прогрів порожньої камери (до завантаження) і відновлення після завантаження — окремо
    series = [data[n] for n in names]
    if load_i is not None:
        # достатність прогріву перед завантаженням: 15 хв перед завантаженням — сталий режим?
        pre = steady_window(t, data, names, t[load_i - 1], period)
        res["preload_steady"] = {k: pre[k] for k in ("full", "within_tol", "ok", "max_dev")}
        ref = pre if pre["ok"] else sw            # якщо до завантаження сталого режиму не було — сталі значення кінця циклу
        k = settle_index(series, [ref["means"][n] for n in names], HEAT_TOL, 0, load_i)
    else:
        res["preload_steady"] = None
        k = settle_index(series, [sw["means"][n] for n in names], HEAT_TOL, 0, None)
    res["heat_min"] = t[k] / 60 if k is not None else None
    res["recover_min"] = None
    if load_i is not None:
        k = settle_index(series, [sw["means"][n] for n in names], HEAT_TOL, load_i)
        res["recover_min"] = (t[k] - t[load_i]) / 60 if k is not None else None

    parts = {}
    for p in PART_NAMES:
        if p not in data or load_i is None:
            continue
        e = metal_estimates(t, data[p], th["lower"], th["upper"], t0=t[load_i], period=period)
        e["hold_min"] = e["lower_min"]                  # сумісність: витримка = нижня оцінка
        e["above_min"] = e["upper_min"]
        e["status"] = classify(e["lower_min"], e["upper_min"], period, excluded=excluded, complete=e["complete"])
        e["verdict"] = e["status"]
        if e["Tmax"] is None:
            e["Tmax"] = float("nan")
        parts[p] = e
    res["parts"] = parts
    res["ok"] = not empty and bool(parts) and all(v["status"] == ST_OK for v in parts.values())
    return res


def coverage(path, res, budget, use_cal=True):
    """Лише для симуляції: похибка (виправлений показ − дійсне значення) порівнюється з U.
    Повітря — у вікні сталого режиму, метал — від досягнення нижнього порогу до кінця циклу."""
    true_path = os.path.splitext(path)[0] + "_true.csv"
    if not os.path.exists(true_path) or budget is None:
        return None
    data, true = load_csv(path), load_csv(true_path)
    cal = load_calibration(res["mode"]) if use_cal else {}
    t = data["t_s"]
    idx_air = [i for i, ti in enumerate(t) if ti > t[-1] - STEADY_MIN * 60]
    out = {}
    for group, names in (("air", AIR), ("metal", PART_NAMES)):
        errs = []
        for n in names:
            if n not in true:
                continue
            if group == "air":
                ii = idx_air
            else:
                if n not in res["parts"] or res["parts"][n]["reach_min"] is None:
                    continue
                i0 = next(i for i, ti in enumerate(t) if ti >= (res["load_min"] + res["parts"][n]["reach_min"]) * 60)
                ii = range(i0, len(t))
            for i in ii:
                m, tr = correct(n, data[n][i], cal), true[n][i]
                if m is not None and tr is not None:
                    errs.append(m - tr)
        if errs:
            U = budget[group]["U"]
            out[group] = {"n": len(errs), "mean": mean(errs), "std": std(errs),
                          "max_abs": max(abs(e) for e in errs), "U": U,
                          "within_U": sum(abs(e) <= U for e in errs) / len(errs)}
    return out
