"""Дослідження режимів: уставка повітря 200, 210, 220 °C при режимі фарби 190 °C за металом, витримка 12–20 хв.

Для кожної уставки (розрахункові дані, режим "sim"):
  1) розрахункові умови режиму (ΔT повітря–поверхні для випромінювання, ΔT повітря–метал на початку витримки)
     -> перевірка методичних похибок моделі каналу проти меж бюджету; пороги 192,1 / 187,9 °C;
  2) цикл порожньої камери: Δt, σ_t, прогрів;
  3) три повторні цикли з виробами з довгим перебуванням після завантаження (D_MAX), щоб визначити
     час досягнення порогу кожним виробом, нижню й верхню оцінки витримки як функцію тривалості циклу D;
  4) класифікація для стандартного циклу (D з parametry.json) і вікно D з підтвердженням для всіх виробів.
Бюджет невизначеності складено лише для базових умов (200 °C): для 210 і 220 °C оцінки витримки наводяться
орієнтовно, підтвердження відповідності не виконується.
Критерій порівняння режимів (визначено до розрахунку, без підгонки):
  К1 — найбільша кількість виробів, для яких виконання режиму підтверджується в усіх повторах при одному D;
  К2 — ширина вікна D для цього набору виробів;  К3 — нижча Tmax металу, менша енергія.
Запуск:  python doslidzhennia.py
"""
import json
import math
import os

from matplotlib.figure import Figure

from analiz import analyze, coverage, load_csv, mean, std, estimates_by_end, classify, ST_OK
from dzherela import SimSource
from kalibrovka import calibrate, load_calibration, correct
from konfig import AIR, PART_NAMES, PAINT, BASE, data_dir, report_dir, write_json
from model_pechi import Oven, PHYS, derived, part_geometry, c_steel
from neviznachenist import budget, THR
from oven import load_params
from zapys import Recorder, run_cycle
from zvit import make_report, calibration_tables, budget_tables, table, c
from eksperyment import REPEATS, EMPTY_SEED

SETPOINTS = [200.0, 210.0, 220.0]
D_MAX = 70                 # хв після завантаження у розрахункових циклах
D_GRID = list(range(5, D_MAX + 1))
NAME = "doslidzhennia_ustavky"
ALT_PLACEMENT = {"Опора": 8}   # додатковий сценарій: опора в найгарячішій точці


def regime_stats(params, threshold, seed=101, steady_min=15):
    """Дійсні (модельні) умови режиму: T_nom, dT_env у сталому режимі, dT повітря–метал при досягненні порогу."""
    o = Oven(params, seed=seed)
    n = o.total_seconds()
    air_env, parts_hist, power = [], [], []
    for _ in range(n):
        o.step()
        st = o.true_state()
        power.append(st["power"])
        if o.t > n - steady_min * 60:
            air_env.append((st["air"], st["env"]))
        parts_hist.append({p: st["parts"][p] for p in PART_NAMES} if o.loaded else None)
    T_nom = mean([mean(a) for a, _ in air_env])
    dT_env = max(abs(x - e) for a, en in air_env for x, e in zip(a, en))
    eb = o.energy_balance()
    return {"T_nom": T_nom, "dT_env": dT_env, "parts_hist": parts_hist, "power": power, "energy": eb}


def dT_at_reach(stats, threshold):
    out = {}
    for p in PART_NAMES:
        for h in stats["parts_hist"]:
            if h and h[p][0] >= threshold:
                out[p] = h[p][1] - h[p][0]
                break
    return out


def regime_budget(params, cal, seed=101):
    """Бюджет базових умов (узгоджені складові) + розрахункові умови режиму з моделі для перевірки
    методичних похибок (ΔT повітря–поверхні для випромінювання, ΔT повітря–метал при досягненні порогу)."""
    stats = regime_stats(params, THR["lower"], seed)
    dts = dT_at_reach(stats, THR["lower"])
    regime = {"T_nom": stats["T_nom"], "dT_env": stats["dT_env"],
              "dT_air_metal": max(dts.values()) if dts else None, "dT_at_reach": dts}
    b = budget("sim", cal, save=False, regime=regime, params=params)
    return b, stats


