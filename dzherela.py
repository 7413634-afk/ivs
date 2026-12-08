"""Джерела даних ІВС. Розрахункова частина отримує однакові рядки Row незалежно від джерела.

  SimSource   — фізична модель печі + модель 12 вимірювальних каналів (режим "sim");
  Esp32Source — реальна ESP32 + 12 × MAX31856 через USB (режим "real").
"""
import math
import time
from collections import namedtuple

from konfig import CHANNELS
from model_pechi import Oven, T_CEH
from vymiriuvannia import Hardware, MeasuringSystem

# t — с від початку; values — 12 показів, °C (None = обрив/помилка); ctrl — показ регулятора або None;
# true — дійсні температури (лише симуляція, для перевірки покриття U); cj — температури ХС;
# ms — вихідний лічильник мілісекунд ESP32 (лише real); fault — маска несправностей каналів (біт i — канал i)
Row = namedtuple("Row", "t values ctrl true cj ms fault", defaults=(None, 0))
MS_WRAP = 2 ** 32       # millis() ESP32 — 32-бітний лічильник, переповнення через ≈ 49,7 доби

HW_SEED = 2026          # «екземпляр» ІВС: ті самі датчики під час калібрування і вимірювань


class SimSource:
    mode = "sim"

    def __init__(self, params, seed=1, t_ceh=T_CEH, age_years=0.02, phys=None):
        self.oven = Oven(params, seed=seed, t_ceh=t_ceh, phys=phys)
        self.meas = MeasuringSystem(Hardware(HW_SEED), seed=seed + 1000, age_years=age_years)
        self.finished = False
        self.total_min = self.oven.total_seconds() / 60

    def read_batch(self, steps):
        rows = []
        for _ in range(steps):
            if self.oven.t >= self.oven.total_seconds():
                self.finished = True
                break
            self.oven.step()
            st = self.oven.true_state()
            vals, cjs = self.meas.read(st)
            true = list(st["air"]) + [st["parts"][p][0] if st["parts"][p] else None for p in st["parts"]]
            rows.append(Row(st["t"], vals, round(st["ctrl"], 2), true, cjs))
        return rows

    def close(self):
        pass


def parse_line(line):
    """Рядок прошивки: D;<мс>;T1..T12;CJ1..CJ12;<маска несправностей, hex>.
    Повертає (мс, 12 T, 12 CJ, маска) або None для коментаря / помилки формату.
    NaN, ±inf, нечислові значення і канали з бітом несправності -> None."""
    line = line.strip()
    if not line.startswith("D;"):
        return None
    f = line.split(";")
    if len(f) != 2 + 2 * len(CHANNELS) + 1:
        return None
    try:
        fault = int(f[-1], 16)
        ms = int(f[1])
    except ValueError:
        return None
    if not 0 <= ms < MS_WRAP or not 0 <= fault < 2 ** len(CHANNELS):
        return None

    def num(s):
        try:
            x = float(s.strip().replace(",", "."))
        except ValueError:
            return None
        return x if math.isfinite(x) else None

    T = [None if fault >> i & 1 else num(s) for i, s in enumerate(f[2:2 + len(CHANNELS)])]
    cj = [num(s) for s in f[2 + len(CHANNELS):-1]]
    return ms, T, cj, fault


class Esp32Source:
    """Читання ESP32 через віртуальний COM-порт USB (pyserial). Регулятор печі не опитується.
    Час t відлічується за лічильником мілісекунд ESP32 з урахуванням переповнення; після перезапуску
    мікроконтролера (рядок «#» або стрибок лічильника назад) час продовжується за годинником комп'ютера,
    подія фіксується в метаданих."""
    mode = "real"

    def __init__(self, params, port, baud=115200, total_min=None, serial_obj=None, clock=time.monotonic):
        if serial_obj is None:
            import serial                         # pip install pyserial
            serial_obj = serial.Serial(port, baud, timeout=0.05)
        self.ser = serial_obj
        self.clock = clock
        self.finished = False
        self.total_min = total_min or (params["load_min"] + params["after_load_min"])
        self.t0 = None              # мс першого відліку
        self.offset = 0.0           # с, додається після перезапуску
        self.prev_ms = None
        self.wraps = 0
        self.last_host = None
        self.t = 0
        self.info = {"port": port, "baud": baud, "restarts": [], "wraps": 0, "format_errors": 0,
                     "header": [], "lines": 0}
        self._restart_pending = False

    def _time(self, ms):
        now = self.clock()
        if self.t0 is None:
            self.t0, self.prev_ms, self.last_host = ms, ms, now
            return 1.0
        wrapped = self.prev_ms > MS_WRAP - 60000 and ms < 60000
        if self._restart_pending or (ms < self.prev_ms and not wrapped):
            # перезапуск ESP32: лічильник почався знову — продовжити за годинником комп'ютера
            elapsed = max(now - self.last_host, 0.0)
            self.offset = self.t + elapsed - 1.0
            self.t0, self.wraps = ms, 0
            self.info["restarts"].append({"t_s": round(self.t + elapsed, 3), "ms": ms})
            self._restart_pending = False
        elif ms < self.prev_ms:
            self.wraps += 1                      # переповнення 32-бітного лічильника
            self.info["wraps"] += 1
        self.prev_ms, self.last_host = ms, now
        return round(self.offset + (ms + self.wraps * MS_WRAP - self.t0) / 1000 + 1.0, 3)

    def read_batch(self, steps):
        rows = []
        deadline = time.monotonic() + 0.2
        while len(rows) < steps and time.monotonic() < deadline:
            raw = self.ser.readline()
            if not raw:
                break
            text = raw.decode("ascii", "replace").strip()
            if not text:
                continue
            self.info["lines"] += 1
            if text.startswith("#"):
                if self.t0 is not None:
                    self._restart_pending = True
                self.info["header"].append(text)
                continue
            p = parse_line(text)
            if p is None:
                self.info["format_errors"] += 1
                continue
            ms, T, cj, fault = p
            self.t = self._time(ms)
            rows.append(Row(self.t, T, None, None, cj, ms, fault))
            if self.t >= self.total_min * 60:
                self.finished = True
                break
        return rows

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


def make_source(mode, params, **kw):
    if mode == "sim":
        return SimSource(params, **{k: v for k, v in kw.items() if k in ("seed", "t_ceh", "age_years", "phys")})
    if mode == "real":
        return Esp32Source(params, kw["port"], kw.get("baud", 115200))
    raise ValueError(mode)
