"""Формування results_for_diploma.md з розрахункових результатів doslidzhennia.run().
Усі числа підставляються з розрахунку; при заміні на вимірювання файл генерується заново."""

from analiz import mean, std
from konfig import AIR, PART_NAMES, CHANNELS, PAINT, WHERE
from model_pechi import (PHYS, derived, part_geometry, c_steel, Oven, SIGMA, ALPHA, BETA, GAMMA, TAU_PT,
                         VIEW_HEATER, TURB_SIGMA, TURB_TAU)
from vymiriuvannia import MEAS, contact_beta, tau_air
from kalibrovka import CAL, REF_POINTS, CONTROL_POINT
from zvit import c


def air_props(T):
    Tk = T + 273.15
    rho = 101325 / (287.05 * Tk)
    mu = 1.458e-6 * Tk ** 1.5 / (Tk + 110.4)
    k = 0.0241 * (Tk / 273.15) ** 0.81
    return rho, mu / rho, k


def h_correlations(T=190.0, v=2.0):
    rho, nu, k = air_props(T)
    Pr = 0.70
    out = []
    for name, L in (("Лист 500 мм (пластина, ламінарний шар)", 0.5), ("Фланець 200 мм (пластина)", 0.2)):
        Re = v * L / nu
        out.append((name, Re, 0.664 * Re ** 0.5 * Pr ** (1 / 3) * k / L))
    Re = v * 0.04 / nu
    out.append(("Труба 40×40 (квадратний циліндр, Хільперт)", Re, 0.102 * Re ** 0.675 * Pr ** (1 / 3) * k / 0.04))
    return out


def steady_check(sp, base):
    p = dict(base, setpoint=sp, empty=True, empty_min=120)
    o = Oven(p, seed=1)
    Th_max, t_reach = 0.0, None
    while o.t < o.total_seconds():
        o.step()
        Th_max = max(Th_max, o.T_h)
    d = derived()
    q_ins = d["UA_ins"] * (o.T_w - o.t_ceh)
    q_ex = PHYS["G_exhaust"] * PHYS["cp_air"] * (o.T_a - o.t_ceh)
    L, W, H, t_i = PHYS["L"], PHYS["W"], PHYS["H"], PHYS["delta_ins"]
    A_out = 2 * ((L + 2 * t_i) * (W + 2 * t_i) + (L + 2 * t_i) * (H + 2 * t_i) + (W + 2 * t_i) * (H + 2 * t_i))
    return {"T_a": o.T_a, "T_w": o.T_w, "T_h": o.T_h, "Th_max": Th_max, "P": o.power, "q_ins": q_ins, "q_ex": q_ex,
            "T_skin": o.t_ceh + q_ins / A_out / 10.0, "A_out": A_out, "eb": o.energy_balance()}


def contact_table():
    rows = []
    spot = dict(MEAS, d_pad=0.0011, h_contact=2000.0, h_pad=1e-9)
    rows.append(("Оболонка Ø1,5 притиснута без площадки (пляма ≈1 мм², h_к = 2000)", contact_beta(190, spot)))
    for dp in (0.006, 0.010, 0.015):
        for hc in (500.0, 1000.0, 3000.0):
            mark = " ← базовий" if (dp, hc) == (MEAS["d_pad"], MEAS["h_contact"]) else ""
            rows.append((f"Площадка Ø{dp * 1000:.0f} мм, h_к = {hc:.0f} Вт/(м²·К){mark}",
                         contact_beta(190, dict(MEAS, d_pad=dp, h_contact=hc))))
    return rows


def rng(w):
    return f"{w[0]}–{w[-1]}" if w else "немає"