def metal_series(path, res):
    """Виправлені покази металу від моменту завантаження: {виріб: (мітки від завантаження, с; значення)}."""
    data = load_csv(path)
    cal = load_calibration("sim")
    t = data["t_s"]
    i0 = next(i for i, ti in enumerate(t) if ti >= res["load_min"] * 60)
    ts = [ti - t[i0] for ti in t[i0:]]
    return {p: (ts, [correct(p, x, cal) for x in data[p][i0:]]) for p in PART_NAMES}


def hold_within(xs, thr, dt_s, D_min, thr_upper=None):
    """Нижня оцінка витримки (хв) для циклу тривалістю D_min після завантаження (рівномірні відліки)."""
    t = [i * dt_s for i in range(len(xs))]
    e = estimates_by_end(t, xs, [D_min * 60], thr, thr_upper if thr_upper is not None else thr - 4.2, t0=0, period=dt_s)
    return e[D_min * 60]["lower_min"]


def status(lower, upper, applicable=True):
    return classify(lower, upper, excluded=[] if applicable else ["бюджет не поширюється на умови"])


def windows(holds_by_D, parts, uppers_by_D=None):
    """Значення D, за яких для всіх виробів з parts в усіх повторах виконання режиму підтверджується
    (нижня оцінка ≥ 12 хв, верхня ≤ 20 хв з урахуванням невизначеності часу). Без uppers_by_D верхня = нижня."""
    uppers_by_D = uppers_by_D or holds_by_D
    return [D for D in D_GRID if all(classify(lo, up) == ST_OK for p in parts
                                     for lo, up in zip(holds_by_D[D][p], uppers_by_D[D][p]))]


def best_set(holds_by_D, uppers_by_D=None):
    """К1: найбільший набір виробів, для якого існує спільне вікно D."""
    from itertools import combinations
    for k in (3, 2, 1):
        best = None
        for s in combinations(PART_NAMES, k):
            w = windows(holds_by_D, s, uppers_by_D)
            if w and (best is None or len(w) > len(best[1])):
                best = (list(s), w)
        if best:
            return best
    return ([], [])


def run_setpoint(sp, base, cal, ddir, rdir, placement=None, tag=None, log=print):
    tag = tag or f"{int(sp)}"
    p_long = dict(base, setpoint=sp, after_load_min=D_MAX, **(placement or {}))
    b, stats = regime_budget(p_long, cal)
    thr, thr_up = b["thresholds"]["lower"], b["thresholds"]["upper"]
    log(f"  уставка {sp:g}: пороги {thr:.2f} / {thr_up:.2f} °C, бюджет "
        + ("поширюється" if b["applicable"] else "не поширюється (" + "; ".join(b["scope_notes"]) + ")"))
    common = {"thresholds": b["thresholds"], "threshold": thr, "U_air": b["air"]["U"], "U_metal": b["metal"]["U"],
              "budget_applicable": b["applicable"], "scope_notes": b["scope_notes"], "cal_id": b["cal_id"],
              "regime": b["regime"]}
    sub_d, sub_r = os.path.join(ddir, tag), os.path.join(rdir, tag)
    os.makedirs(sub_r, exist_ok=True)

    r_empty = None
    if placement is None:
        pe = dict(base, setpoint=sp, empty=True, empty_min=90)
        path = run_cycle(SimSource(pe, seed=EMPTY_SEED), Recorder("sim", "0_porozhnia", sub_d, dict(common, params=pe)))
        r_empty = analyze(path)
        r_empty["coverage"] = coverage(path, r_empty, b)
        make_report(path, params=pe, res=r_empty, out=os.path.join(sub_r, "0_porozhnia"))

    reps = []
    for i, v in enumerate(REPEATS):
        p = dict(p_long, door_s=base["door_s"] + v["door_ds"])
        src = SimSource(p, seed=v["seed"], t_ceh=v["t_ceh"], age_years=v["age_years"],
                        phys={"m_load": PHYS["m_load"] * v["m_load"]})
        path = run_cycle(src, Recorder("sim", f"{i + 1}_vyroby", sub_d, dict(common, params=p, variation=v)))
        r = analyze(path)
        r["coverage"] = coverage(path, r, b)
        r["energy"] = src.oven.energy_balance()
        series = metal_series(path, r)
        est = {pp: estimates_by_end(*series[pp], [D * 60 for D in D_GRID], thr, thr_up, t0=0) for pp in PART_NAMES}
        r["hold_D"] = {D: {pp: est[pp][D * 60]["lower_min"] for pp in PART_NAMES} for D in D_GRID}
        r["upper_D"] = {D: {pp: est[pp][D * 60]["upper_min"] for pp in PART_NAMES} for D in D_GRID}
        r["Tmax_D"] = {D: {pp: est[pp][D * 60]["Tmax"] for pp in PART_NAMES} for D in D_GRID}
        if i == 0:
            make_report(path, params=p, res=r, out=os.path.join(sub_r, "1_vyroby"))
        reps.append(r)

    holds_by_D = {D: {pp: [r["hold_D"][D][pp] for r in reps] for pp in PART_NAMES} for D in D_GRID}
    uppers_by_D = {D: {pp: [r["upper_D"][D][pp] for r in reps] for pp in PART_NAMES} for D in D_GRID}
    parts_ok, win = best_set(holds_by_D, uppers_by_D)
    D_std = base["after_load_min"]
    load_s = base["load_min"] * 60
    E_std = sum(stats["power"][:int(load_s + D_std * 60)]) / 3.6e6
    return {"setpoint": sp, "tag": tag, "placement": {pp: p_long[pp] for pp in PART_NAMES},
            "budget": b, "threshold": thr, "thr_upper": thr_up, "applicable": b["applicable"],
            "empty": r_empty, "reps": reps, "holds_by_D": holds_by_D, "uppers_by_D": uppers_by_D,
            "best_parts": parts_ok, "window": win, "window_all": windows(holds_by_D, PART_NAMES, uppers_by_D),
            "D_std": D_std, "E_std_kWh": E_std, "P_steady_kW": mean(stats["power"][-900:]) / 1000,
            "energy_check": stats["energy"]}


