"""Остаточна серія при уставці 200 °C і формування DATA_FOR_DIPLOMA.md.

  python dani_dyplom.py            # серія (калібрування, порожня камера, 3 цикли) + DATA_FOR_DIPLOMA.md
  python dani_dyplom.py --no-run   # лише DATA_FOR_DIPLOMA.md з уже збереженої серії

Усі числа читаються з файлів серії (umovy.json, neviznachenist.json, dani/*.csv, dani/*.json,
dani/kalibrovka_sim.json) та з аналізу її CSV; вручну нічого не підставляється.
"""
import argparse
import glob
import json
import math
import os
import subprocess
import sys

from analiz import analyze, NOT_REACHED, STEADY_MIN, HEAT_TOL, FILTER_N, TIME_U_PERIODS
from kalibrovka import REF_POINTS, load_calibration
from konfig import AIR, PART_NAMES, CHANNELS, PAINT, WHERE, CS_PINS, BASE, report_dir, read_json
from model_pechi import PHYS, derived, part_geometry, SIGMA, time_constant
from skhema import COORDS
from vymiriuvannia import MEAS, contact_beta, contact_resistances, tau_air
from zvit import c

FINAL = "pidsumkova_200"
SETPOINT = 200.0
OUT = os.path.join(BASE, "DATA_FOR_DIPLOMA.md")


def point_coords():
    """Координати точок, м: X — глибина від дверей (0…3,6 м), Y — ширина від лівої стінки (0…1,8 м),
    Z — висота від поду (skhema.COORDS)."""
    return dict(COORDS)


def run_tests():
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=BASE,
                       capture_output=True, text=True)
    import re
    lines = [re.sub(r" in [0-9.]+s$", "", l) for l in r.stderr.strip().splitlines()
             if l.startswith("Ran ") or l in ("OK",) or l.startswith("FAILED")]
    return " · ".join(lines), r.returncode == 0


def git_rev():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=BASE, capture_output=True,
                              text=True).stdout.strip() or "—"
    except OSError:
        return "—"


def u_rows(b, group):
    return b["channels"][b[group]["worst"]]["rows"]


