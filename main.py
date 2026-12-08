import os
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import matplotlib
from matplotlib.figure import Figure

from oven import AIR, PART_NAMES, CHANNELS, LIMITS, load_params, save_params
from konfig import WHERE, PAINT
from dzherela import make_source
from zapys import Recorder
from kalibrovka import calibrate, load_calibration, correct, readings_from_csv, REF_POINTS
from neviznachenist import budget
from analiz import analyze, ST_OK, ST_NOT, ST_OVER
from zvit import make_report
from skhema import draw_plan, PART_COLORS

STEP = 20
SOURCES = {"Симуляція": "sim", "ESP32 (USB)": "real"}
HOLD_LO, HOLD_HI = PAINT["hold_min"], PAINT["hold_max"]

COL = {"bg": "#eef1f3", "panel": "#ffffff", "ink": "#15202b", "muted": "#5b6b78", "line": "#d3dae0",
       "hot": "#d9480f", "cold": "#1c6fb8", "ok": "#2b8a3e", "warn": "#c92a2a", "soft": "#f5f7f9",
       "door": "#8fb8dc", "center": "#2b8a3e", "other": "#c9d1d8"}
FONT = "Times New Roman"
# Масштаб шрифтів інтерфейсу (наприклад, IVS_FONT_SCALE=1.4 для знімків екрана в пояснювальну записку)
SCALE = float(os.environ.get("IVS_FONT_SCALE", "1"))


def fs(size):
    return round(size * SCALE)


F_BODY = (FONT, fs(12))
F_SMALL = (FONT, fs(11))
F_H1 = (FONT, fs(15), "bold")
F_H2 = (FONT, fs(13), "bold")
F_MONO = (FONT, fs(12))
F_EYEBROW = (FONT, fs(10), "bold")
matplotlib.rcParams["font.family"] = "serif"
matplotlib.rcParams["font.serif"] = [FONT, "DejaVu Serif"]
KEY_AIR = {0: COL["cold"], 8: COL["center"], 7: COL["hot"]}


def fmt(x):
    return f"{x:.2f}".replace(".", ",")


def c1(x):
    return f"{x:.1f}".replace(".", ",")


def card(parent, **kw):
    return tk.Frame(parent, bg=COL["panel"], highlightthickness=1, highlightbackground=COL["line"], **kw)


def label(parent, text, font=F_BODY, fg=None, bg=None, **kw):
    return tk.Label(parent, text=text, font=font, fg=fg or COL["ink"], bg=bg or COL["panel"], **kw)