def sensitivity_h(sp, base, thr, values=(12.0, 20.0, 30.0)):
    """Чутливість часу досягнення порогу (дійсні T моделі) до коефіцієнта тепловіддачі виробів h."""
    out = {}
    for h in values:
        p = dict(base, setpoint=sp, after_load_min=D_MAX)
        o = Oven(p, seed=101, phys={"h_part": h})
        reach = {}
        while o.t < o.total_seconds():
            o.step()
            if o.loaded:
                for name in PART_NAMES:
                    if name not in reach and o.parts[name] >= thr:
                        reach[name] = (o.t - base["load_min"] * 60) / 60
        out[h] = {name: reach.get(name) for name in PART_NAMES}
    return out


def choose(results):
    def key(r):
        Tm = max(max(rep["Tmax_D"][r["window"][0]][p] for rep in r["reps"]) for p in r["best_parts"]) if r["window"] else 999
        return (-len(r["best_parts"]), -len(r["window"]), Tm, r["E_std_kWh"])
    return min(results, key=key)


# ---------------- таблиці, графіки ----------------

def mm(xs):
    xs = [x for x in xs if x is not None]
    return (mean(xs), std(xs) if len(xs) > 1 else 0.0) if xs else (None, None)


def write_tables(rdir, results, cal):
    note = lambda r: "" if r["applicable"] else " (орієнтовно: бюджет не поширюється)"
    rows = [["Уставка, °C", "Бюджет поширюється", "U повітря, °C", "U метал, °C", "Нижній поріг, °C", "Поріг верхньої оцінки, °C",
             "ΔT_пов–пов. (вип.), К", "ΔT пов–метал при порозі, К",
             "Δt порожня, °C", "σ_t порожня, °C", "Прогрів, хв", "Сталий режим (порожня)", "Δt з виробами, °C",
             "σ_t з виробами, °C", "Відновлення, хв", "P сталий, кВт", "E циклу (до D_ст), кВт·год",
             "Підтверджено при D_ст", "Найбільший набір з підтвердженням", "Вікно D, хв", "Вікно D для всіх трьох, хв"]]
    for r in results:
        b, e = r["budget"], r["empty"]
        dts = [rep["dT"] for rep in r["reps"]]
        sig = [rep["sigma_t"] for rep in r["reps"]]
        rec = [rep["recover_min"] for rep in r["reps"]]
        std_ok = [p for p in PART_NAMES if all(classify(rep["hold_D"][r["D_std"]][p], rep["upper_D"][r["D_std"]][p]) == ST_OK
                                               for rep in r["reps"])]
        rows.append([c(r["setpoint"], 0), "так" if r["applicable"] else "ні: " + "; ".join(b["scope_notes"]),
                     c(b["air"]["U"], 1), c(b["metal"]["U"], 1), c(r["threshold"], 1), c(r["thr_upper"], 1),
                     c(b["regime"]["dT_env"], 1), c(b["regime"]["dT_air_metal"], 1),
                     c(e["dT"], 2) if e else "—", c(e["sigma_t"], 3) if e else "—", c(e["heat_min"]) if e else "—",
                     ("так" if e["steady"]["ok"] else "ні") if e else "—",
                     c(mean(dts), 2), c(mean(sig), 3), c(mm(rec)[0]), c(r["P_steady_kW"], 1), c(r["E_std_kWh"], 1),
                     (", ".join(std_ok) or "жоден") + note(r), (", ".join(r["best_parts"]) or "жоден") + note(r),
                     f"{r['window'][0]}–{r['window'][-1]}" if r["window"] else "немає",
                     f"{r['window_all'][0]}–{r['window_all'][-1]}" if r["window_all"] else "немає"])
    table(os.path.join(rdir, "porivniannia_rezhymiv.csv"), rows)

    rows = [["Уставка, °C", "Виріб", "Точка", "Досягнення нижнього порогу, хв (сер. ± s)", "Tmax при D_ст, °C",
             "Нижня оцінка при D_ст, хв (повтори)", "Верхня оцінка при D_ст, хв (повтори)", "Класифікація при D_ст",
             "Вікно D для виробу, хв (усі повтори)", "Tmax при D_max, °C"]]
    for r in results:
        for p in PART_NAMES:
            reach = [rep["parts"][p]["reach_min"] for rep in r["reps"]]
            m, s = mm(reach)
            lows = [rep["hold_D"][r["D_std"]][p] for rep in r["reps"]]
            ups = [rep["upper_D"][r["D_std"]][p] for rep in r["reps"]]
            w = windows(r["holds_by_D"], [p], r["uppers_by_D"])
            vs = sorted(set(status(lo, up, r["applicable"]) for lo, up in zip(lows, ups)))
            rows.append([c(r["setpoint"], 0), p, f"П{r['placement'][p]}",
                         "не досягає" if m is None else f"{c(m)} ± {c(s)}" + ("" if None not in reach else " (не в усіх)"),
                         c(max(rep["Tmax_D"][r["D_std"]][p] for rep in r["reps"])),
                         " / ".join(c(h) for h in lows), " / ".join(c(h) for h in ups), " / ".join(vs),
                         (f"{w[0]}–{w[-1]}" if w else "немає") + note(r),
                         c(max(rep["Tmax_D"][D_MAX][p] for rep in r["reps"]))])
    table(os.path.join(rdir, "vyroby_po_rezhymah.csv"), rows)

    rows = [["D, хв"] + [f"{p} @ {int(r['setpoint'])} °C: {k}" for r in results for p in PART_NAMES
                         for k in ("нижня", "верхня")]]
    for D in D_GRID:
        rows.append([D] + [c(mean((r["holds_by_D"] if k == 0 else r["uppers_by_D"])[D][p]))
                           for r in results for p in PART_NAMES for k in (0, 1)])
    table(os.path.join(rdir, "vytrymka_vid_D.csv"), rows)

    rows = [["Уставка, °C", "Бюджет поширюється", "Примітка", "ΔT повітря–поверхні, К", "Похибка випромінювання (модель), °C",
             "Межа u_вип, °C", "ΔT повітря–метал при порозі, К", "Похибка контакту (модель), °C", "Межа u_конт, °C"]]
    for r in results:
        b = r["budget"]
        mc = b.get("model_check", {})
        a, m = mc.get("air", {}), mc.get("metal", {})
        rows.append([c(r["setpoint"], 0), "так" if r["applicable"] else "ні", "; ".join(b["scope_notes"]) or "базові умови",
                     c(a.get("dT"), 1), c(a.get("model"), 3), c(a.get("limit"), 2),
                     c(m.get("dT"), 1), c(m.get("model"), 3), c(m.get("limit"), 2)])
    table(os.path.join(rdir, "neviznachenist_po_rezhymah.csv"), rows)

    rows = [["Цикл", "Група", "Макс |похибка|, °C", "U, °C", "У межах U, %"]]
    for r in results:
        for i, rep in enumerate(([r["empty"]] if r["empty"] else []) + r["reps"]):
            name = f"{int(r['setpoint'])} °C, " + ("порожня" if rep.get("empty") else f"повтор {i if r['empty'] else i + 1}")
            for g, v in (rep.get("coverage") or {}).items():
                rows.append([name, "повітря" if g == "air" else "метал", c(v["max_abs"], 2), c(v["U"], 2),
                             c(100 * v["within_U"], 1)])
    table(os.path.join(rdir, "pokryttia_U.csv"), rows)


