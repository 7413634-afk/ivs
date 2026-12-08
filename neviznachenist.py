"""Бюджет невизначеності вимірювання температури (GUM / ДСТУ-Н РМГ 43): окремо для повітря і металу.

Бюджет складено для базових умов (уставка 200 °C, стандартне поле печі, одне відкриття дверей під час
завантаження) з узгоджених складових розділу 3 диплома. u_c = √(Σ u_i²), c_i = 1, кореляції відсутні;
U = k·u_c, k = 2; ефективне число ступенів свободи — за Велчем–Саттертуейтом.
Розрахункові U округлюються в бік збільшення до прийнятих (консервативних) значень 1,5 і 2,1 °C.
Пороги: діагностичний поріг повітря T_фарби + U_пов; нижній поріг металу T_фарби + U_мет (гарантована
витримка); поріг оцінки можливого перевищення часу T_фарби − U_мет.
На інші умови бюджет автоматично не поширюється (див. scope()).
"""
import math
import os

from konfig import AIR, PART_NAMES, CHANNELS, PAINT, BASE, read_json, write_json
from kalibrovka import CAL, REF_POINTS, load_calibration

K = 2.0
SQ3 = math.sqrt(3)
N_CAL = CAL["n_samples"] * len(REF_POINTS)          # відліків типу A у калібруванні

# Узгоджені складові: (позначення, джерело, тип, розподіл, межа a або стандартне значення, дільник, ν)
COMMON = [
    ("u_A", "Повторюваність показів (тип A)", "A", "нормальний", 0.047, 1.0, N_CAL - len(REF_POINTS)),
    ("u_ет", "Еталонний термометр", "B", "нормальний", 0.050, 1.0, math.inf),
    ("u_неод", "Неоднорідність поля калібратора", "B", "рівномірний", 0.20, SQ3, math.inf),
    ("u_кал", "Залишок індивідуальної поправки", "B", "рівномірний", 0.30, SQ3, math.inf),
    ("u_ХС", "Компенсація холодного спаю MAX31856", "B", "рівномірний", 0.70, SQ3, math.inf),
    ("u_др", "Дрейф термопари за міжкалібрувальний інтервал", "B", "рівномірний", 0.50, SQ3, math.inf),
    ("u_q", "Роздільність перетворення", "B", "рівномірний", 0.00390625, SQ3, math.inf),
]
SPECIFIC = {
    "air": ("u_вип", "Теплове випромінювання (датчики повітря)", "B", "рівномірний", 0.80, SQ3, math.inf),
    "metal": ("u_конт", "Тепловий контакт термопари з металом", "B", "рівномірний", 1.50, SQ3, math.inf),
}
U_ACCEPTED = {"air": 1.5, "metal": 2.1}               # прийняті консервативні значення, °C
U_LIMIT = 2.5                                        # проєктна межа розширеної невизначеності, °C
BASE_CONDITIONS = {"setpoint": 200.0, "field_factor": 1.0, "extra_doors": []}


def thresholds(U_air=U_ACCEPTED["air"], U_metal=U_ACCEPTED["metal"]):
    T = PAINT["T_metal"]
    return {"air_limit": T + U_air, "lower": T + U_metal, "upper": T - U_metal}


THR = thresholds()                                   # 191,5 / 192,1 / 187,9 °C


def components(group):
    """Список складових для групи: (позначення, назва, тип, розподіл, межа/значення, u, ν)."""
    return [(s, n, t, d, a, a / div, nu) for s, n, t, d, a, div, nu in COMMON + [SPECIFIC[group]]]


def combine(rows, k=K):
    uc = math.sqrt(sum(r[5] ** 2 for r in rows))
    denom = sum(r[5] ** 4 / r[6] for r in rows if r[6] != math.inf and r[6] > 0)
    nu = uc ** 4 / denom if denom else math.inf
    return {"uc": uc, "U": k * uc, "k": k, "nu_eff": nu}


def scope(params):
    """Чи належать умови циклу до базових, для яких складено бюджет. Повертає (так/ні, причини)."""
    params = params or {}
    why = []
    if abs(float(params.get("setpoint", BASE_CONDITIONS["setpoint"])) - BASE_CONDITIONS["setpoint"]) > 1e-9:
        why.append(f"уставка {params['setpoint']:g} °C ≠ 200 °C")
    if float(params.get("field_factor", 1.0)) != 1.0:
        why.append(f"змінене поле печі (α = {params['field_factor']:g})")
    if params.get("extra_doors"):
        why.append("додаткові відкриття дверей")
    return not why, why


def _chi2_upper_factor(nu, p=0.95):
    """√(χ²_p(ν)/ν) — верхня межа відношення s/σ (апроксимація Вілсона–Гілферті)."""
    from statistics import NormalDist
    z = NormalDist().inv_cdf(p)
    a = 2.0 / (9.0 * nu)
    return math.sqrt((1 - a + z * math.sqrt(a)) ** 3)


P_FAMILY = 0.95                                      # довірча ймовірність для 12 каналів разом (Бонферроні)