def write(rdir):
    rel = os.path.relpath(rdir, BASE)
    umovy = read_json(os.path.join(rdir, "umovy.json"))
    b = read_json(os.path.join(rdir, "neviznachenist.json"))
    cal_full = read_json(os.path.join(rdir, "dani", "kalibrovka_sim.json"))
    cal = cal_full["channels"]
    if load_calibration("sim") != cal:
        raise RuntimeError("kalibrovka_sim.json у корені не збігається з калібруванням серії — перезапустіть серію")
    params = umovy["params"]
    files = sorted(f for f in glob.glob(os.path.join(rdir, "dani", "*.csv")) if not f.endswith("_true.csv"))
    res = {os.path.basename(f)[:-4]: analyze(f) for f in files}
    meta = {os.path.basename(f)[:-4]: read_json(f[:-4] + ".json") for f in files}
    empty = res["0_porozhnia"]
    cycles = [res[k] for k in sorted(res) if k != "0_porozhnia"]
    tests, tests_ok = run_tests()
    d = derived()
    geo = part_geometry()

    L = []
    w = L.append
    w("# Дані для дипломної роботи — ІВС температурного поля печі полімеризації")
    w("")
    w("> **Джерело даних: розрахункові (модель, режим `sim`).** " + umovy["source"] + ". "
      "Файл згенеровано автоматично командою `python dani_dyplom.py` з остаточної серії; вручну не редагувати. "
      "Після вимірювань на реальній печі ті самі таблиці отримують з `data/real/` тими самими функціями.")
    w("")
    w(f"- Папка серії: `{rel}/` (графіки, таблиці CSV), сирі ряди 1 Гц і метадані: `{rel}/dani/`")
    w(f"- Відтворюваність: екземпляр датчиків HW_SEED = {umovy['hw_seed']}, порожня камера seed = {umovy['empty_seed']}, "
      "цикли з виробами seed = " + ", ".join(str(r["seed"]) for r in umovy["repeats"]) + f"; версія програми (git) `{git_rev()}`.")
    w("- Повторний запуск дає побайтно ті самі CSV.")
    w("- Дослідження уставок 210 і 220 °C — окремо: `zvit/sim/doslidzhennia_ustavky/`, `results_for_diploma.md`; "
      "в основні таблиці цього файлу не входять.")
    w("")

    w("## 1. Вихідні параметри")
    w("")
    w("### 1.1 Режим")
    w("")
    w("| Параметр | Значення |")
    w("|---|---|")
    w(f"| Уставка регулятора повітря | {c(params['setpoint'], 0)} °C |")
    w(f"| Технологічний поріг металу (фарба) | {c(PAINT['T_metal'], 0)} °C |")
    w(f"| Витримка | {c(PAINT['hold_min'], 0)}–{c(PAINT['hold_max'], 0)} хв |")
    w(f"| Фарба | {PAINT['name']} |")
    w(f"| Завантаження виробів | на {params['load_min']}-й хв |")
    w(f"| Відкриття дверей | {params['door_s']} с (повтори: " + ", ".join(f"{params['door_s'] + r['door_ds']}" for r in umovy["repeats"]) + " с) |")
    w(f"| Тривалість після завантаження | {params['after_load_min']} хв |")
    w(f"| Порожня камера | 90 хв |")
    w(f"| Частота реєстрації | 1 Гц |")
    w("")
    w("### 1.2 Піч")
    w("")
    w("| Параметр | Значення |")
    w("|---|---|")
    rows = [
        ("Камера", f"{c(PHYS['L'])} × {c(PHYS['W'])} × {c(PHYS['H'])} м, V = {c(d['V'], 2)} м³, A_вн = {c(d['A_in'], 2)} м²"),
        ("Нагрівачі", f"{PHYS['n_ten']} ТЕНів × {c(PHYS['P_ten'] / 1000)} кВт = {c(d['P_max'] / 1000, 0)} кВт; C_h = {c(d['C_h'] / 1000, 0)} кДж/К; hA = {c(PHYS['hA_ten'], 0)} Вт/К"),
        ("Циркуляція", f"{c(PHYS['m_circ'])} кг/с"),
        ("Обшивка, стелажі, ізоляція", f"C_w = {c(d['C_w'] / 1000, 0)} кДж/К; h_w = {c(PHYS['h_wall'], 0)} Вт/(м²·К)"),
        ("Ізоляція", f"λ = {c(PHYS['lambda_ins'], 2)} Вт/(м·К), δ = {c(PHYS['delta_ins'] * 1000, 0)} мм, UA = {c(d['UA_ins'], 1)} Вт/К"),
        ("Витяжка / двері", f"{c(PHYS['G_exhaust'], 3)} кг/с / {c(PHYS['G_door'], 2)} кг/с"),
        ("Партія виробів", f"{c(PHYS['m_load'], 0)} кг (повтори ×" + ", ×".join(c(r['m_load'], 2) for r in umovy["repeats"]) + f"), τ = {c(PHYS['tau_load'], 0)} с"),
        ("Регулятор", f"ПІ, K_p = {c(PHYS['Kp'], 2)} 1/К, T_i = {c(PHYS['Ti'], 0)} с"),
        ("Температура цеху", ", ".join(f"{c(r['t_ceh'])}" for r in umovy["repeats"]) + " °C (повтори); 20 °C (порожня)"),
    ]
    for k, v in rows:
        w(f"| {k} | {v} |")
    w("")
    w("### 1.3 Вироби")
    w("")
    h_r = 4 * PHYS["eps_part"] * SIGMA * 463.15 ** 3
    dims = {"Лист": PHYS["sheet"], "Труба": PHYS["tube"], "Опора": PHYS["flange"]}
    desc = {"Лист": "лист {0:g}×{1:g}×{2:g} мм", "Труба": "труба {0:g}×{0:g}×{1:g} мм, L = {2:g} мм",
            "Опора": "фланець {0:g}×{1:g}×{2:g} мм"}
    w("| Виріб | Зразок | Точка | m, кг | A, м² | m/A, кг/м² | τ при 190 °C, с |")
    w("|---|---|---|---|---|---|---|")
    for p in PART_NAMES:
        m, A = geo[p]
        w(f"| {p} | {desc[p].format(*[x * 1000 for x in dims[p]])} | П{params[p]} | {c(m, 3)} | {c(A, 4)} | {c(m / A, 1)} | "
          f"{c(time_constant(p), 0)} |")
    tube0 = time_constant("Труба", ph=dict(PHYS, tube_inner_eff=0.0))
    w(f"\nТруба: прийнято {c(100 * PHYS['tube_inner_eff'], 0)} % ефективної внутрішньої поверхні; чутливість — при 0 % "
      f"τ = {c(tube0, 0)} с. Основна партія {c(PHYS['m_load'], 0)} кг — без маси контрольних зразків.")
    w(f"\nТепловіддача виробів: h = {c(PHYS['h_part'], 0)} Вт/(м²·К) + випромінювання ε = {c(PHYS['eps_part'], 2)} "
      f"(h_вип = {c(h_r, 1)} Вт/(м²·К) при 190 °C); c сталі = 450 + 0,28·T Дж/(кг·К).")
    w("")

    w("## 2. Вимірювальні точки")
    w("")
    w("Осі: X — глибина від дверей (0…3,6 м), Y — ширина від лівої стінки (0…1,8 м), Z — висота від поду (0…2,0 м).")
    w("")
    w("| Канал | Призначення | X, м | Y, м | Z, м | Розташування | CS ESP32 |")
    w("|---|---|---|---|---|---|---|")
    pc = point_coords()
    for i, n in enumerate(AIR):
        x, y, z = pc[i + 1]
        w(f"| {n} | повітря | {c(x, 2)} | {c(y, 2)} | {c(z, 2)} | {WHERE[i]} | GPIO{CS_PINS[n]} |")
    for p in PART_NAMES:
        x, y, z = pc[params[p]]
        w(f"| {p} | метал (контактна ТП) | {c(x, 2)} | {c(y, 2)} | {c(z, 2)} | біля П{params[p]} | GPIO{CS_PINS[p]} |")
    w("")
    w(f"Датчики: термопари K клас 1; повітря — відкритий спай ефективного діаметра {c(MEAS['d_air'] * 1000, 1)} мм "
      f"(τ ≈ {c(tau_air(190), 1)} с при 190 °C, розрахунок); метал — пружинне кріплення, контактна площадка "
      f"Ø{MEAS['d_pad'] * 1000:.0f} мм. Adafruit 3263 (MAX31856, усереднення 4 перетворень), ESP32, SPI: SCK GPIO18, "
      "MISO GPIO19, MOSI GPIO23; реєстрація 1 с, діапазон 0–250 °C. Параметри теплообміну датчиків — розрахункові допущення.")
    w("")

    w("## 3. Калібрування")
    w("")
    cond = cal_full["conditions"]
    w("| Параметр | Значення |")
    w("|---|---|")
    w(f"| Точки | {', '.join(c(T, 0) for T in cal_full['ref_points'])} °C; незалежна контрольна точка "
      f"{c(cal_full['control_point'], 0)} °C (у МНК не входить) |")
    w(f"| Ідентифікатор / походження | {cal_full['id']} / {cal_full['source']} |")
    w(f"| Еталон | Pt100 + вимірювач, U = {c(cond['U_ref'], 2)} °C (k = 2) |")
    w(f"| Калібратор | неоднорідність ±{c(cond['block_nonunif'], 2)} °C, нестабільність ±{c(cond['block_stab'], 2)} °C |")
    w(f"| Відліків у точці | {cond['n_samples']} (1 Гц) |")
    w(f"| T холодного спаю | {c(MEAS['T_cj_cal'], 0)} °C |")
    w(f"| Модель поправки | {cal_full['formula']}, МНК |")
    w("")
    w("| Канал | " + " | ".join(f"Δ{int(T)} до, °C" for T in REF_POINTS)
      + " | a, °C | b | s₁, °C | s_зал, °C | макс. залишок, °C | Δ190 після поправки, °C |")
    w("|---|" + "---|" * (len(REF_POINTS) + 6))
    for n in CHANNELS:
        r = cal[n]
        w(f"| {n} | " + " | ".join(c(e, 3) for e in r["errors"]) + f" | {c(r['a'], 5)} | {c(r['b'], 7)} | "
          f"{c(r['s_pooled'], 4)} | {c(r['s_res'], 4)} | {c(r['max_resid'], 4)} | {c(r['control']['error'], 3)} |")
    w("")
    w(f"Таблиця: `{rel}/kalibrovka.csv`, графік: `{rel}/4_kalibrovka.png`, коефіцієнти: `{rel}/dani/kalibrovka_sim.json`.")
    w("")

    w("## 4. Бюджет невизначеності")
    w("")
    mc = b.get("model_check", {})
    w(f"Бюджет складено зі складових для базових умов (уставка 200 °C); на інші умови автоматично не поширюється. "
      f"k = {c(b['k'], 0)}. Розрахункові U округлено в бік збільшення до прийнятих значень; проєктна межа "
      f"U ≤ {c(b['inputs']['U_LIMIT'], 1)} °C.")
    w("")
    for g, title in (("air", "Повітря"), ("metal", "Метал")):
        ch = b["channels"][b[g]["worst"]]
        tot = sum(x["u"] ** 2 for x in ch["rows"])
        w(f"### 4.{1 if g == 'air' else 2} {title}")
        w("")
        w("| Позн. | Складова | Тип | Розподіл | Межа / значення, °C | u_i, °C | Внесок, % | ν_i |")
        w("|---|---|---|---|---|---|---|---|")
        for x in ch["rows"]:
            nu = "∞" if x["nu"] in ("inf", math.inf) else str(int(float(x["nu"])))
            lim = c(x["limit"], 8) if x["limit"] < 0.01 else c(x["limit"], 3)
            w(f"| {x['sym']} | {x['name']} | {x['type']} | {x['dist']} | {lim} | {c(x['u'], 4)} | "
              f"{c(100 * x['u'] ** 2 / tot, 1)} | {nu} |")
        nu_eff = ch["nu_eff"]
        nu_eff = "∞" if nu_eff in ("inf", math.inf) else str(int(float(nu_eff)))
        w(f"| **u_c** | | | | | **{c(ch['uc'], 4)}** | 100 | ν_eff = {nu_eff} |")
        w(f"| **U (k = {c(b['k'], 0)})** | розрахункова | | | | **{c(ch['U'], 3)}** | | |")
        w(f"| **U прийнята** | | | | | **{c(b[g]['U'], 1)}** | | |")
        w("")
    th = b["thresholds"]
    w("### 4.3 Пороги")
    w("")
    w("| Величина | Значення |")
    w("|---|---|")
    w(f"| U повітря (k = 2): розрахункова / прийнята | {c(b['air']['U_calc'], 3)} / **{c(b['air']['U'], 1)} °C** |")
    w(f"| U металу (k = 2): розрахункова / прийнята | {c(b['metal']['U_calc'], 3)} / **{c(b['metal']['U'], 1)} °C** |")
    w(f"| Діагностичний поріг повітря {c(PAINT['T_metal'], 0)} + U_пов | **{c(th['air_limit'], 1)} °C** |")
    w(f"| Нижній поріг металу {c(PAINT['T_metal'], 0)} + U_мет (нижня оцінка витримки) | **{c(th['lower'], 1)} °C** |")
    w(f"| Поріг оцінки можливого перевищення часу {c(PAINT['T_metal'], 0)} − U_мет (верхня оцінка) | **{c(th['upper'], 1)} °C** |")
    w("")
    chk = b["calibration_check"]
    bad = [i for i in chk["items"] if not i[3]]
    w(f"Перевірка припущень бюджету за результатами калібрування ({len(chk['items'])} умов: повторюваність, залишок поправки, "
      f"контрольна точка, еталон): " + ("усі виконано." if chk["ok"] else "не виконано — " + "; ".join(i[0] for i in bad) + "."))
    if mc:
        w("")
        w("Методичні похибки моделі вимірювального каналу в базовому режимі (розрахунок, лише sim):")
        w("")
        w("| Складова | ΔT з моделі, К | Межа з моделі, °C | Межа в бюджеті, °C | Виконано |")
        w("|---|---|---|---|---|")
        for g, name in (("air", "випромінювання (повітря)"), ("metal", "контакт (метал)")):
            if g in mc:
                v = mc[g]
                w(f"| {name} | {c(v['dT'], 1)} | {c(v['model'], 3)} | {c(v['limit'], 2)} | {'так' if v['ok'] else 'ні'} |")
        w(f"\nКонтактна ТП: β = {c(contact_beta(190), 3)} (площадка Ø{MEAS['d_pad'] * 1000:.0f} мм, "
          f"h_к = {c(MEAS['h_contact'], 0)} Вт/(м²·К), пружинне притискання).")
    w("")
    w(f"Таблиці: `{rel}/neviznachenist_povitria.csv`, `{rel}/neviznachenist_metal.csv`, `{rel}/neviznachenist_kanaly.csv`, "
      f"`{rel}/neviznachenist_perevirka.csv`; графік `{rel}/5_neviznachenist.png`; повний бюджет `{rel}/neviznachenist.json`.")
    w("")

    w("## 5. Порожня камера")
    w("")
    w("| Показник | Значення |")
    w("|---|---|")
    w(f"| Середня температура повітря (останні {STEADY_MIN} хв) | {c(empty['T_mean'], 2)} °C |")
    w(f"| Просторова неоднорідність Δt | **{c(empty['dT'], 2)} °C** ({empty['hottest']} − {empty['coldest']}) |")
    w(f"| Найбільший миттєвий розкид | {c(empty['dT_inst'], 2)} °C |")
    w(f"| Часова нестабільність σ_t (макс.) | **{c(empty['sigma_t'], 3)} °C** ({empty['sigma_t_point']}) |")
    w(f"| Сталий режим (повне достовірне вікно {STEADY_MIN} хв, ±{c(HEAT_TOL, 0)} °C) | "
      f"{'так' if empty['steady']['ok'] else 'ні'} (макс. відхилення {c(empty['steady']['max_dev'], 2)} °C) |")
    w(f"| Час прогріву (±{c(HEAT_TOL, 0)} °C від сталих значень) | **{c(empty['heat_min'])} хв** |")
    w(f"| Діагностичний поріг повітря / точки з мінімумом нижче | {c(empty['air_limit'], 1)} °C / "
      f"{', '.join(empty['cold_points']) or 'немає'} |")
    if empty["ctrl"] is not None:
        w(f"| Регулятор (модель) / відхилення від середньої | {c(empty['ctrl'], 2)} / {c(empty['ctrl_dev'], 2)} °C |")
    w("")
    w("| Точка | Розташування | Середня, °C | Мін, °C | Макс, °C | σ_t, °C |")
    w("|---|---|---|---|---|---|")
    for i, n in enumerate(AIR):
        p = empty["points"][n]
        w(f"| {n} | {WHERE[i]} | {c(p['mean'], 2)} | {c(p['min'], 2)} | {c(p['max'], 2)} | {c(p['sigma'], 3)} |")
    w("")
    w(f"Файли: `{rel}/0_porozhnia/` (`pokaznyky.csv`, `povitria.csv`, `1_povitria.png`, `3_tochky.png`); "
      f"дані `{rel}/dani/0_porozhnia.csv`.")
    w("")

    w("## 6. Цикли з виробами")
    w("")
    w(f"Режим {c(PAINT['hold_min'], 0)}–{c(PAINT['hold_max'], 0)} хв. Нижня оцінка — найдовший неперервний інтервал "
      f"T ≥ {c(th['lower'], 1)} °C, верхня — сумарний можливий час T ≥ {c(th['upper'], 1)} °C (ковзне середнє "
      f"{FILTER_N} відліків, тривалості за мітками часу, невизначеність тривалості {TIME_U_PERIODS} с); "
      "час відлічується від завантаження.")
    w("")
    w("### 6.1 Поле повітря")
    w("")
    w("| Цикл | Середня, °C | Δt, °C | σ_t, °C | Прогрів камери, хв | Сталий режим перед завантаженням | "
      "Відновлення після завантаження, хв | Точки з мінімумом < діагн. порогу |")
    w("|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(cycles):
        pre = r.get("preload_steady") or {}
        w(f"| {i + 1} | {c(r['T_mean'], 2)} | {c(r['dT'], 2)} | {c(r['sigma_t'], 3)} | {c(r['heat_min'])} | "
          f"{'так' if pre.get('ok') else 'ні'} (макс. відхилення {c(pre.get('max_dev'), 2)} °C) | {c(r['recover_min'])} | "
          f"{', '.join(r['cold_points']) or 'немає'} |")
    w("")
    for i, r in enumerate(cycles):
        v = meta[f"{i + 1}_vyroby"]["variation"]
        w(f"### 6.{i + 2} Цикл {i + 1} (seed {v['seed']}, T цеху {c(v['t_ceh'])} °C, двері "
          f"{params['door_s'] + v['door_ds']} с, партія ×{c(v['m_load'], 2)})")
        w("")
        w("| Виріб | Точка | Досягнення нижнього порогу, хв | Нижня оцінка, хв | Верхня оцінка, хв | Tmax, °C | Класифікація |")
        w("|---|---|---|---|---|---|---|")
        for p in PART_NAMES:
            x = r["parts"][p]
            w(f"| {p} | П{params[p]} | {c(x['reach_min']) if x['reach_min'] is not None else 'не досягає'} | "
              f"{c(x['lower_min']) if x['lower_min'] else NOT_REACHED} | {c(x['upper_min']) if x['upper_min'] else NOT_REACHED} | {c(x['Tmax'])} | {x['status']} |")
        w("")
    w("### 6.5 Зведення трьох циклів")
    w("")
    w("| Виріб | Досягнення нижнього порогу, хв (1 / 2 / 3) | Нижня оцінка, хв (1 / 2 / 3) | Верхня оцінка, хв (1 / 2 / 3) | "
      "Tmax, °C (1 / 2 / 3) | Класифікація |")
    w("|---|---|---|---|---|---|")
    for p in PART_NAMES:
        xs = [r["parts"][p] for r in cycles]
        w(f"| {p} | " + " / ".join(c(x["reach_min"]) if x["reach_min"] is not None else "—" for x in xs) + " | "
          + " / ".join(c(x["lower_min"]) if x["lower_min"] else NOT_REACHED for x in xs) + " | " + " / ".join(c(x["upper_min"]) if x["upper_min"] else NOT_REACHED for x in xs) + " | "
          + " / ".join(c(x["Tmax"]) for x in xs) + " | " + " / ".join(x["status"] for x in xs) + " |")
    ok_all = all(r["ok"] for r in cycles)
    w("")
    w(f"**Перевірка режиму:** " + ("виконання режиму підтверджено для всіх виробів у всіх циклах." if ok_all else
      "виконання режиму підтверджено не для всіх виробів — " + "; ".join(
          f"{p}: " + ", ".join(sorted(set(r['parts'][p]['status'] for r in cycles))) for p in PART_NAMES) + "."))
    w("")
    w(f"Файли: `{rel}/vyroby_seriia.csv`, `{rel}/pole_seriia.csv`, `{rel}/6_vytrymka_seriia.png`, "
      f"`{rel}/N_vyroby/` (`vyroby.csv`, `pokaznyky.csv`, `povitria.csv`, `1_povitria.png`, `2_vyroby.png`, `3_tochky.png`); "
      f"дані `{rel}/dani/N_vyroby.csv`, метадані `{rel}/dani/N_vyroby.json`.")
    w("")
    cov = os.path.join(rdir, "pokryttia_U.csv")
    if os.path.exists(cov):
        w(f"Перевірка покриття U за дійсними температурами моделі: `{rel}/pokryttia_U.csv`.")
        w("")

    w("## 7. Формули")
    w("")
    w("**Теплова модель (зосереджені ємності, Δτ = 0,5 с):**")
    w("")
    w("- C_h·dT_h/dτ = P − (hA)_ТЕН·(T_h − T_a)")
    w("- C_a·dT_a/dτ = (hA)_ТЕН·(T_h − T_a) − h_w·A·(T_a − T_w) − ṁ_вит·c_p·(T_a − T_ц) − ṁ_дв·c_p·(T_a − T_ц)·[двері] − Q_партія − Q_вироби,конв")
    w("- C_w·dT_w/dτ = h_w·A·(T_a − T_w) − UA_із·(T_w − T_ц) − Q_вироби,вип")
    w("- m·c(T)·dT/dτ = A·[h·(T_пов,лок − T) + ε·σ·(T_w⁴ − T⁴)] — виріб")
    w("- T_i = T_a + α_i·ΔT_цирк − β_i·(T_a − T_ц) − γ_i·(T_a − T_ц)·[двері] — локальна температура точки (з інерцією τ_i)")
    w("- u = K_p·(e + ∫e dτ/T_i), 0 ≤ u ≤ 1, P = u·P_max — регулятор")
    w("")
    w("**Вимірювальний канал:**")
    w("")
    w("- Повітря: T_д = T_пов + ε·σ·(T_оточ⁴ − T_пов⁴)/(h_д + 4εσT³)")
    rr = contact_resistances(190)
    w(f"- Метал: T_д = T_s + β·(T_пов − T_s), β = R_к/(R_к + R_пов) = {c(rr['R_c'], 1)}/({c(rr['R_c'], 1)} + {c(rr['R_air'], 1)}) = {c(contact_beta(190), 3)}")
    w("- MAX31856: U = [E(T_д + δ_ТП) − E(T_ХС)]·(1 + δ_k) + U_0; T = E⁻¹(U + E(T_ХС,вим)) + шум; крок 0,0078125 °C; E — НСХ K (NIST ITS-90)")
    w("")
    w("**Калібрування:** T' = a + b·T; b = Σ(x − x̄)(y − ȳ)/Σ(x − x̄)², a = ȳ − b·x̄; s_зал = √(Σr²/(n − 2)).")
    w("")
    w("**Невизначеність:** u_c = √(Σu_i²); U = k·u_c, k = 2; ν_eff = u_c⁴/Σ(u_i⁴/ν_i); рівномірний розподіл u = a/√3; "
      "значення складових — розділ 3; перевірка методичних похибок моделі: "
      "випромінювання a = |ε·σ·((T − ΔT_ок)⁴ − T⁴)|/(h_д + 4εσT³), контакт a = β·ΔT_пов–м.")
    w("")
    w("**Пороги:** T_пов,діагн = T_фарби + U_пов; T_ниж = T_фарби + U_мет; T_верх = T_фарби − U_мет.")
    w("")
    w(f"**Показники:** Δt = max_i T̄_i − min_i T̄_i (середні за останні {STEADY_MIN} хв, 9 точок повітря); "
      f"σ_t = max_i √(Σ(T_ij − T̄_i)²/(n − 1)) у тому ж вікні; час прогріву — момент, після якого всі 9 точок лишаються в межах "
      f"±{c(HEAT_TOL, 0)} °C від своїх сталих середніх (для циклів — до завантаження); відновлення — те саме після завантаження; "
      f"сталий режим — повне достовірне вікно {STEADY_MIN} хв, усі точки в межах ±{c(HEAT_TOL, 0)} °C від своїх середніх; "
      f"метал — ковзне середнє {FILTER_N} послідовних достовірних відліків, віднесене до середньої мітки вікна; "
      "нижня оцінка t_ниж — найдовший неперервний інтервал T ≥ T_ниж, верхня t_верх — сума інтервалів T ≥ T_верх; "
      "пропуски і недостовірні відліки розривають інтервали; δt = 2 с. "
      f"Класифікація: t_ниж − δt > {c(PAINT['hold_max'], 0)} — «Перетримка»; t_ниж < {c(PAINT['hold_min'], 0)} — "
      f"«Недотримка» (t_ниж = 0 — «Не досяг температури»); t_ниж − δt ≥ {c(PAINT['hold_min'], 0)} і t_верх + δt ≤ {c(PAINT['hold_max'], 0)} — «Норма»; "
      "інакше — «Можлива перетримка»; недостовірні дані, відсутність калібрування або умови поза бюджетом — "
      "«Підтвердження неможливе».")
    w("")

    w("## 8. Зміни програми та тести")
    w("")
    w("Повний перелік змін за файлами — `CHANGELOG.md`.")
    w("")
    w(f"**Автоматичні тести** (`python -m unittest discover -s tests`): {tests}" + ("" if tests_ok else " — **ПОМИЛКА**"))
    w("")
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    return OUT


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-run", action="store_true")
    a = ap.parse_args()
    rdir = os.path.join(report_dir("sim"), FINAL)
    if not a.no_run:
        from eksperyment import run_series
        from oven import load_params
        run_series(dict(load_params(), setpoint=SETPOINT), FINAL)
    print("Записано:", write(rdir))
