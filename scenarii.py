"""Додаткові сценарії А–Е на тепловій моделі печі (рис. 4.4, 4.5; табл. 4.7, 4.8 пояснювальної записки).

А — три труби в П9, П6, П3; Б — уставка 196 °C, труби в П1, П9, П8; В — труби в П2, П5, П4;
Г — порожня камера з множником неоднорідності α = 1 і α = 2; Д — лист, труба, опора в П9 (цикл 70 хв);
Е — як А, але з повторним відкриттям дверей на 90 с через 27 хв після завантаження.
Межі приймання для всіх сценаріїв — з бюджету невизначеності базового режиму 200 °C.
Запуск: python scenarii.py
"""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

COMMA = FuncFormatter(lambda v, _: f"{v:g}".replace(".", ","))

from analiz import analyze, load_csv
from doslidzhennia import regime_budget
from dzherela import SimSource
from kalibrovka import calibrate, correct
from konfig import AIR, PART_NAMES, PAINT, BASE, write_json
from oven import DEFAULTS
from zapys import Recorder, run_cycle
from zvit import c

SEED = 101
OUT = Path(BASE) / "zvit" / "sim" / "scenarii"
DATA = Path(BASE) / "data" / "sim" / "scenarii"
ALL_TUBES = {n: "Труба" for n in PART_NAMES}
COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c"]
NAMES = {"A": "А", "B": "Б", "V": "В", "G1": "Г, α = 1", "G2": "Г, α = 2", "D": "Д", "E": "Е"}


def scenario_params():
    p = dict(DEFAULTS, after_load_min=36, sample_types=ALL_TUBES)
    a = dict(p, Лист=9, Труба=6, Опора=3)
    return {"A": a,
            "B": dict(p, setpoint=196, Лист=1, Труба=9, Опора=8),
            "V": dict(p, Лист=2, Труба=5, Опора=4),
            "G1": dict(DEFAULTS, empty=True, empty_min=90, field_factor=1),
            "G2": dict(DEFAULTS, empty=True, empty_min=90, field_factor=2),
            "D": dict(DEFAULTS, after_load_min=70, Лист=9, Труба=9, Опора=9),
            "E": dict(a, after_load_min=43, extra_doors=[(27 * 60, 90)])}


def sample_name(p, n):
    return p.get("sample_types", {}).get(n, n)


def run():
    DATA.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    cal = calibrate(mode="sim")
    b, _ = regime_budget(dict(DEFAULTS, after_load_min=70), cal)
    meta0 = {"threshold": b["threshold"], "U_air": b["air"]["U"], "U_metal": b["metal"]["U"], "seed": SEED}
    results, paths = {}, {}
    for key, p in scenario_params().items():
        path = run_cycle(SimSource(p, seed=SEED), Recorder("sim", key, str(DATA), dict(meta0, params=p)))
        results[key], paths[key] = analyze(path), path
    write_tables(results)
    figures(results, paths, cal)
    write_json(str(OUT / "results.json"), {"budget": {"U_air": b["air"]["U"], "U_metal": b["metal"]["U"],
                                                      "threshold": b["threshold"]},
                                           "scenarios": results, "params": scenario_params()})
    print("Сценарії:", OUT)
    return results


def write_tables(results):
    with (OUT / "pole.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Сценарій", "T̄, °C", "ΔT, °C", "σT, °C", "ΔTр, °C", "Усталений", "Холодні зони"])
        for key, r in results.items():
            steady = r["recover_min"] is not None if not r["empty"] else r["heat_min"] is not None
            w.writerow([NAMES[key], c(r["T_mean"], 2), c(r["dT"], 2), c(r["sigma_t"], 3), c(r["ctrl_dev"], 2),
                        "так" if steady else "ні", ", ".join(r["cold_points"]) or "–"])
    with (OUT / "metal.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Сценарій", "Виріб, точка", "tдос, хв", "Нижня оцінка, хв", "Верхня оцінка, хв", "Tmax, °C", "Стан"])
        for key, r in results.items():
            p = scenario_params()[key]
            for n, v in r["parts"].items():
                w.writerow([NAMES[key], f"{sample_name(p, n).lower()}, П{p[n]}",
                            c(v["reach_min"]) if v["reach_min"] is not None else "–",
                            c(v["hold_min"]), c(v["upper_min"]), c(v["Tmax"]), v["verdict"]])


def curves(ax, key, results, paths, cal, labels):
    p = scenario_params()[key]
    r = results[key]
    d = load_csv(paths[key])
    t0 = p["load_min"] * 60
    idx = [i for i, t in enumerate(d["t_s"]) if t >= t0]
    x = [(d["t_s"][i] - t0) / 60 for i in idx]
    for n, color, label in zip(PART_NAMES, COLORS, labels):
        ax.plot(x, [correct(n, d[n][i], cal) for i in idx], color=color, lw=1.6, label=label)
    ax.axhline(r["threshold"], color="black", ls="--", lw=1.0)
    ax.axhline(r["upper_limit"], color="grey", ls=":", lw=1.0)
    ax.set_xlim(0, p["after_load_min"])
    ax.grid(alpha=0.3)
    ax.yaxis.set_major_formatter(COMMA)
    ax.legend(loc="lower right", fontsize=10)


def figures(results, paths, cal):
    plt.rcParams.update({"font.family": "serif", "font.serif": ["Liberation Serif", "Times New Roman", "DejaVu Serif"],
                         "font.size": 12, "axes.titlesize": 13})
    fig, axs = plt.subplots(2, 2, figsize=(11, 7.7), constrained_layout=True)
    for ax, key in zip(axs.flat, ["A", "B", "V", "E"]):
        p = scenario_params()[key]
        curves(ax, key, results, paths, cal, [f"Труба, П{p[n]}" for n in PART_NAMES])
        ax.set_title("Сценарій " + NAMES[key])
        ax.set_ylabel("Температура, °C")
        ax.set_xlabel("Час після завантаження, хв")
    fig.savefig(OUT / "ris_4_4.png", dpi=200)
    plt.close(fig)

    fig, axs = plt.subplots(1, 2, figsize=(11, 4.9), constrained_layout=True)
    curves(axs[0], "D", results, paths, cal, ["Лист, П9", "Труба, П9", "Опора, П9"])
    axs[0].set_title("а) Вироби в П9")
    axs[0].set_ylabel("Температура, °C")
    axs[0].set_xlabel("Час після завантаження, хв")
    ax = axs[1]
    for key, col, lab in (("G1", COLORS[0], "α = 1"), ("G2", COLORS[1], "α = 2")):
        r = results[key]
        ax.plot(AIR, [r["points"][n]["mean"] for n in AIR], "o-", color=col, lw=1.6, label=lab)
    ax.axhline(results["G1"]["air_limit"], color="grey", ls="--", lw=1.0)
    ax.set_title("б) Неоднорідність поля")
    ax.set_xlabel("Точка контролю")
    ax.set_ylabel("Середня температура, °C")
    ax.grid(alpha=0.3)
    ax.yaxis.set_major_formatter(COMMA)
    ax.legend(loc="upper left", fontsize=10)
    fig.savefig(OUT / "ris_4_5.png", dpi=200)
    plt.close(fig)


if __name__ == "__main__":
    run()