def plots(rdir, results):
    cols = {"Лист": "#8b5cf6", "Труба": "#e8a317", "Опора": "#12a5a5"}
    fig = Figure(figsize=(12, 4), dpi=150)
    for k, r in enumerate(results):
        ax = fig.add_subplot(1, len(results), k + 1)
        for p in PART_NAMES:
            ys = [mean(r["holds_by_D"][D][p]) for D in D_GRID]
            ax.plot(D_GRID, ys, color=cols[p], lw=2, label=p)
        ax.axhspan(PAINT["hold_min"], PAINT["hold_max"], color="#2b8a3e", alpha=0.12)
        if r["window_all"]:
            ax.axvspan(r["window_all"][0], r["window_all"][-1], color="#2b8a3e", alpha=0.25)
        ax.axvline(r["D_std"], color="grey", ls="--", lw=1)
        for p in PART_NAMES:
            ax.plot(D_GRID, [mean(r["uppers_by_D"][D][p]) for D in D_GRID], color=cols[p], lw=1, ls="--")
        ax.set(title=f"Уставка {r['setpoint']:g} °C" + ("" if r["applicable"] else " (орієнтовно)"),
               xlabel="D — час після завантаження, хв",
               ylabel="Витримка, хв (суцільна — нижня, штрих — верхня)" if k == 0 else None, ylim=(0, 50))
        ax.grid(alpha=0.3)
        if k == 0:
            ax.legend(fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(os.path.join(rdir, "7_vytrymka_vid_D.png"))

    fig = Figure(figsize=(12, 4), dpi=150)
    for k, r in enumerate(results):
        ax = fig.add_subplot(1, len(results), k + 1)
        rep = r["reps"][0]
        path = os.path.join(data_dir("sim"), NAME, r["tag"], "1_vyroby.csv")
        series = metal_series(path, rep)
        for p in PART_NAMES:
            ts, xs = series[p]
            ax.plot([x / 60 for x in ts], xs, color=cols[p], lw=1.6, label=p)
        ax.axhline(r["threshold"], color="red", ls=":", lw=1)
        ax.axhline(r["thr_upper"], color="red", ls="--", lw=0.8)
        ax.axvline(r["D_std"], color="grey", ls="--", lw=1)
        ax.set(title=f"Уставка {r['setpoint']:g} °C", xlabel="Час після завантаження, хв",
               ylabel="T металу, °C" if k == 0 else None, ylim=(100, 225))
        ax.grid(alpha=0.3)
        if k == 0:
            ax.legend(fontsize=8, loc="lower right")
    fig.tight_layout()
    fig.savefig(os.path.join(rdir, "8_nagriv_po_rezhymah.png"))

    fig = Figure(figsize=(9, 4), dpi=150)
    ax = fig.add_subplot(111)
    x = range(len(results))
    mcs = [r["budget"].get("model_check", {}) for r in results]
    ax.bar([i - 0.2 for i in x], [m.get("air", {}).get("model", 0) for m in mcs], 0.4, label="випромінювання (модель)")
    ax.bar([i + 0.2 for i in x], [m.get("metal", {}).get("model", 0) for m in mcs], 0.4, label="контакт (модель)")
    ax.axhline(0.80, color="#1c6fb8", ls=":", lw=1, label="межа u_вип 0,80 °C")
    ax.axhline(1.50, color="#d9480f", ls=":", lw=1, label="межа u_конт 1,50 °C")
    ax.set_xticks(list(x), [f"{r['setpoint']:g} °C" for r in results])
    ax.set(ylabel="Межа методичної похибки, °C", title="Методичні похибки моделі каналу проти меж бюджету")
    ax.legend(fontsize=8)
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(rdir, "9_U_po_rezhymah.png"))