def write(path, out, cal, rdir):
    R = out["results"]
    main = next(r for r in R if r["setpoint"] == out["main"])
    base = out["base_params"]
    geo = part_geometry()
    d = derived()
    L = []
    w = L.append

    w("# Розрахункові результати для дипломної роботи")
    w("")
    w("> **Статус даних: РОЗРАХУНКОВІ (модель, режим `sim`).** Фізичних вимірювань ще немає. Усі числа нижче "
      "отримано з фізичної моделі печі та моделі вимірювальних каналів. Після вимірювань на реальній печі "
      "їх потрібно замінити: калібрування → `kalibrovka_real.json`, цикли → `data/real/`, аналіз тими самими функціями "
      "(`analiz.py`, `neviznachenist.py`). Файл згенеровано автоматично командою `python doslidzhennia.py`, "
      "вручну його не редагувати.")
    w("")
    w(f"Таблиці CSV і графіки: `{rdir.split('ivs/')[-1]}/`. Сирі ряди 1 Гц: `data/sim/doslidzhennia_ustavky/`.")
    w("")

    # 1
    w("## 1. Вихідні дані")
    w("")
    w(f"- Камера {c(PHYS['L'])} × {c(PHYS['W'])} × {c(PHYS['H'])} м, V = {c(d['V'], 2)} м³, внутрішня поверхня "
      f"A = {c(d['A_in'], 2)} м²; {PHYS['n_ten']} ТЕНів × {c(PHYS['P_ten'] / 1000)} кВт = {c(d['P_max'] / 1000, 0)} кВт; "
      f"примусова циркуляція ≈ {c(PHYS['m_circ'])} кг/с.")
    w(f"- Фарба: {PAINT['name']}. Режим за металом {c(PAINT['T_metal'], 0)} °C, витримка "
      f"{c(PAINT['hold_min'], 0)}–{c(PAINT['hold_max'], 0)} хв.")
    w(f"- Досліджувані уставки повітря: {', '.join(c(s, 0) for s in out['setpoints'])} °C. Завантаження на "
      f"{base['load_min']}-й хв, двері відкриті {base['door_s']} с, стандартна тривалість після завантаження "
      f"D_ст = {base['after_load_min']} хв. Розміщення: " + ", ".join(f"{p} — П{base[p]} ({WHERE[base[p] - 1]})" for p in PART_NAMES) + ".")
    w("- ІВС: 12 термопар K клас 1, 12 × Adafruit 3263 (MAX31856), ESP32, SPI (SCK 18, MISO 19, MOSI 23), "
      "CS 4, 5, 13, 14, 15, 16, 17, 21, 22, 25, 26, 27; опитування 1 Гц.")
    w("")

    # 2
    w("## 2. Параметри теплової моделі та перевірка їх узгодженості")
    w("")
    w("### 2.1 Параметри")
    w("")
    w("| Параметр | Значення | Обґрунтування |")
    w("|---|---|---|")
    rho20, rho190 = air_props(20)[0], air_props(190)[0]
    w(f"| Маса повітря (20 / 190 °C) | {c(rho20 * d['V'], 1)} / {c(rho190 * d['V'], 1)} кг | ρ = p/(R·T) |")
    w(f"| Теплоємність ТЕНів C_h | {c(d['C_h'] / 1000, 0)} кДж/К | {PHYS['n_ten']} × {c(PHYS['m_ten'])} кг сталі × 500 Дж/(кг·К) |")
    w(f"| Теплоємність обшивки, стелажів, ізоляції C_w | {c(d['C_w'] / 1000, 0)} кДж/К | обшивка {c(PHYS['m_lining'], 0)} кг "
      f"(1,5 мм × {c(d['A_in'], 1)} м²) + стелажі {c(PHYS['m_racks'], 0)} кг + {c(PHYS['m_ins_eff'], 0)} кг прогріваємої мінвати |")
    w(f"| ТЕНи → повітря hA | {c(PHYS['hA_ten'], 0)} Вт/К | при 30 кВт перегрів ТЕНа ≈ {c(d['P_max'] / PHYS['hA_ten'], 0)} К |")
    w(f"| Повітря → обшивка h | {c(PHYS['h_wall'], 0)} Вт/(м²·К) | примусова конвекція 15–30 Вт/(м²·К) |")
    w(f"| Ізоляція | λ = {c(PHYS['lambda_ins'], 2)} Вт/(м·К), δ = {c(PHYS['delta_ins'] * 1000, 0)} мм, UA = {c(d['UA_ins'], 1)} Вт/К | мінвата |")
    w(f"| Витяжна вентиляція | {c(PHYS['G_exhaust'], 3)} кг/с ({c(PHYS['G_exhaust'] / rho20 * 3600, 0)} м³/год при 20 °C) | розбавлення летких |")
    w(f"| Газообмін при відкритих дверях | {c(PHYS['G_door'], 2)} кг/с | природна конвекція в отворі |")
    w(f"| Основна партія виробів | {c(PHYS['m_load'], 0)} кг сталі, τ = {c(PHYS['tau_load'], 0)} с | без маси контрольних зразків |")
    w(f"| Регулятор | ПІ: K_p = {c(PHYS['Kp'], 2)} 1/К, T_i = {c(PHYS['Ti'], 0)} с | власна ТП біля ТЕНів |")
    w(f"| Тепловіддача виробів h | {c(PHYS['h_part'], 0)} Вт/(м²·К) + випромінювання ε = {c(PHYS['eps_part'], 2)} | див. 2.3, чутливість — 2.4 |")
    w(f"| c сталі | c(T) = 450 + 0,28·T Дж/(кг·К) | {c(c_steel(20), 0)} при 20 °C, {c(c_steel(200), 0)} при 200 °C |")
    w("")
    w("| Виріб | Розміри зразка | m, кг | A, м² | m/A, кг/м² | τ при 190 °C, с | Bi |")
    w("|---|---|---|---|---|---|---|")
    h_r = 4 * PHYS["eps_part"] * SIGMA * (463.15 ** 3)
    dims = {"Лист": "500×500×1,5 мм", "Труба": "40×40×2 мм, L = 1 м (внутр. поверхня 30 %)", "Опора": "фланець 200×200×16 мм"}
    half = {"Лист": 0.00075, "Труба": 0.002, "Опора": 0.008}
    for p in PART_NAMES:
        m, A = geo[p]
        tau = m / A * c_steel(190) / (PHYS["h_part"] + h_r)
        w(f"| {p} | {dims[p]} | {c(m, 2)} | {c(A, 3)} | {c(m / A, 1)} | {c(tau, 0)} | {c((PHYS['h_part'] + h_r) * half[p] / 50, 4)} |")
    w("")
    w(f"Bi ≪ 0,1 → модель зосередженої ємності для виробів коректна. h_вип = 4εσT³ = {c(h_r, 1)} Вт/(м²·К) при 190 °C.")
    w("")
    w("Поле температур: δ_i = α_i·ΔT_цирк − β_i·(T_a − T_цех) − γ_i·(T_a − T_цех)·[двері], ΔT_цирк = Q_ТЕН→пов/(ṁ_цирк·c_p).")
    w("")
    w("| Точка | Розташування | α | β | γ | τ, с | φ на ТЕНи |")
    w("|---|---|---|---|---|---|---|")
    for i, n in enumerate(AIR):
        w(f"| {n} | {WHERE[i]} | {c(ALPHA[i], 2)} | {c(BETA[i], 3)} | {c(GAMMA[i], 2)} | {TAU_PT[i]} | {c(VIEW_HEATER[i], 3)} |")
    w(f"\nТурбулентні пульсації: AR(1), σ = {c(TURB_SIGMA, 2)} °C, τ = {c(TURB_TAU, 0)} с. "
      "Коефіцієнти α, β, γ — **припущення моделі**: їх треба уточнити за вимірюваннями порожньої камери.")
    w("")

    w("### 2.2 Перевірка узгодженості (розрахунок)")
    w("")
    w("| Уставка, °C | T повітря, °C | T обшивки, °C | T ТЕНів сталий / макс, °C | P сталий, кВт (частка) | Ізоляція, кВт | Витяжка, кВт | T зовн. обшивки, °C | Нев'язка енергії |")
    w("|---|---|---|---|---|---|---|---|---|")
    for r in R:
        s = steady_check(r["setpoint"], base)
        w(f"| {c(r['setpoint'], 0)} | {c(s['T_a'])} | {c(s['T_w'])} | {c(s['T_h'], 0)} / {c(s['Th_max'], 0)} | "
          f"{c(s['P'] / 1000, 2)} ({c(100 * s['P'] / d['P_max'], 0)} %) | {c(s['q_ins'] / 1000, 2)} | {c(s['q_ex'] / 1000, 2)} | "
          f"{c(s['T_skin'], 0)} | {s['eb']['rel']:.1e} |")
    w("")
    w("- Сталий режим: P = втрати через ізоляцію + витяжка (баланс виконується, нев'язка на рівні похибки округлення).")
    w("- Обшивка холодніша за повітря на кілька К: Q = hA·(T_a − T_w) = UA_ізол·(T_w − T_цех).")
    w(f"- Прогрів порожньої камери до сталого стану (±2 °C у всіх точках): "
      + ", ".join(f"{c(r['empty']['heat_min'])} хв при {c(r['setpoint'], 0)} °C" for r in R)
      + ". Перші ~30 хв ТЕНи працюють на 100 % потужності.")
    w("")

    w("### 2.3 Коефіцієнт тепловіддачі виробів: перевірка кореляціями (v = 2 м/с, 190 °C)")
    w("")
    w("| Геометрія | Re | h, Вт/(м²·К) |")
    w("|---|---|---|")
    for name, Re, h in h_correlations():
        w(f"| {name} | {c(Re, 0)} | {c(h, 1)} |")
    w("")
    w(f"Кореляції для спокійного набігаючого потоку дають 8–16 Вт/(м²·К). У печі з рециркуляцією висока турбулентність "
      f"підвищує тепловіддачу, тому прийнято h = {c(PHYS['h_part'], 0)} Вт/(м²·К). **Це найменш визначений параметр моделі**, "
      f"його вплив показано нижче. Уточнити можна за вимірюваною кривою нагріву листа: τ = m·c/(A·h_Σ).")
    w("")
    w("### 2.4 Чутливість часу досягнення порогу до h (дійсні температури моделі, хв після завантаження)")
    w("")
    w("| Уставка, °C | h | Лист | Труба | Опора | Опора − Лист |")
    w("|---|---|---|---|---|---|")
    for sp, dd in out["sens_h"].items():
        for h, rr in dd.items():
            gap = rr["Опора"] - rr["Лист"] if rr["Опора"] is not None and rr["Лист"] is not None else None
            w(f"| {c(sp, 0)} | {c(h, 0)} | " + " | ".join(c(rr[p]) if rr[p] is not None else "не досягає" for p in PART_NAMES)
              + f" | {c(gap)} |")
    w("")
    gaps = [rr["Опора"] - rr["Лист"] for dd in out["sens_h"].values() for rr in dd.values()
            if rr["Опора"] is not None and rr["Лист"] is not None]
    width = PAINT["hold_max"] - PAINT["hold_min"]
    if gaps:
        w(f"Розрив між листом і опорою: {c(min(gaps))}…{c(max(gaps))} хв; ширина вікна режиму — {c(width, 0)} хв "
          + ("(розрив більший в усіх варіантах h)." if min(gaps) > width else "(не в усіх варіантах розрив більший)."))
    w("")

    # 3 formulas
    w("## 3. Формули")
    w("")
    w("**Тепловий баланс (зосереджені ємності, явна схема, Δτ = 0,5 с):**")
    w("")
    w("- ТЕНи: C_h·dT_h/dτ = P − (hA)_ТЕН·(T_h − T_a)")
    w("- Повітря: C_a·dT_a/dτ = (hA)_ТЕН·(T_h − T_a) − h_w·A·(T_a − T_w) − ṁ_вит·c_p·(T_a − T_ц) − ṁ_дв·c_p·(T_a − T_ц)·[двері] − Q_партія − Q_вироби,конв")
    w("- Обшивка: C_w·dT_w/dτ = h_w·A·(T_a − T_w) − UA_із·(T_w − T_ц) − Q_вироби,вип")
    w("- Виріб: m·c(T)·dT/dτ = A·[h·(T_пов,лок − T) + ε·σ·(T_w⁴ − T⁴)]")
    w("- Регулятор ПІ: u = K_p·(e + ∫e dτ / T_i), 0 ≤ u ≤ 1, P = u·30 кВт, e = T_уст − T_рег")
    w("")
    w("**Вимірювальний канал:**")
    w("")
    w(f"- Повітря (випромінювання): T_д = T_пов + ε·σ·(T_оточ⁴ − T_пов⁴)/(h_д + 4εσT_пов³); h_д — Черчилль–Бернштейн для "
      f"відкритого спаю ефективного діаметра {c(MEAS['d_air'] * 1000, 1)} мм; T_оточ = T_w + φ·(T_ТЕН − T_w).")
    w("- Метал (контакт, пружинне кріплення): T_д = T_s + β·(T_пов − T_s), β = R_к/(R_к + R_пов), R_к = 1/(h_к·A_пл) + 1/(4·k_м·r_пл), "
      "R_пов = R_р ∥ R_пл, R_р = 1/√(h·P·k·A) (оболонка як ребро), R_пл = 1/(h_пл·A_пл).")
    w(f"- Інерція: dT_д/dτ = (T_ціль − T_д)/τ_д; повітря τ = ρc·d/(4·(h_д + h_r)) ≈ {c(tau_air(190), 1)} с при 190 °C, "
      f"метал τ = {c(MEAS['tau_metal'], 0)} с.")
    w("- MAX31856: U = [E(T_д + δ_ТП) − E(T_ХС + δ_гр)]·(1 + δ_k) + U_0; T = E⁻¹(U + E(T_ХС,вим)) + шум; квантування 0,0078125 °C. "
      "E — НСХ типу K за NIST ITS-90.")
    w("")
    w("**Калібрування:** T' = a + b·T, МНК за 5 точками (50…250 °C): b = Σ(x − x̄)(y − ȳ)/Σ(x − x̄)², a = ȳ − b·x̄; "
      "s_зал = √(Σr²/(n − 2)).")
    w("")
    w("**Невизначеність (GUM):** u_c = √(Σu_i²), c_i = 1; U = k·u_c, k = 2; ν_eff = u_c⁴/Σ(u_i⁴/ν_i). "
      "Рівномірний розподіл: u = a/√3. Узгоджені складові — розділ 3 диплома; бюджет — для базових умов.")
    w("")
    w("**Пороги:** T_пов,діагн = T_фарби + U_пов; T_ниж = T_фарби + U_мет; T_верх = T_фарби − U_мет.")
    w("")
    w("**Показники:** Δt = max(T̄_i) − min(T̄_i) за останні 15 хв; σ_t = max_i СКВ(T_i) у тому ж вікні; "
      "сталий режим — повне достовірне вікно 15 хв, усі точки в межах ±2 °C від своїх середніх; "
      "прогрів — час, після якого всі 9 точок лишаються в межах ±2 °C від своїх сталих середніх; "
      "метал — ковзне середнє 10 достовірних відліків з компенсацією затримки; нижня оцінка — найдовший неперервний "
      "інтервал T ≥ T_ниж, верхня — сума інтервалів T ≥ T_верх у межах D хвилин після завантаження (за мітками часу).")
    w("")

    # 4 calibration
    w("## 4. Калібрування (розрахункове)")
    w("")
    w(f"Еталон Pt100 + вимірювач, U = {c(CAL['U_ref'], 2)} °C (k = 2); неоднорідність блоку ±{c(CAL['block_nonunif'], 2)} °C, "
      f"нестабільність ±{c(CAL['block_stab'], 2)} °C; {CAL['n_samples']} відліків у кожній точці; ХС при {c(MEAS['T_cj_cal'], 0)} °C; "
      f"незалежна контрольна точка {c(CONTROL_POINT, 0)} °C.")
    w("")
    w("| Канал | " + " | ".join(f"Δ{int(T)}, °C" for T in REF_POINTS)
      + " | a, °C | b | s₁, °C | s_зал, °C | макс. залишок, °C | Δ190 після поправки, °C |")
    w("|---|" + "---|" * (len(REF_POINTS) + 6))
    for n in CHANNELS:
        r = cal[n]
        w(f"| {n} | " + " | ".join(c(e, 2) for e in r["errors"]) + f" | {c(r['a'], 3)} | {c(r['b'], 5)} | "
          f"{c(r['s_pooled'], 3)} | {c(r['s_res'], 3)} | {c(r['max_resid'], 3)} | {c(r['control']['error'], 3)} |")
    w("")
    err = max(abs(e) for n in CHANNELS for e in cal[n]["errors"])
    res = max(cal[n]["max_resid"] for n in CHANNELS)
    ctl = max(abs(cal[n]["control"]["error"]) for n in CHANNELS)
    w(f"До калібрування найбільша похибка {c(err, 2)} °C (допуск класу 1 — ±1,5 °C), після — залишок до {c(res, 3)} °C, "
      f"у контрольній точці — до {c(ctl, 3)} °C.")
    w("")

    # 5 uncertainty
    b = next(r for r in R if r["applicable"])["budget"]
    w("## 5. Бюджет невизначеності (базові умови)")
    w("")
    w("| Позн. | Складова | Тип | Розподіл | Межа / значення, °C | u_i, °C (повітря) | u_i, °C (метал) |")
    w("|---|---|---|---|---|---|---|")
    ra, rm = b["channels"]["П1"]["rows"], b["channels"]["Лист"]["rows"]
    syms = [x["sym"] for x in ra] + [x["sym"] for x in rm if x["sym"] not in {y["sym"] for y in ra}]
    for sym in syms:
        xa = next((x for x in ra if x["sym"] == sym), None)
        xm = next((x for x in rm if x["sym"] == sym), None)
        x = xa or xm
        lim = c(x["limit"], 8) if x["limit"] < 0.01 else c(x["limit"], 3)
        w(f"| {sym} | {x['name']} | {x['type']} | {x['dist']} | {lim} | {c(xa['u'], 4) if xa else '—'} | "
          f"{c(xm['u'], 4) if xm else '—'} |")
    w(f"| u_c | | | | | {c(b['air']['uc'], 4)} | {c(b['metal']['uc'], 4)} |")
    w(f"| U (k = 2), розрахункова | | | | | {c(b['air']['U_calc'], 3)} | {c(b['metal']['U_calc'], 3)} |")
    w(f"| **U прийнята** | | | | | **{c(b['air']['U'], 1)}** | **{c(b['metal']['U'], 1)}** |")
    w("")
    th = b["thresholds"]
    w(f"Пороги: діагностичний повітря {c(th['air_limit'], 1)} °C; нижній металу {c(th['lower'], 1)} °C; "
      f"оцінки можливого перевищення часу {c(th['upper'], 1)} °C. Проєктна межа U ≤ {c(b['inputs']['U_LIMIT'], 1)} °C.")
    w("")
    w("### 5.1 Перевірка припущень бюджету (розрахунок)")
    w("")
    w("| Уставка, °C | Бюджет поширюється | ΔT повітря–поверхні, К | Випромінювання (модель), °C | Межа, °C | "
      "ΔT повітря–метал при порозі, К | Контакт (модель), °C | Межа, °C |")
    w("|---|---|---|---|---|---|---|---|")
    for r in R:
        mc = r["budget"].get("model_check", {})
        a, m = mc.get("air", {}), mc.get("metal", {})
        w(f"| {c(r['setpoint'], 0)} | {'так' if r['applicable'] else 'ні (' + '; '.join(r['budget']['scope_notes']) + ')'} | "
          f"{c(a.get('dT'), 1)} | {c(a.get('model'), 3)} | {c(a.get('limit'), 2)} | {c(m.get('dT'), 1)} | {c(m.get('model'), 3)} | "
          f"{c(m.get('limit'), 2)} |")
    w("")
    chk = b["calibration_check"]
    w("За результатами калібрування припущення бюджету (повторюваність, залишок поправки, контрольна точка, еталон) "
      + ("виконано." if chk["ok"] else "виконано не всі: " + "; ".join(i[0] for i in chk["items"] if not i[3]) + "."))
    w("")
    w("### 5.2 Чутливість β до способу кріплення контактної ТП")
    w("")
    dT_main = (b.get("regime") or {}).get("dT_air_metal") or 0.0
    w(f"| Кріплення | β | a при ΔT = {c(dT_main, 1)} К, °C |")
    w("|---|---|---|")
    for name, bb in contact_table():
        w(f"| {name} | {c(bb, 3)} | {c(bb * dT_main, 2)} |")
    w("")

    # 6 results
    from doslidzhennia import windows, status
    note = lambda r: "" if r["applicable"] else " (орієнтовно)"
    w("## 6. Результати за режимами (розрахункові)")
    w("")
    w("Для 210 і 220 °C бюджет невизначеності не поширюється: оцінки витримки наведено орієнтовно, класифікація — "
      "«Підтвердження неможливе».")
    w("")
    w("### 6.1 Поле температур і енергія")
    w("")
    w("| Уставка, °C | Δt порожня, °C | σ_t порожня, °C | Прогрів, хв | Сталий режим | Δt з виробами, °C | σ_t з виробами, °C | "
      "Відновлення після завантаження, хв | P сталий, кВт | E до кінця D_ст, кВт·год |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    for r in R:
        e = r["empty"]
        recs = [x['recover_min'] for x in r['reps'] if x['recover_min'] is not None]
        w(f"| {c(r['setpoint'], 0)} | {c(e['dT'], 2)} ({e['hottest']} − {e['coldest']}) | "
          f"{c(e['sigma_t'], 3)} | {c(e['heat_min'])} | {'так' if e['steady']['ok'] else 'ні'} | "
          f"{c(mean([x['dT'] for x in r['reps']]), 2)} | {c(mean([x['sigma_t'] for x in r['reps']]), 3)} | "
          f"{c(mean(recs)) if recs else '—'} | {c(r['P_steady_kW'], 1)} | {c(r['E_std_kWh'], 1)} |")
    w("")
    w("### 6.2 Вироби: досягнення нижнього порогу, нижня й верхня оцінки витримки")
    w("")
    w(f"Значення — за 3 повторними циклами (різні T цеху, тривалість відкриття дверей, маса партії, шум); "
      f"D_ст = {base['after_load_min']} хв.")
    w("")
    w("| Уставка | Виріб (точка) | Досягнення порогу, хв | Нижня оцінка при D_ст, хв | Верхня оцінка при D_ст, хв | "
      "Класифікація при D_ст | Tmax при D_ст, °C | Вікно D для виробу, хв |")
    w("|---|---|---|---|---|---|---|---|")
    for r in R:
        for p in PART_NAMES:
            reach = [rep["parts"][p]["reach_min"] for rep in r["reps"]]
            ok = [x for x in reach if x is not None]
            rs = "не досягає" if not ok else f"{c(mean(ok))} ± {c(std(ok) if len(ok) > 1 else 0)}"
            lows = [rep["hold_D"][r["D_std"]][p] for rep in r["reps"]]
            ups = [rep["upper_D"][r["D_std"]][p] for rep in r["reps"]]
            wd = windows(r["holds_by_D"], [p], r["uppers_by_D"])
            w(f"| {c(r['setpoint'], 0)} | {p} (П{r['placement'][p]}) | {rs} | {' / '.join(c(h) for h in lows)} | "
              f"{' / '.join(c(h) for h in ups)} | {' / '.join(sorted(set(status(lo, up, r['applicable']) for lo, up in zip(lows, ups))))} | "
              f"{c(max(rep['Tmax_D'][r['D_std']][p] for rep in r['reps']))} | {rng(wd)}{note(r)} |")
    w("")
    w("«Вікно D для виробу» — тривалості перебування після завантаження, за яких виконання режиму для виробу "
      "підтверджується в усіх трьох повторах (нижня оцінка ≥ 12 хв, верхня ≤ 20 хв з урахуванням невизначеності часу).")
    w("")
    w("### 6.3 Спільне вікно для виробів одного завантаження")
    w("")
    w("| Уставка, °C | Підтверджено при D_ст | Найбільший набір зі спільним вікном | Спільне вікно D, хв | Вікно для всіх трьох |")
    w("|---|---|---|---|---|")
    from analiz import classify, ST_OK
    for r in R:
        std_ok = [p for p in PART_NAMES if all(classify(rep["hold_D"][r["D_std"]][p], rep["upper_D"][r["D_std"]][p]) == ST_OK
                                               for rep in r["reps"])]
        w(f"| {c(r['setpoint'], 0)} | {', '.join(std_ok) or 'жоден'}{note(r)} | {', '.join(r['best_parts']) or '—'} | "
          f"{rng(r['window'])} | {rng(r['window_all'])} |")
    alt = out["alt"]
    w("")
    w(f"Додатковий сценарій: {c(alt['setpoint'], 0)} °C, опора в П8. Досягнення нижнього порогу: "
      + ", ".join(f"{p} {c(mean([rep['parts'][p]['reach_min'] for rep in alt['reps'] if rep['parts'][p]['reach_min'] is not None]))} хв"
                  if any(rep['parts'][p]['reach_min'] is not None for rep in alt['reps']) else f"{p} — не досягає"
                  for p in PART_NAMES)
      + f"; спільне вікно для всіх трьох: {rng(alt['window_all'])}.")
    w("")

    # 7 comparison
    w("## 7. Порівняння режимів")
    w("")
    w("Критерій зафіксовано до розрахунку (`doslidzhennia.py`): К1 — найбільша кількість виробів з підтвердженням в усіх "
      "повторах при одній тривалості D; К2 — ширина вікна D; К3 — нижча Tmax металу, менша енергія. Для 210 і 220 °C "
      "порівняння орієнтовне (бюджет не поширюється).")
    w("")
    for r in R:
        tm = (f", Tmax листа на початку вікна = {c(max(rep['Tmax_D'][r['window'][0]]['Лист'] for rep in r['reps']))} °C"
              if r["window"] else "")
        w(f"- {c(r['setpoint'], 0)} °C{note(r)}: К1 = {len(r['best_parts'])} ({', '.join(r['best_parts']) or '—'}), "
          f"К2 = {len(r['window'])} хв ({rng(r['window'])}){tm}, E = {c(r['E_std_kWh'], 1)} кВт·год")
    w("")
    w(f"Найкращий за формальним критерієм: {c(main['setpoint'], 0)} °C{note(main)}.")
    w("")

    # 8 coverage
    w("## 8. Перевірка покриття U (лише модель)")
    w("")
    w("Похибка = виправлений показ − дійсна температура моделі. Повітря — останні 15 хв, метал — від досягнення порогу до кінця циклу.")
    w("")
    w("| Уставка, °C | Група | Макс |похибка|, °C (за 4 циклами) | U, °C | Частка в межах U, % (мін.) |")
    w("|---|---|---|---|---|")
    for r in R:
        for g in ("air", "metal"):
            cv = [x["coverage"][g] for x in ([r["empty"]] + r["reps"]) if x.get("coverage") and g in x["coverage"]]
            if cv:
                w(f"| {c(r['setpoint'], 0)} | {'повітря' if g == 'air' else 'метал'} | {c(max(v['max_abs'] for v in cv), 2)} | "
                  f"{c(cv[0]['U'], 1)} | {c(min(100 * v['within_U'] for v in cv), 1)} |")
    w("")

    # 9 summary
    w("## 9. Підсумок (за розрахунковими даними)")
    w("")
    eb = max(abs(r["energy_check"]["rel"]) for r in R)
    w(f"1. Енергетичний баланс моделі: відносна нев'язка до {eb:.1e}; сталий режим — "
      f"{c(R[0]['P_steady_kW'], 1)}…{c(R[-1]['P_steady_kW'], 1)} кВт; прогрів порожньої камери "
      f"{c(R[0]['empty']['heat_min'])}…{c(R[-1]['empty']['heat_min'])} хв.")
    w(f"2. Просторова неоднорідність порожньої камери Δt = {c(R[0]['empty']['dT'], 2)}…{c(R[-1]['empty']['dT'], 2)} °C, "
      f"σ_t ≈ {c(R[0]['empty']['sigma_t'], 3)} °C.")
    w(f"3. Бюджет базових умов: U повітря {c(b['air']['U_calc'], 3)} → {c(b['air']['U'], 1)} °C, "
      f"U металу {c(b['metal']['U_calc'], 3)} → {c(b['metal']['U'], 1)} °C; пороги {c(th['air_limit'], 1)} / "
      f"{c(th['lower'], 1)} / {c(th['upper'], 1)} °C.")
    bas = next(r for r in R if r["applicable"])
    std_ok = [p for p in PART_NAMES if all(classify(rep["hold_D"][bas["D_std"]][p], rep["upper_D"][bas["D_std"]][p]) == ST_OK
                                           for rep in bas["reps"])]
    w(f"4. Базовий режим {c(bas['setpoint'], 0)} °C, D_ст = {bas['D_std']} хв: підтверджено — {', '.join(std_ok) or 'жоден виріб'}; "
      f"спільне вікно для всіх трьох виробів — {rng(bas['window_all'])}.")
    w("5. Усі числа — розрахункові (модель), не результати вимірювань на печі.")
    w("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