def check_calibration(cal_full):
    """Перевірка, що фактичні результати калібрування не виходять за припущення бюджету."""
    if not cal_full:
        return {"ok": False, "items": [("калібрування", None, None, False, "немає файлу калібрування")]}
    ch = cal_full["channels"]
    items = []
    rep = COMMON[0][4]
    for n in CHANNELS:
        c = ch[n]
        nu = len(c["s"]) * (c["n"] - 1)
        p = 1 - (1 - P_FAMILY) / len(CHANNELS)
        lim = rep * _chi2_upper_factor(nu, p)
        items.append((f"{n}: повторюваність s", c["s_pooled"], lim, c["s_pooled"] <= lim,
                      f"≤ 0,047·{lim / rep:.3f} (95 % для 12 каналів, ν = {nu})"))
        items.append((f"{n}: залишок поправки", c["max_resid"], 0.30, c["max_resid"] <= 0.30, "|δ| ≤ 0,30 °C"))
        ctl = c.get("control")
        if ctl is not None:
            items.append((f"{n}: контрольна точка {ctl['T_ref']:g} °C", abs(ctl["error"]), 0.30,
                          abs(ctl["error"]) <= 0.30, "|δ| ≤ 0,30 °C після поправки"))
    ref_U = cal_full.get("conditions", {}).get("U_ref")
    if ref_U is not None:
        items.append(("еталон: U (k = 2)", ref_U, 0.10, ref_U <= 0.10 + 1e-12, "u_ет = U/2 ≤ 0,050 °C"))
    return {"ok": all(i[3] for i in items), "items": items}


def check_model(T_air=190.0, dT_env=None, dT_air_metal=None):
    """Лише симуляція: методичні похибки моделі вимірювального каналу проти меж u_вип і u_конт."""
    from vymiriuvannia import radiation_error, contact_beta
    out = {}
    if dT_env is not None:
        a = abs(radiation_error(T_air, T_air - dT_env))
        out["air"] = {"model": a, "limit": SPECIFIC["air"][4], "ok": a <= SPECIFIC["air"][4], "dT": dT_env}
    if dT_air_metal is not None:
        a = contact_beta(T_air) * dT_air_metal
        out["metal"] = {"model": a, "limit": SPECIFIC["metal"][4], "ok": a <= SPECIFIC["metal"][4],
                        "dT": dT_air_metal}
    return out


def budget(mode="sim", cal=None, save=True, regime=None, params=None):
    """Бюджет базових умов. cal — не використовується в розрахунку U (узгоджені складові), але
    перевіряється на відповідність припущенням. regime — розрахункові умови режиму для check_model (sim)."""
    cal_full = load_calibration(mode, full=True) if cal is None or "channels" not in cal else cal
    if cal is not None and "channels" not in cal:
        cal_full = dict(load_calibration(mode, full=True) or {}, channels=cal)
    out = {"mode": mode, "k": K, "channels": {},
           "inputs": {"COMMON": [list(r[:6]) for r in COMMON], "SPECIFIC": {g: list(r[:6]) for g, r in SPECIFIC.items()},
                      "U_ACCEPTED": U_ACCEPTED, "U_LIMIT": U_LIMIT, "BASE_CONDITIONS": BASE_CONDITIONS}}
    groups = {}
    for group in ("air", "metal"):
        rows = components(group)
        groups[group] = dict(combine(rows), rows=[dict(zip(("sym", "name", "type", "dist", "limit", "u", "nu"), r))
                                                  for r in rows])
    for name in CHANNELS:
        group = "metal" if name in PART_NAMES else "air"
        out["channels"][name] = dict(groups[group], group=group)
    for group, names in (("air", AIR), ("metal", PART_NAMES)):
        g = groups[group]
        out[group] = {"U": U_ACCEPTED[group], "U_calc": g["U"], "uc": g["uc"], "nu_eff": g["nu_eff"],
                      "worst": names[0], "within_limit": U_ACCEPTED[group] <= U_LIMIT}
    out["thresholds"] = thresholds(out["air"]["U"], out["metal"]["U"])
    out["threshold"] = out["thresholds"]["lower"]
    out["calibration_check"] = check_calibration(cal_full)
    out["cal_id"] = (cal_full or {}).get("id")
    ok, why = scope(params)
    out["applicable"], out["scope_notes"] = ok, why
    if regime:
        out["regime"] = dict(regime)
        out["model_check"] = check_model(regime.get("T_nom", 190.0), regime.get("dT_env"), regime.get("dT_air_metal"))
    if save:
        write_json(os.path.join(BASE, f"neviznachenist_{mode}.json"), _jsonable(out))
    return out


def threshold_from(b):
    """Нижній поріг металу: T_фарби + U_метал."""
    return PAINT["T_metal"] + b["metal"]["U"]


def _jsonable(o):
    if isinstance(o, float) and math.isinf(o):
        return "inf"
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    return o


def load_budget(mode="sim"):
    return budget(mode, save=False)


def current_threshold(mode="sim"):
    b = load_budget(mode)
    return b["threshold"], b


if __name__ == "__main__":
    b = budget(save=False)
    for g in ("air", "metal"):
        print(g, f"u_c = {b[g]['uc']:.4f}, U_розр = {b[g]['U_calc']:.3f}, U_прийн = {b[g]['U']:.1f} °C")
    print("Пороги:", {k: round(v, 2) for k, v in b["thresholds"].items()})
    print("Перевірка калібрування:", "так" if b["calibration_check"]["ok"] else "ні")