def jsonable(o):
    if isinstance(o, float) and (math.isinf(o) or math.isnan(o)):
        return str(o)
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    return o


def run(log=print):
    base = load_params()
    ddir, rdir = os.path.join(data_dir("sim"), NAME), os.path.join(report_dir("sim"), NAME)
    os.makedirs(rdir, exist_ok=True)
    log("Калібрування…")
    cal = calibrate(mode="sim")
    calibration_tables(rdir, cal)
    results = []
    for sp in SETPOINTS:
        results.append(run_setpoint(sp, base, cal, ddir, rdir, log=log))
    main = choose(results)
    log(f"Основний режим за критерієм: {main['setpoint']:g} °C")
    basic = next(r for r in results if r["setpoint"] == base["setpoint"])   # бюджет — лише для базових умов
    budget_tables(rdir, basic["budget"])
    write_json(os.path.join(rdir, "neviznachenist_osnovnyi.json"), jsonable(basic["budget"]))
    log("Додатковий сценарій: опора в П8…")
    alt = run_setpoint(base["setpoint"], base, cal, ddir, rdir, placement=ALT_PLACEMENT,
                       tag=f"{int(base['setpoint'])}_opora_P8", log=log)
    log("Чутливість до h…")
    sens = {r["setpoint"]: sensitivity_h(r["setpoint"], base, r["threshold"]) for r in results}
    rows = [["Уставка, °C", "h, Вт/(м²·К)"] + [f"{p}: досягнення порогу, хв" for p in PART_NAMES] + ["Розрив Опора − Лист, хв"]]
    for sp, d in sens.items():
        for h, rr in d.items():
            gap = (rr["Опора"] - rr["Лист"]) if rr["Опора"] is not None and rr["Лист"] is not None else None
            rows.append([c(sp, 0), c(h, 0)] + [c(rr[p]) if rr[p] is not None else "не досягає" for p in PART_NAMES] + [c(gap)])
    table(os.path.join(rdir, "chutlyvist_h.csv"), rows)
    write_tables(rdir, results, cal)
    write_tables_alt(rdir, alt)
    plots(rdir, results)
    out = {"base_params": base, "setpoints": SETPOINTS, "D_max": D_MAX, "main": main["setpoint"],
           "results": results, "alt": alt, "sens_h": sens}
    write_json(os.path.join(rdir, "rezultaty.json"), jsonable(strip(out)))
    import dyplom
    dyplom.write(os.path.join(BASE, "results_for_diploma.md"), out, cal, rdir)
    log("Готово: " + rdir)
    return out