class App:
    def __init__(self, root):
        self.root = root
        root.title("ІВС температурного поля печі полімеризації")
        root.configure(bg=COL["bg"])
        root.minsize(1180, 760)
        self.running = False
        self.rec = None
        self.source = None
        self.path = None
        self.bud = None
        self.threshold = PAINT["T_metal"]
        self.thr_upper = PAINT["T_metal"]
        self.done_path = None
        self.run_params = None
        self.cal = {}
        self.last_air = None
        self.setup_style()

        bar = tk.Frame(root, bg=COL["bg"])
        bar.pack(fill="x", padx=18, pady=(12, 8))
        self.btn_start = ttk.Button(bar, text="Старт", style="Accent.TButton", command=self.start)
        self.btn_stop = ttk.Button(bar, text="Стоп", command=self.stop, state="disabled")
        self.btn_cal = ttk.Button(bar, text="Калібрування", command=self.run_calibration)
        self.btn_rep = ttk.Button(bar, text="Звіт", command=self.run_report, state="disabled")
        self.btn_ser = ttk.Button(bar, text="Серія", command=self.run_series)
        for b in (self.btn_start, self.btn_stop, self.btn_cal, self.btn_rep, self.btn_ser):
            b.pack(side="left", padx=(0, 6))
        label(bar, "Джерело:", F_BODY, COL["muted"], COL["bg"]).pack(side="left", padx=(12, 4))
        self.src_var = tk.StringVar(value="Симуляція")
        self.src_cb = ttk.Combobox(bar, textvariable=self.src_var, values=list(SOURCES), width=12, state="readonly")
        self.src_cb.pack(side="left")
        self.src_cb.bind("<<ComboboxSelected>>", lambda e: self.mode_changed())
        self.port_var = tk.StringVar(value="COM3" if os.name == "nt" else "/dev/ttyUSB0")
        self.port_entry = ttk.Entry(bar, textvariable=self.port_var, width=12)
        self.port_entry.pack(side="left", padx=(6, 0))
        self.status = label(bar, "Готово", F_MONO, COL["muted"], COL["bg"])
        self.status.pack(side="left", padx=10)

        self.nb = ttk.Notebook(root)
        self.nb.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        self.tab_meas = tk.Frame(self.nb, bg=COL["bg"])
        self.tab_res = tk.Frame(self.nb, bg=COL["bg"])
        self.nb.add(self.tab_meas, text="Вимірювання")
        self.nb.add(self.tab_res, text="Результат аналізу")
        self.build_measure()
        self.build_results()

        self.mode_changed()
        self.redraw_plan()
        self.prepare_plot()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    def setup_style(self):
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", font=F_BODY, background=COL["panel"], foreground=COL["ink"])
        st.configure("TButton", padding=(12, 5), background=COL["soft"], bordercolor=COL["line"])
        st.map("TButton", background=[("active", COL["line"])])
        st.configure("Accent.TButton", background=COL["hot"], foreground="#ffffff", bordercolor=COL["hot"])
        st.map("Accent.TButton", background=[("disabled", COL["line"]), ("active", "#b93c0b")],
               foreground=[("disabled", COL["muted"])])
        st.configure("TCheckbutton", background=COL["bg"])
        st.configure("TNotebook", background=COL["bg"], borderwidth=0)
        st.configure("TNotebook.Tab", padding=(14, 6), background=COL["soft"])
        st.map("TNotebook.Tab", background=[("selected", COL["panel"])])
        st.configure("Treeview", rowheight=round(26 * SCALE), font=F_MONO, background=COL["panel"], fieldbackground=COL["panel"])
        st.configure("Treeview.Heading", font=(FONT, fs(11), "bold"), background=COL["panel"], foreground=COL["muted"],
                     relief="flat", borderwidth=0, padding=(4, 4))
        st.map("Treeview.Heading", background=[("active", COL["panel"]), ("pressed", COL["panel"])],
               relief=[("active", "flat"), ("pressed", "flat")])
        st.map("Treeview", background=[("selected", COL["panel"])], foreground=[("selected", COL["ink"])])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        st.configure("Horizontal.TScale", background=COL["panel"])

    def build_measure(self):
        t = self.tab_meas
        left = tk.Frame(t, bg=COL["bg"])
        left.pack(side="left", fill="y", padx=(0, 12), pady=10)

        ctl = card(left, padx=14, pady=12)
        ctl.pack(fill="x")
        p = load_params()
        self.sp_var = tk.IntVar(value=int(p["setpoint"]))
        self.load_var = tk.IntVar(value=int(p["load_min"]))
        self.dur_var = tk.IntVar(value=int(p["after_load_min"]))
        self.door_var = tk.IntVar(value=int(p["door_s"]))
        self.slider(ctl, "Уставка регулятора", self.sp_var, *LIMITS["setpoint"], "°C")
        self.slider(ctl, "Завантаження виробів", self.load_var, *LIMITS["load_min"], "хв")
        self.slider(ctl, "Відкриття дверей", self.door_var, *LIMITS["door_s"], "с")
        self.slider(ctl, "Тривалість після завантаження", self.dur_var, *LIMITS["after_load_min"], "хв")

        label(ctl, "РОЗМІЩЕННЯ ВИРОБІВ", F_EYEBROW, COL["muted"]).pack(anchor="w", pady=(10, 4))
        row = tk.Frame(ctl, bg=COL["panel"])
        row.pack(fill="x")
        self.place = {}
        for i, part in enumerate(PART_NAMES):
            f = tk.Frame(row, bg=COL["panel"])
            f.grid(row=0, column=i, sticky="w", padx=(0, 10))
            h = tk.Frame(f, bg=COL["panel"])
            h.pack(anchor="w")
            dot = tk.Canvas(h, width=10, height=10, bg=COL["panel"], highlightthickness=0)
            dot.pack(side="left")
            dot.create_oval(1, 1, 9, 9, fill=PART_COLORS[part], outline="")
            label(h, part).pack(side="left", padx=(4, 0))
            v = tk.StringVar(value=f"П{p[part]}")
            cb = ttk.Combobox(f, textvariable=v, values=AIR, width=6, state="readonly", font=F_BODY)
            cb.pack(anchor="w", pady=(2, 0))
            cb.bind("<<ComboboxSelected>>", lambda e: self.params_changed())
            self.place[part] = v

        plan = card(left, padx=10, pady=10)
        plan.pack(fill="x", pady=(10, 0))
        label(plan, "СХЕМА ПЕЧІ · ВИГЛЯД ЗВЕРХУ", F_EYEBROW, COL["muted"]).pack(anchor="w")
        self.plan = tk.Canvas(plan, width=round(380 * SCALE), height=round(270 * SCALE), bg=COL["panel"], highlightthickness=0)
        self.plan.pack()
        self.part_labels = {}
        pl = tk.Frame(plan, bg=COL["panel"])
        pl.pack(fill="x", pady=(4, 0))
        for i, part in enumerate(PART_NAMES):
            lab = label(pl, "", F_MONO, PART_COLORS[part])
            lab.grid(row=0, column=i, sticky="w", padx=(0, 14))
            self.part_labels[part] = lab
        self.ctrl_lab = label(plan, "Регулятор: —", F_MONO, COL["muted"])
        self.ctrl_lab.pack(anchor="w", pady=(2, 0))

        right = card(t, padx=8, pady=8)
        right.pack(side="left", fill="both", expand=True, pady=10)
        self.fig = Figure(figsize=(8, 6), dpi=90, facecolor=COL["panel"])
        self.ax1 = self.fig.add_subplot(211)
        self.ax2 = self.fig.add_subplot(212, sharex=self.ax1)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

    def slider(self, parent, text, var, lo, hi, unit):
        r = tk.Frame(parent, bg=COL["panel"])
        r.pack(fill="x", pady=(6, 0))
        label(r, text).pack(side="left")
        val = label(r, f"{var.get()} {unit}", F_MONO)
        val.pack(side="right")

        def moved(x):
            var.set(int(round(float(x))))
            val.config(text=f"{var.get()} {unit}")

        s = ttk.Scale(parent, from_=lo, to=hi, orient="horizontal", command=moved, length=330)
        s.set(var.get())
        s.pack(fill="x", pady=(2, 0))
        s.bind("<ButtonRelease-1>", lambda e: self.params_changed())
        return val

    def build_results(self):
        t = self.tab_res
        self.res_empty = label(t, "Результат з'явиться після завершення циклу вимірювання.", F_BODY,
                               COL["muted"], COL["bg"])
        self.res_empty.pack(anchor="w", pady=20)
        self.res_box = tk.Frame(t, bg=COL["bg"])

        self.tiles = tk.Frame(self.res_box, bg=COL["bg"])
        self.tiles.pack(fill="x", pady=(10, 10))
        self.tile_vals, self.tile_subs = {}, {}
        names = ["Регулятор", "Середня в печі", "Нерівномірність поля", "Найхолодніша точка", "Найгарячіша точка"]
        for i, name in enumerate(names):
            c = card(self.tiles, padx=14, pady=10)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            self.tiles.grid_columnconfigure(i, weight=1, uniform="tile")
            label(c, name, F_SMALL, COL["muted"]).pack(anchor="w")
            v = label(c, "—", (FONT, fs(20), "bold"))
            v.pack(anchor="w")
            sub = label(c, "", F_SMALL, COL["muted"])
            sub.pack(anchor="w")
            self.tile_vals[name], self.tile_subs[name] = v, sub

        row = tk.Frame(self.res_box, bg=COL["bg"])
        row.pack(fill="both", expand=True)
        lp = card(row, padx=14, pady=12)
        lp.pack(side="left", fill="both", expand=True, padx=(0, 10))
        label(lp, "Повітря в печі", F_H2).pack(anchor="w")
        self.chart = Figure(figsize=(6, 2.4), dpi=90, facecolor=COL["panel"])
        self.chart_ax = self.chart.add_subplot(111)
        self.chart_canvas = FigureCanvasTkAgg(self.chart, master=lp)
        self.chart_canvas.get_tk_widget().pack(fill="x", pady=(4, 10))
        cols = ("p", "w", "m", "mn", "mx", "s")
        self.t1 = ttk.Treeview(lp, columns=cols, show="headings", height=9, selectmode="none")
        for c, h, w in zip(cols, ("Точка", "Розташування", "Середня, °C", "Мін, °C", "Макс, °C", "Стан"),
                           (60, 180, 105, 85, 85, 120)):
            self.t1.heading(c, text=h)
            self.t1.column(c, width=round(w * SCALE), minwidth=round(w * SCALE), anchor="w" if c in ("p", "w") else "center")
        self.t1.pack(fill="x")

        rp = card(row, padx=14, pady=12)
        rp.pack(side="left", fill="both", expand=True)
        label(rp, "Вироби", F_H2).pack(anchor="w")
        self.norm_lab = label(rp, "", F_SMALL, COL["muted"])
        self.norm_lab.pack(anchor="w", pady=(0, 10))
        self.parts_box = tk.Frame(rp, bg=COL["panel"])
        self.parts_box.pack(fill="x", pady=(0, 14))
        cols = ("v", "pt", "r", "a", "mx", "s")
        self.t2 = ttk.Treeview(rp, columns=cols, show="headings", height=3, selectmode="none")
        for c, h, w in zip(cols, ("Виріб", "Точка", "Досяг порогу, хв", "Нижня / верхня, хв", "Макс, °C", "Класифікація"),
                           (70, 55, 125, 140, 75, 190)):
            self.t2.heading(c, text=h)
            self.t2.column(c, width=round(w * SCALE), minwidth=round(w * SCALE), anchor="w" if c == "v" else "center")
        self.t2.pack(fill="x")
        self.param_lab = label(rp, "", F_SMALL, COL["muted"], justify="left")
        self.param_lab.pack(anchor="w", side="bottom")

    def current_params(self):
        p = load_params()
        p["setpoint"] = float(self.sp_var.get())
        p["load_min"] = int(self.load_var.get())
        p["after_load_min"] = int(self.dur_var.get())
        p["door_s"] = int(self.door_var.get())
        for part in PART_NAMES:
            p[part] = int(self.place[part].get()[1:])
        return p

    def params_changed(self):
        if self.running:
            return
        save_params(self.current_params())
        self.mode_changed()
        self.last_air = None
        self.redraw_plan()
        self.prepare_plot()
        self.status.config(text="Параметри збережено")

    def mode(self):
        return SOURCES[self.src_var.get()]

    def mode_changed(self):
        """Поріг витримки — з бюджету невизначеності поточного режиму (sim / real)."""
        if self.running:
            return
        self.port_entry.config(state="normal" if self.mode() == "real" else "disabled")
        self.btn_ser.config(state="normal" if self.mode() == "sim" else "disabled")
        cal = load_calibration(self.mode())
        self.bud = self.regime_bud(cal)
        th = self.bud["thresholds"]
        self.threshold, self.thr_upper = th["lower"], th["upper"]
        note = f"пороги {fmt(th['lower'])} / {fmt(th['upper'])} °C"
        if not cal:
            note += "; немає калібрування — підтвердження неможливе"
        if not self.bud["applicable"]:
            note += "; бюджет не поширюється: " + "; ".join(self.bud["scope_notes"])
        self.norm_lab.config(text=f"Режим {HOLD_LO:g}–{HOLD_HI:g} хв: нижня оцінка — неперервно ≥ {fmt(th['lower'])} °C, "
                                  f"верхня — сумарно ≥ {fmt(th['upper'])} °C ({PAINT['T_metal']:g} °C ± U)")
        self.status.config(text=f"Режим: {self.src_var.get()}; {note}")
        self.prepare_plot()

    def regime_bud(self, cal):
        """Бюджет базових умов (узгоджені складові) і перевірка, чи поширюється він на поточні параметри."""
        return budget(self.mode(), cal or None, save=False, params=self.current_params())

    def redraw_plan(self, parts=None, ctrl=None):
        placement = {p: self.place[p].get()[1:] for p in PART_NAMES}
        draw_plan(self.plan, self.last_air, placement, COL)
        for part in PART_NAMES:
            v = "—" if parts is None else c1(parts[part]) + " °C"
            self.part_labels[part].config(text=f"■ {part} · {self.place[part].get()}  {v}")
        self.ctrl_lab.config(text="Регулятор: " + ("—" if ctrl is None else c1(ctrl) + " °C"))

    def prepare_plot(self):
        p = self.current_params()
        total = p["load_min"] + p["after_load_min"]
        ymax = (int(p["setpoint"] + 15) // 25 + 1) * 25
        self.t_min, self.ctrl = [], []
        self.data = [[] for _ in CHANNELS]
        for ax in (self.ax1, self.ax2):
            ax.clear()
            ax.set_facecolor(COL["panel"])
            ax.set_xlim(0, total)
            ax.set_ylim(0, ymax)
            ax.grid(color=COL["line"], lw=0.8)
            ax.tick_params(colors=COL["muted"], labelsize=8)
            for s in ax.spines.values():
                s.set_color(COL["line"])
        self.ax1.set_title("Повітря в печі, °C", loc="left", fontsize=9, color=COL["muted"])
        self.ax2.set_title("Температура металу виробів, °C", loc="left", fontsize=9, color=COL["muted"])
        self.ax2.set_xlabel("Час, хв", fontsize=8, color=COL["muted"])
        self.lines = []
        for i, n in enumerate(AIR):
            if i in KEY_AIR:
                self.lines.append(self.ax1.plot([], [], lw=1.8, color=KEY_AIR[i], zorder=3)[0])
            else:
                self.lines.append(self.ax1.plot([], [], lw=1, color=COL["other"], zorder=2)[0])
        for part in PART_NAMES:
            self.lines.append(self.ax2.plot([], [], lw=2.2, color=PART_COLORS[part])[0])
        self.ctrl_line, = self.ax1.plot([], [], ls="--", lw=1.3, color=COL["ink"], zorder=4)
        thr_line = self.ax2.axhline(self.threshold, color=COL["warn"], ls=":", lw=1.2)
        self.ax2.axhline(self.thr_upper, color=COL["warn"], ls="--", lw=0.8, alpha=0.6)
        self.ax2.axvline(p["load_min"], color=COL["muted"], lw=0.8)
        self.ax2.text(p["load_min"] + 0.6, ymax * 0.93, "завантаження", fontsize=8, color=COL["muted"])
        h = [self.lines[0], self.lines[8], self.lines[7], self.lines[1], self.ctrl_line]
        self.ax1.legend(h, ["П1", "П9", "П8", "П2–П7", "регулятор"],
                        fontsize=7, ncol=5, loc="lower right", frameon=False)
        self.ax2.legend(self.lines[9:] + [thr_line],
                        [f"{part} · {self.place[part].get()}" for part in PART_NAMES] + [fmt(self.threshold) + " °C"],
                        fontsize=7, ncol=4, loc="lower right", frameon=False)
        self.fig.tight_layout()
        self.canvas.draw()

    def begin(self):
        self.run_params = self.current_params()
        save_params(self.run_params)
        mode = self.mode()
        try:
            self.source = make_source(mode, self.run_params, seed=1, port=self.port_var.get())
        except Exception as e:
            messagebox.showerror("Джерело даних", f"Не вдалося відкрити джерело: {e}")
            return False
        self.mode_changed()
        b = self.bud
        meta = {"params": self.run_params, "thresholds": b["thresholds"], "threshold": b["threshold"], "seed": 1,
                "U_air": b["air"]["U"], "U_metal": b["metal"]["U"], "budget_applicable": b["applicable"],
                "scope_notes": b["scope_notes"], "cal_id": b["cal_id"]}
        self.rec = Recorder(mode, meta=meta)
        self.path = self.rec.path
        self.cal = load_calibration(mode)
        self.last_air = None
        self._last_bin = None
        self.prepare_plot()
        self.done_path = None
        self.running = True
        for b in (self.btn_start, self.btn_cal, self.btn_rep, self.btn_ser, self.src_cb):
            b.config(state="disabled")
        self.btn_stop.config(state="normal")
        return True

    def start(self):
        if self.begin():
            self.tick()

    def corrected(self, values):
        nan = float("nan")
        return [nan if v is None else correct(n, v, self.cal) for n, v in zip(CHANNELS, values)]

    def collect(self, row):
        values = self.corrected(row.values)
        self.t_min.append(row.t / 60)
        self.ctrl.append(float("nan") if row.ctrl is None else row.ctrl)
        loaded = row.t / 60 >= self.run_params["load_min"]
        for k, v in enumerate(values):
            self.data[k].append(v if k < 9 or loaded else float("nan"))

    def show(self, row):
        t, ctrl = row.t, row.ctrl
        values = self.corrected(row.values)
        for k, line in enumerate(self.lines):
            line.set_data(self.t_min, self.data[k])
        self.ctrl_line.set_data(self.t_min, self.ctrl)
        self.canvas.draw_idle()
        self.last_air = values[:9]
        loaded = t / 60 >= self.run_params["load_min"]
        parts = {p: values[9 + i] for i, p in enumerate(PART_NAMES)} if loaded else None
        self.redraw_plan(parts, ctrl)
        mode = "з поправками" if self.cal else "без поправок"
        self.status.config(text=f"Вимірювання ({self.src_var.get()}): {t / 60:.0f} / {self.source.total_min:.0f} хв, {mode}")

    def tick(self):
        if not self.running:
            return
        try:
            rows = self.source.read_batch(STEP)
        except Exception as e:
            self.stop(f"Помилка джерела: {e}")
            return
        for row in rows:
            self.rec.write(row)
            if int(row.t // 10) != self._last_bin:          # точка графіка раз на 10 с (за міткою часу)
                self._last_bin = int(row.t // 10)
                self.collect(row)
        if rows:
            self.show(rows[-1])
        if self.source.finished:
            self.finish()
            return
        self.root.after(100, self.tick)

    def finish(self):
        self.done_path = self.path
        self.stop("Цикл завершено")
        self.btn_rep.config(state="normal")
        self.show_results()
        self.nb.select(self.tab_res)

    def stop(self, text="Вимірювання зупинено"):
        self.running = False
        if self.source:
            self.source.close()
        if self.rec:
            info = getattr(self.source, "info", None)
            self.rec.close(**({"source_info": info} if info else {}))
            self.rec = None
        for b in (self.btn_start, self.btn_cal, self.src_cb):
            b.config(state="normal" if b is not self.src_cb else "readonly")
        if self.mode() == "sim":
            self.btn_ser.config(state="normal")
        self.btn_stop.config(state="disabled")
        if self.path:
            text += ". Дані: " + os.path.basename(self.path)
        self.status.config(text=text)

    def show_results(self):
        r = analyze(self.done_path, True, mode=self.mode())       # за збереженими параметрами циклу
        p = self.run_params
        self.res_empty.pack_forget()
        self.res_box.pack(fill="both", expand=True)
        pts = r["points"]
        if r["ctrl"] is None:
            self.tile_vals["Регулятор"].config(text="—")
            self.tile_subs["Регулятор"].config(text="немає показів регулятора")
        else:
            self.tile_vals["Регулятор"].config(text=c1(r["ctrl"]) + " °C")
            self.tile_subs["Регулятор"].config(text=f"{r['ctrl_dev']:+.1f} °C від середньої".replace(".", ","))
        self.tile_vals["Середня в печі"].config(text=c1(r["T_mean"]) + " °C")
        self.tile_subs["Середня в печі"].config(text="за 9 точками")
        self.tile_vals["Нерівномірність поля"].config(text=c1(r["dT"]) + " °C")
        self.tile_subs["Нерівномірність поля"].config(
            text=f"{r['hottest']} − {r['coldest']}, σ_t = {fmt(r['sigma_t'])} °C")
        cold, hot = r["coldest"], r["hottest"]
        self.tile_vals["Найхолодніша точка"].config(text=f"{cold} · {c1(pts[cold]['mean'])} °C", fg=COL["cold"])
        self.tile_subs["Найхолодніша точка"].config(text=WHERE[AIR.index(cold)])
        self.tile_vals["Найгарячіша точка"].config(text=f"{hot} · {c1(pts[hot]['mean'])} °C", fg=COL["hot"])
        self.tile_subs["Найгарячіша точка"].config(text=WHERE[AIR.index(hot)])

        self.t1.delete(*self.t1.get_children())
        for i, (n, pt) in enumerate(pts.items()):
            bad = n in r["cold_points"]
            self.t1.insert("", "end", values=(n, WHERE[i], c1(pt["mean"]), c1(pt["min"]), c1(pt["max"]),
                                              "мін < " + c1(r["air_limit"]) if bad else "мін ≥ " + c1(r["air_limit"])))
        self.t2.delete(*self.t2.get_children())
        for part, v in r["parts"].items():
            reach = c1(v["reach_min"]) if v["reach_min"] is not None else "не досяг"
            self.t2.insert("", "end", values=(part, f"П{p[part]}", reach, f"{c1(v['lower_min'])} / {c1(v['upper_min'])}",
                                              c1(v["Tmax"]), v["status"].lower()))

        for w in self.parts_box.winfo_children():
            w.destroy()
        for part, v in r["parts"].items():
            self.hold_bar(self.parts_box, part, v["lower_min"], v["upper_min"], v["status"])

        heat = "—" if r["heat_min"] is None else c1(r["heat_min"])
        rec = "—" if r["recover_min"] is None else c1(r["recover_min"])
        self.param_lab.config(
            text=f"Уставка {p['setpoint']:g} °C · завантаження на {p['load_min']} хв · цикл {p['after_load_min']} хв · "
                 + ("поправки застосовано" if r["calibrated"] else "без поправок")
                 + f"\nПрогрів {heat} хв · відновлення після завантаження {rec} хв · пороги {fmt(r['threshold'])} / "
                 f"{fmt(r['thresholds']['upper'])} °C · сталий режим: {'так' if r['steady']['ok'] else 'ні'}"
                 + ("\nПідтвердження неможливе: " + "; ".join(r["excluded"]) if r["excluded"] else ""))

        ax = self.chart_ax
        ax.clear()
        names = list(pts)
        means = [pts[n]["mean"] for n in names]
        colors = [COL["warn"] if n in r["cold_points"] else COL["cold"] for n in names]
        ax.bar(names, means, color=colors, width=0.62)
        lim = r["air_limit"]
        lo, hi = min(min(pt["min"] for pt in pts.values()), lim) - 3, max(pt["max"] for pt in pts.values()) + 2.5
        ax.set_ylim(lo, hi)
        ax.axhline(lim, color=COL["warn"], ls="--", lw=1)
        for i, m in enumerate(means):
            ax.text(i, m + 0.3, c1(m), ha="center", va="bottom", fontsize=8, color=COL["ink"])
        ax.set_facecolor(COL["panel"])
        ax.tick_params(colors=COL["muted"], labelsize=8, length=0)
        ax.grid(axis="y", color=COL["line"], lw=0.7)
        ax.set_axisbelow(True)
        for side, sp in ax.spines.items():
            sp.set_visible(side == "bottom")
            sp.set_color(COL["line"])
        self.chart.tight_layout()
        self.chart_canvas.draw()

    def hold_bar(self, parent, part, minutes, upper, verdict):
        color = {ST_OK: COL["ok"], ST_NOT: COL["warn"], ST_OVER: COL["hot"]}.get(verdict, COL["muted"])
        f = tk.Frame(parent, bg=COL["panel"])
        f.pack(fill="x", pady=3)
        label(f, part, F_BODY, width=6, anchor="w").pack(side="left")
        W, H, scale = round(340 * SCALE), round(30 * SCALE), 45.0
        cv = tk.Canvas(f, width=W, height=H, bg=COL["panel"], highlightthickness=0)
        cv.pack(side="left", padx=(4, 10))
        x = lambda m: 2 + min(m, scale) / scale * (W - 4)
        cv.create_rectangle(x(0), 2 * SCALE, x(scale), 18 * SCALE, fill=COL["soft"], outline="")
        cv.create_rectangle(x(HOLD_LO), 2 * SCALE, x(HOLD_HI), 18 * SCALE, fill="#dff0e3", outline="")
        cv.create_rectangle(x(0), 6 * SCALE, max(x(0) + 2, x(minutes)), 14 * SCALE, fill=color, outline="")
        cv.create_line(x(minutes), 10 * SCALE, x(upper), 10 * SCALE, fill=color, width=2)
        cv.create_line(x(upper), 5 * SCALE, x(upper), 15 * SCALE, fill=color, width=2)
        for m in (0, HOLD_LO, HOLD_HI, 45):
            cv.create_text(x(m), 25 * SCALE, text=f"{m:g}", fill=COL["muted"], font=(FONT, fs(8) if SCALE == 1 else fs(10)),
                           anchor="w" if m == 0 else "e" if m == 45 else "center")
        label(f, f"{c1(minutes)}…{c1(upper)} хв · {verdict.lower()}", (FONT, fs(12), "bold"), color).pack(side="left")

    def run_calibration(self):
        if self.running:
            return
        mode = self.mode()
        if mode == "sim":
            result = calibrate(mode="sim")
        else:
            path = filedialog.askopenfilename(title="CSV калібрування (T_еталон;П1;…;Опора)",
                                              filetypes=[("CSV", "*.csv")])
            if not path:
                return
            try:
                result = calibrate(readings_from_csv(path), mode="real")
            except Exception as e:
                messagebox.showerror("Калібрування", str(e))
                return
        bud = self.regime_bud(load_calibration(mode))
        win = tk.Toplevel(self.root)
        win.title("Калібрування каналів і невизначеність")
        win.configure(bg=COL["bg"])
        c = card(win, padx=10, pady=10)
        c.pack(padx=12, pady=12)
        cols = ["ch"] + [f"e{int(T)}" for T in REF_POINTS] + ["a", "b", "res", "ctl", "U"]
        heads = ["Канал"] + [f"Похибка {int(T)} °C" for T in REF_POINTS] + ["a, °C", "b", "s зал., °C", "Контроль 190 °C",
                                                                           "U, °C"]
        tree = ttk.Treeview(c, columns=cols, show="headings", height=len(result), selectmode="none")
        for col, h in zip(cols, heads):
            tree.heading(col, text=h)
            tree.column(col, width=70 if col == "ch" else 125, anchor="center")
        f = lambda x, s: format(x, s).replace(".", ",")
        for name, r in result.items():
            tree.insert("", "end", values=[name] + [f(e, "+.2f") for e in r["errors"]]
                        + [f(r["a"], "+.3f"), f(r["b"], ".5f"), f(r["s_res"], ".3f"),
                           f(r["control"]["error"], "+.3f") if r.get("control") else "—",
                           f(bud["air" if name in AIR else "metal"]["U"], ".1f")])
        tree.pack()
        chk = bud["calibration_check"]
        label(c, f"Еталон: Pt100, U = 0,1 °C (k = 2). Розширена невизначеність (k = 2, базові умови): повітря "
                 f"{fmt(bud['air']['U'])} °C, метал {fmt(bud['metal']['U'])} °C. Пороги: повітря "
                 f"{fmt(bud['thresholds']['air_limit'])} °C, метал {fmt(bud['thresholds']['lower'])} / "
                 f"{fmt(bud['thresholds']['upper'])} °C. Ідентифікатор: {bud['cal_id']}. Припущення бюджету: "
                 + ("виконано" if chk["ok"] else "не виконано — " + ", ".join(i[0] for i in chk["items"] if not i[3])),
              F_SMALL, COL["muted"], wraplength=round(1100 * SCALE), justify="left").pack(anchor="w", pady=(6, 0))
        self.mode_changed()
        self.status.config(text=f"Поправки збережено: kalibrovka_{mode}.json ({bud['cal_id']})")

    def run_series(self):
        if self.running or self.mode() != "sim":
            return
        from eksperyment import run_series

        def log(msg):
            self.status.config(text="Серія: " + msg)
            self.root.update()

        self.btn_ser.config(state="disabled")
        try:
            folder, _ = run_series(self.current_params(), log=log)
        finally:
            self.btn_ser.config(state="normal")
        self.mode_changed()
        self.status.config(text="Серію збережено: " + os.path.relpath(folder))
        if hasattr(os, "startfile"):
            os.startfile(folder)

    def run_report(self):
        if self.running or not self.done_path:
            return
        folder = make_report(self.done_path, True, self.run_params)
        self.status.config(text="Звіт збережено: " + os.path.relpath(folder))
        if hasattr(os, "startfile"):
            os.startfile(folder)

    def on_close(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