def write_tables_alt(rdir, alt):
    rows = [["Виріб", "Точка", "Досягнення нижнього порогу, хв", "Нижня…верхня оцінка при D_ст, хв", "Вікно D, хв"]]
    for p in PART_NAMES:
        reach = mm([rep["parts"][p]["reach_min"] for rep in alt["reps"]])[0]
        w = windows(alt["holds_by_D"], [p], alt["uppers_by_D"])
        rows.append([p, f"П{alt['placement'][p]}", c(reach),
                     " / ".join(f"{c(rep['hold_D'][alt['D_std']][p])}…{c(rep['upper_D'][alt['D_std']][p])}" for rep in alt["reps"]),
                     f"{w[0]}–{w[-1]}" if w else "немає"])
    rows.append([])
    rows.append(["Вікно D для всіх трьох", f"{alt['window_all'][0]}–{alt['window_all'][-1]}" if alt["window_all"] else "немає"])
    table(os.path.join(rdir, "dodatkovo_opora_P8.csv"), rows)


def strip(out):
    """Без важких рядів для JSON."""
    def s(r):
        r = dict(r)
        r["reps"] = [{k: v for k, v in rep.items() if k not in ("Tmax_D", "upper_D")} for rep in r["reps"]]
        return r
    return dict(out, results=[s(r) for r in out["results"]], alt=s(out["alt"]))


if __name__ == "__main__":
    run()
