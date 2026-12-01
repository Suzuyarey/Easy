# -*- coding: utf-8 -*-
"""
EasyShot — автоматические снимки 3D-реконструкции КПКТ в Ez3D-i (EasyDent 4.3.2.0).

Повторяет шаги из видео: пресеты VR, кривая Bone, виды спереди/сбоку/3-4/снизу,
делает снимок 3D-окна, обрезает по черепу и сохраняет в папку пациента
с нумерацией 1, 2, 3 ...

Горячие клавиши (работают, даже когда окно программы свёрнуто):
    F9   — запустить весь сценарий
    F10  — один снимок текущего вида в папку пациента
    Esc  — аварийная остановка (также: увести мышь в левый верхний угол экрана)
"""
import ctypes
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from ctypes import wintypes
from datetime import datetime

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import mss
if sys.platform == "win32":
    pyautogui = None  # заменяется встроенным модулем WinInput ниже (меньше зависимостей для .exe)
else:  # для отладки не под Windows
    import pyautogui
from PIL import Image, ImageDraw
import numpy as np

try:
    import keyboard  # глобальные горячие клавиши
except Exception:  # pragma: no cover
    keyboard = None

APP_NAME = "EasyShot"
APP_VERSION = "0.11"

# ---------------------------------------------------------------- DPI
# Координаты должны быть физическими пикселями экрана.
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass



class WinInput:
    """Мышь и клавиатура через WinAPI (замена pyautogui)."""

    class FailSafeException(Exception):
        pass

    FAILSAFE = True
    VK = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "enter": 0x0D, "return": 0x0D,
          "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
          "del": 0x2E, "home": 0x24, "end": 0x23, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
          "pageup": 0x21, "pagedown": 0x22, "win": 0x5B}

    def __init__(self):
        self.u = ctypes.windll.user32

    def size(self):
        return self.u.GetSystemMetrics(0), self.u.GetSystemMetrics(1)

    def position(self):
        pt = wintypes.POINT()
        self.u.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def _failsafe(self):
        if self.FAILSAFE and self.position() == (0, 0):
            raise self.FailSafeException()

    def moveTo(self, x, y, duration=0.25):
        self._failsafe()
        x0, y0 = self.position()
        n = max(1, int(duration * 60))
        for i in range(1, n + 1):
            t = i / n
            self.u.SetCursorPos(int(x0 + (x - x0) * t), int(y0 + (y - y0) * t))
            time.sleep(duration / n)
        self.u.SetCursorPos(int(x), int(y))

    def moveReal(self, x, y, duration=0.5):
        x0, y0 = self.position()
        n = max(1, int(duration * 60))
        for i in range(1, n + 1):
            t = i / n
            self._abs(x0 + (x - x0) * t, y0 + (y - y0) * t)
            time.sleep(duration / n)
        self._abs(x, y)

    def _abs(self, x, y):
        """Настоящее движение мыши (как от руки), чтобы Ez3D-i видел наведение на линии и центр."""
        w, h = self.size()
        self.u.mouse_event(0x8001, int(round(x * 65535 / max(1, w - 1))),
                           int(round(y * 65535 / max(1, h - 1))), 0, 0)
        if self.position() != (int(x), int(y)):
            self.u.SetCursorPos(int(x), int(y))

    def _btn(self, down):
        self.u.mouse_event(0x0002 if down else 0x0004, 0, 0, 0, 0)

    def click(self, x, y):
        self.moveTo(x, y)
        time.sleep(0.05)
        self._btn(True)
        time.sleep(0.03)
        self._btn(False)

    def doubleClick(self, x, y):
        self.click(x, y)
        time.sleep(0.08)
        self._btn(True)
        time.sleep(0.03)
        self._btn(False)

    def mouseDown(self):
        self._btn(True)

    def mouseUp(self):
        self._btn(False)

    def dragTo(self, x, y, duration=0.6, button="left"):
        self._failsafe()
        self._btn(True)
        time.sleep(0.15)
        self.moveTo(x, y, duration)
        time.sleep(0.15)
        self._btn(False)

    def rightClick(self, x, y):
        self.moveTo(x, y)
        time.sleep(0.05)
        self.u.mouse_event(0x0008, 0, 0, 0, 0)
        time.sleep(0.03)
        self.u.mouse_event(0x0010, 0, 0, 0, 0)

    def _vk(self, k):
        k = k.strip().lower()
        if k in self.VK:
            return self.VK[k]
        if re.fullmatch(r"f\d{1,2}", k):
            return 0x6F + int(k[1:])
        if len(k) == 1:
            return ord(k.upper())
        raise ValueError(f"Неизвестная клавиша: {k}")

    def hotkey(self, *keys):
        self._failsafe()
        vks = [self._vk(k) for k in keys]
        for v in vks:
            self.u.keybd_event(v, 0, 0, 0)
            time.sleep(0.03)
        for v in reversed(vks):
            self.u.keybd_event(v, 0, 2, 0)
            time.sleep(0.03)


if pyautogui is None:
    pyautogui = WinInput()
pyautogui.FAILSAFE = True  # мышь в левый верхний угол = стоп

# ---------------------------------------------------------------- конфиг

def config_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d


CONFIG_PATH = os.path.join(config_dir(), "config.json")
LOG_PATH = os.path.join(config_dir(), "easyshot.log")

# Снимки 12 (позвонки, «бабочка») и 13 (дыхательные пути) — по записи экрана от 01.12.2026.
# Всё автоматически, без остановок: если программа что-то не нашла, она берёт лучший вариант.
STEPS_12_13 = [
    {"on": True, "type": "dblclick", "name": "12: вернуть 4 окна (двойной клик по заголовку «3D»)",
     "x": 230, "y": 112, "wait": 2.5},
    {"on": True, "type": "tools_off", "name": "12: снять инструмент «рука/лупа», если выбран", "wait": 0.3},
    {"on": True, "type": "mpr_spine", "name": "12: найти позвонки — центр перекрестия и наклон по шее", "wait": 1.0},
    {"on": True, "type": "checkbox", "name": "12: включить «Резкость»", "x": 104, "y": 685, "state": True,
     "wait": 1.0},
    {"on": True, "type": "rclick", "name": "12: правый клик в окне Coronal", "x": 704, "y": 446, "wait": 0.8},
    {"on": True, "type": "click", "name": "12: «Толщина»", "x": 740, "y": 482, "wait": 0.8},
    {"on": True, "type": "click", "name": "12: толщина 1 мм", "x": 928, "y": 558, "wait": 1.5},
    {"on": True, "type": "zoom40", "name": "12: лупой приблизить до «40 mm» (с проверкой надписи)",
     "x": 623, "y": 336, "wait": 0.6},
    {"on": True, "type": "click", "name": "12: инструмент «Рука»", "x": 229, "y": 75, "wait": 0.6},
    {"on": True, "type": "mpr_pan", "name": "12: сдвинуть срезы, чтобы позвонки были в кадре", "wait": 0.8},
    {"on": True, "type": "grid", "name": "12: выключить сетку", "state": False, "wait": 0.5},
    {"on": True, "type": "hide_cross_mpr", "name": "12: убрать перекрестие во всех трёх окнах (пробел)",
     "panes": ["cor", "sag", "ax"], "wait": 0.5},
    {"on": True, "type": "snap", "name": "СНИМОК: позвонки (бабочка)", "rect": [404, 100, 1520, 930],
     "check": False, "park": [100, 1045]},
    {"on": True, "type": "click", "name": "13: «Измерить дыхательный путь»", "x": 103, "y": 202, "wait": 3.0},
    {"on": True, "type": "airway", "name": "13: провести линию по дыхательному пути сверху вниз", "wait": 1.0},
    {"on": True, "type": "wait_busy", "name": "13: ждать расчёт дыхательного пути", "timeout": 120, "wait": 1.0},
    {"on": True, "type": "click", "name": "13: «Изменить макет»", "x": 103, "y": 966, "wait": 1.5},
    {"on": True, "type": "click", "name": "13: макет «3D + три окна»", "x": 644, "y": 304, "wait": 0.6},
    {"on": True, "type": "click", "name": "13: OK", "x": 1258, "y": 810, "wait": 3.0},
    {"on": True, "type": "hide_cross_3d", "name": "13: убрать крестик в 3D (пробел)", "wait": 0.5},
    {"on": True, "type": "drag_label", "name": "13: «Общий объём» к отметке 250", "label": "volume",
     "to": [291, 643], "wait": 0.5},
    {"on": True, "type": "drag_label", "name": "13: «Мин. область» к отметке 350", "label": "minarea",
     "to": [266, 975], "wait": 0.5},
    {"on": True, "type": "click", "name": "13: редактор кривой", "x": 158, "y": 357, "wait": 1.5},
    {"on": True, "type": "click", "name": "13: «SoftTissueBone» в списке", "x": 1632, "y": 956, "wait": 1.5},
    {"on": True, "type": "click", "name": "13: OK в редакторе кривой", "x": 1832, "y": 982, "wait": 2.5},
    {"on": True, "type": "grid", "name": "13: сетка выключена", "state": False, "wait": 0.3},
    {"on": True, "type": "snap", "name": "СНИМОК: дыхательные пути", "rect": [196, 104, 1918, 1036],
     "check": False, "park": [100, 1045]},
    {"on": True, "type": "click", "name": "Вернуть макет «4 окна»: «Изменить макет»", "x": 103, "y": 966,
     "wait": 1.5},
    {"on": True, "type": "click", "name": "Макет «4 окна»", "x": 852, "y": 436, "wait": 0.6},
    {"on": True, "type": "click", "name": "OK", "x": 1258, "y": 810, "wait": 2.0},
]

# Все координаты — экранные пиксели для Ez3D-i, развёрнутого на весь экран
# 1920x1080, масштаб 100% (сняты с видео). Если у вас иначе — «Записать координату».
DEFAULT_STEPS = [
    {"on": True, "type": "activate", "name": "Активировать и развернуть окно Ez3D-i"},
    {"on": True, "type": "dblclick", "name": "Развернуть окно 3D на весь экран (двойной клик по заголовку «3D»)",
     "x": 1115, "y": 582, "wait": 2.0},
    {"on": True, "type": "check_view", "name": "Проверить: сетка включена, крестик по центру убран"},
    {"on": True, "type": "click", "name": "Пресет цвета VR №1 (золотистый)", "x": 48, "y": 310, "wait": 2.0},
    {"on": True, "type": "click", "name": "Вид спереди", "x": 994, "y": 1018, "wait": 1.5},
    {"on": True, "type": "snap", "name": "СНИМОК: спереди, пресет 1"},
    {"on": True, "type": "click", "name": "Пресет цвета VR №2 (кость)", "x": 103, "y": 310, "wait": 2.0},
    {"on": True, "type": "click", "name": "Открыть редактор кривой (6-я иконка)", "x": 158, "y": 357, "wait": 1.5},
    {"on": True, "type": "click", "name": "Выбрать «Bone» в списке", "x": 1632, "y": 880, "wait": 1.5},
    {"on": True, "type": "curve", "name": "Сдвинуть нижнюю точку кривой 752 → 448",
     "hu_from": 752, "hu_to": 448, "y": 1006, "wait": 1.5},
    {"on": True, "type": "click", "name": "OK в редакторе кривой", "x": 1832, "y": 982, "wait": 2.0},
    {"on": True, "type": "click", "name": "Вид спереди", "x": 994, "y": 1018, "wait": 1.5},
    {"on": True, "type": "snap", "name": "СНИМОК: спереди, кость"},
    {"on": True, "type": "click", "name": "Профиль (кнопка 5)", "x": 1060, "y": 1018, "wait": 1.5},
    {"on": True, "type": "snap", "name": "СНИМОК: профиль 2"},
    {"on": True, "type": "click", "name": "Профиль (кнопка 1)", "x": 928, "y": 1018, "wait": 1.5},
    {"on": True, "type": "snap", "name": "СНИМОК: профиль 1"},
    {"on": True, "type": "click", "name": "3/4 (кнопка 4)", "x": 1027, "y": 1018, "wait": 1.5},
    {"on": True, "type": "snap", "name": "СНИМОК: 3/4 справа"},
    {"on": True, "type": "click", "name": "3/4 (кнопка 2)", "x": 962, "y": 1018, "wait": 1.5},
    {"on": True, "type": "snap", "name": "СНИМОК: 3/4 слева"},
    {"on": True, "type": "click", "name": "Вид снизу (кнопка 7)", "x": 1123, "y": 1018, "wait": 1.5},
    {"on": True, "type": "snap", "name": "СНИМОК: снизу"},
] + json.loads(json.dumps(STEPS_12_13))

# Открытие пациента прямо в Ez3D-i (по видео): ГЛАВНОЕ МЕНЮ → Открыть → файл .dcm из папки «д».
# В окне «Открыть» вставляется полный путь к первому .dcm-файлу пациента, затем Enter.
# {фамилия} {имя} {фио} {дата} {папка} {пациент} {dicom} {dicom_файл} подставляются автоматически.
DEFAULT_OPEN_STEPS = [
    {"on": True, "type": "activate", "name": "Активировать окно Ez3D-i"},
    {"on": True, "type": "click", "name": "ГЛАВНОЕ МЕНЮ", "x": 89, "y": 36, "wait": 1.0},
    {"on": True, "type": "click", "name": "Открыть", "x": 40, "y": 65, "wait": 2.5},
    {"on": True, "type": "type", "name": "Вставить путь к файлу DICOM пациента", "text": "{dicom_файл}", "wait": 0.7},
    {"on": True, "type": "key", "name": "Enter — открыть", "keys": "enter", "wait": 4.0},
    {"on": True, "type": "wait_loaded", "name": "Ждать, пока снимок загрузится", "timeout": 180, "wait": 2.0},
]

DEFAULT_CLOSE_STEPS = [
    {"on": False, "type": "close_window", "name": "Закрыть окно Ez3D-i (не нужно: следующий пациент "
                                                 "открывается в том же окне)", "title": "Ez3D-i", "wait": 3.0},
]

SCENARIOS = [("open_steps", "1. Открытие пациента"), ("steps", "2. Снимки (по видео)"),
             ("close_steps", "3. Закрытие пациента")]
SCENARIO_DEFAULTS = {"open_steps": DEFAULT_OPEN_STEPS, "steps": DEFAULT_STEPS, "close_steps": DEFAULT_CLOSE_STEPS}

DEFAULT_CONFIG = {
    "steps_rev": 5,
    "root_folder": r"D:\20",
    # Снимки кладутся в подпапку пациента: {фио} — имя папки без даты рождения, {папка} — имя папки целиком
    "save_into_subfolder": False,  # по умолчанию — прямо в папку пациента, рядом с папкой «д»
    "first_number": 5,             # снимки черепа нумеруются 5, 6, … 11 (как на видео)
    "dicom_subfolder": "д",        # подпапка пациента с файлами DICOM (.dcm)
    "subfolder_template": "Череп {фио}",
    "pause_before_patient": True,  # перед каждым пациентом ждать, пока его откроют в EasyDent
    "skip_done": True,             # пропускать пациентов, у которых уже есть файл с первым номером (5.jpg)
    "image_format": "jpg",
    "jpeg_quality": 95,
    "window_title": "Ez3D-i",
    # Область 3D-окна (развёрнутого) на экране: left, top, right, bottom
    "view_rect": [196, 104, 1918, 1036],
    # Зоны внутри 3D-окна, которые закрашиваются чёрным (кнопки ориентации, голова, надпись «3D»)
    "mask_rects": [[905, 1000, 1210, 1036], [1830, 920, 1910, 1010], [196, 104, 315, 124]],
    "autocrop": True,
    "hide_cross": True,            # перед снимком убирать крестик в центре 3D (клавиша «пробел»)
    "ensure_grid": True,           # перед снимком включать сетку, если её нет
    "grid_button": [670, 75],      # кнопка сетки на панели инструментов (лицо в сетке)
    "crop_padding": 30,
    "wait_stable": True,           # ждать, пока картинка перестанет меняться
    "speed": 1.0,                  # множитель всех пауз
    # Ось КТ в редакторе кривой: экранный X для двух значений HU
    "curve_axis": {"hu1": -1218, "x1": 301, "hu2": 3653, "x2": 1340},
    "open_folder_after": True,
    "minimize_during_run": True,
    "steps": DEFAULT_STEPS,
    "open_steps": DEFAULT_OPEN_STEPS,
    "close_steps": DEFAULT_CLOSE_STEPS,
}


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if "first_number" not in saved:  # настройки от версии 0.2–0.3: теперь снимки кладём рядом с «д»
                saved.pop("save_into_subfolder", None)
                saved.pop("open_steps", None)
                saved.pop("close_steps", None)
            cfg.update(saved)
            # 0.8: снимки 7 и 8 поменяны местами; добавлены снимки 12 и 13
            st = cfg.get("steps")
            if isinstance(st, list) and "steps" in saved and int(saved.get("steps_rev", 0)) < 3:
                i1 = next((i for i, x in enumerate(st) if x.get("type") == "click" and x.get("x") == 928
                           and x.get("y") == 1018), None)
                i5 = next((i for i, x in enumerate(st) if x.get("type") == "click" and x.get("x") == 1060
                           and x.get("y") == 1018), None)
                if i1 is not None and i5 is not None:
                    for k in ("x", "name"):
                        st[i1][k], st[i5][k] = st[i5][k], st[i1][k]
                    n1, n5 = i1 + 1, i5 + 1
                    if n1 < len(st) and n5 < len(st) and st[n1].get("type") == st[n5].get("type") == "snap":
                        st[n1]["name"], st[n5]["name"] = st[n5]["name"], st[n1]["name"]
                if not any(x.get("type") in ("mpr_spine", "airway") for x in st):
                    st.extend(json.loads(json.dumps(STEPS_12_13)))
            # 0.9: возврат к 4 окнам — двойной клик по заголовку «3D» (раньше кликали по пустому месту)
            if isinstance(st, list) and int(saved.get("steps_rev", 0)) < 4:
                for x in st:
                    if x.get("type") == "dblclick" and x.get("x") == 1765 and x.get("y") == 223:
                        x.update({"x": 230, "y": 112,
                                  "name": "12: вернуть 4 окна (двойной клик по заголовку «3D»)"})
            # 0.11: шаги 12–13 переписаны (лупа до 40 mm, крестик во всех окнах) — ставим их заново
            if isinstance(st, list) and int(saved.get("steps_rev", 0)) < 5:
                cut = next((i for i, x in enumerate(st) if str(x.get("name", "")).startswith("12:")), None)
                if cut is not None:
                    del st[cut:]
                    st.extend(json.loads(json.dumps(STEPS_12_13)))
            cfg["steps_rev"] = 5
            # 0.6: после открытия каждого снимка — проверка сетки и крестика
            st = cfg.get("steps")
            if isinstance(st, list) and not any(x.get("type") == "check_view" for x in st):
                pos = next((i + 1 for i, x in enumerate(st) if x.get("type") == "dblclick"),
                           next((i + 1 for i, x in enumerate(st) if x.get("type") == "activate"), 0))
                st.insert(pos, {"on": True, "type": "check_view",
                                "name": "Проверить: сетка включена, крестик по центру убран"})
        except Exception:
            pass
    return cfg


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- окна (WinAPI)

user32 = ctypes.windll.user32 if sys.platform == "win32" else None


def find_window(title_part):
    found = []
    if not user32:
        return None
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    my_pid = os.getpid()

    def cb(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == my_pid:  # не находить собственное окно EasyShot
            return True
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if title_part.lower() in buf.value.lower():
                found.append(hwnd)
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return found[0] if found else None


def activate_window(hwnd, maximize=True):
    SW_MAXIMIZE, SW_RESTORE = 3, 9
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    if maximize:
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
    # трюк с Alt, чтобы Windows разрешила SetForegroundWindow
    user32.keybd_event(0x12, 0, 0, 0)
    user32.SetForegroundWindow(hwnd)
    user32.keybd_event(0x12, 0, 2, 0)
    time.sleep(0.5)


def close_window(hwnd):
    WM_CLOSE = 0x0010
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def set_clipboard(text):
    """Кириллицу pyautogui напечатать не может — вставляем через буфер обмена."""
    k32 = ctypes.windll.kernel32
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    data = (text + "\0").encode("utf-16-le")
    for _ in range(10):
        if user32.OpenClipboard(0):
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("Не удалось открыть буфер обмена")
    try:
        user32.EmptyClipboard()
        h = k32.GlobalAlloc(0x0002, len(data))
        ptr = k32.GlobalLock(h)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(h)
        user32.SetClipboardData(13, h)  # CF_UNICODETEXT
    finally:
        user32.CloseClipboard()


def patient_vars(patient_dir, cfg=None):
    base = os.path.basename(os.path.normpath(patient_dir)) if patient_dir else ""
    dcm_dir = os.path.join(patient_dir, (cfg or {}).get("dicom_subfolder", "д")) if patient_dir else ""
    dcm_file = ""
    try:
        dcm_file = os.path.join(dcm_dir, sorted(f for f in os.listdir(dcm_dir) if f.lower().endswith(".dcm"))[0])
    except (OSError, IndexError):
        pass
    fio = fio_from_folder(base)
    parts = fio.split()
    m = DATE_RE.search(base)
    return {"{папка}": base, "{фио}": fio,
            "{фамилия}": parts[0] if parts else "",
            "{имя}": " ".join(parts[1:]),
            "{дата}": m.group(0).strip(" _") if m else "",
            "{пациент}": os.path.normpath(patient_dir) if patient_dir else "",
            "{dicom}": os.path.normpath(dcm_dir) if dcm_dir else "",
            "{dicom_файл}": os.path.normpath(dcm_file) if dcm_file else ""}


# ---------------------------------------------------------------- снимки

def grab(rect):
    l, t, r, b = rect
    with mss.mss() as sct:
        shot = sct.grab({"left": l, "top": t, "width": r - l, "height": b - t})
        return Image.frombytes("RGB", shot.size, shot.rgb)


def content_bbox(img, min_count=6):
    """Рамка вокруг черепа: яркие или цветные пиксели; серая сетка фона игнорируется."""
    small = img.copy()
    scale = 1
    if small.width > 1000:
        scale = small.width / 960.0
        small = small.resize((960, int(small.height / scale)))
    px = small.load()
    w, h = small.size
    cols = [0] * w
    rows = [0] * h
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            mx = max(r, g, b)
            mn = min(r, g, b)
            if mx > 150 or (mx - mn > 45 and mx > 60):
                cols[x] += 1
                rows[y] += 1
    xs = [i for i, c in enumerate(cols) if c >= min_count]
    ys = [i for i, c in enumerate(rows) if c >= min_count]
    if not xs or not ys:
        return None
    return (int(xs[0] * scale), int(ys[0] * scale),
            int((xs[-1] + 1) * scale), int((ys[-1] + 1) * scale))


def make_snapshot(cfg):
    rect = cfg["view_rect"]
    img = grab(rect)
    d = ImageDraw.Draw(img)
    for m in cfg.get("mask_rects", []):
        d.rectangle([m[0] - rect[0], m[1] - rect[1], m[2] - rect[0], m[3] - rect[1]], fill=(0, 0, 0))
    if cfg.get("autocrop", True):
        bb = content_bbox(img)
        if bb:
            p = int(cfg.get("crop_padding", 30))
            bb = (max(0, bb[0] - p), max(0, bb[1] - p), min(img.width, bb[2] + p), min(img.height, bb[3] + p))
            img = img.crop(bb)
    return img


def has_cross(img, run=18):
    """Крестик в центре 3D: голубая горизонтальная линия (~122,140,160)."""
    px = img.load()
    w, h = img.size
    for y in range(0, h, 2):
        c = 0
        for x in range(w):
            r, g, b = px[x, y]
            if b > 90 and b - r > 25 and b >= g + 8:
                c += 1
                if c >= run:
                    return True
            else:
                c = 0
    return False


def grid_score(img):
    """Доля серых точек сетки в полосе фона слева от черепа."""
    px = img.load()
    w, h = img.size
    n = t = 0
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            r, g, b = px[x, y]
            t += 1
            mx = max(r, g, b)
            if mx - min(r, g, b) < 14 and 35 < mx < 150:
                n += 1
    return n / max(t, 1)


def grid_strip(cfg):
    l, t, r, b = cfg["view_rect"]
    return [l + 4, t + 26, min(r, l + 364), b - 90]


def wait_stable(cfg, stop_event, timeout=8.0):
    """Ждём, пока 3D-рендер «успокоится» (две подряд одинаковые картинки)."""
    rect = cfg["view_rect"]
    prev = None
    t0 = time.time()
    while time.time() - t0 < timeout and not stop_event.is_set():
        cur = grab(rect).resize((240, 135))
        if prev is not None:
            diff = sum(abs(a - b) for a, b in zip(cur.tobytes(), prev.tobytes())) / len(cur.tobytes())
            if diff < 0.6:
                return
        prev = cur
        time.sleep(0.35)


# ---------------------------------------------------------------- папки и номера

ILLEGAL = r'<>:"/\|?*'


def clean_name(s):
    s = "".join("_" if ch in ILLEGAL else ch for ch in s)
    s = re.sub(r"\s+", " ", s).strip().rstrip(".")
    return s


DATE_RE = re.compile(r"[\s_]+\d{1,2}[.\-_]\d{1,2}[.\-_]\d{2,4}\s*$")


def fio_from_folder(name):
    """«Белікова Маргарита 28.06.1994» → «Белікова Маргарита»."""
    return DATE_RE.sub("", name).strip()


def target_folder(cfg, patient_dir):
    """Куда сохранять снимки пациента: в саму папку или в её подпапку (например «Череп Иванов Иван»)."""
    if not cfg.get("save_into_subfolder", True):
        return patient_dir
    base = os.path.basename(os.path.normpath(patient_dir))
    sub = cfg.get("subfolder_template", "Череп {фио}") \
        .replace("{папка}", base).replace("{фио}", fio_from_folder(base))
    sub = clean_name(sub)
    return os.path.join(patient_dir, sub) if sub else patient_dir


def list_patient_dirs(root):
    try:
        return sorted((os.path.join(root, n) for n in os.listdir(root)
                       if os.path.isdir(os.path.join(root, n)) and not n.startswith(".")),
                      key=lambda p: os.path.basename(p).lower())
    except OSError:
        return []


def count_images(folder):
    try:
        return sum(1 for f in os.listdir(folder) if re.fullmatch(r"\d+\.(jpg|jpeg|png|bmp)", f, re.I))
    except OSError:
        return 0


def first_file(cfg, folder):
    return os.path.join(folder, f"{int(cfg.get('first_number', 5))}.{cfg.get('image_format', 'jpg')}")


def is_done(cfg, folder):
    return os.path.exists(first_file(cfg, folder))


def dicom_info(cfg, patient_dir):
    d = os.path.join(patient_dir, cfg.get("dicom_subfolder", "д"))
    try:
        n = sum(1 for f in os.listdir(d) if f.lower().endswith(".dcm"))
    except OSError:
        return None, 0
    return d, n


def next_number(folder):
    mx = 0
    if os.path.isdir(folder):
        for f in os.listdir(folder):
            m = re.fullmatch(r"(\d+)\.(jpg|jpeg|png|bmp)", f, re.I)
            if m:
                mx = max(mx, int(m.group(1)))
    return mx + 1


# ---------------------------------------------------------------- снимки 12 и 13: «зрение»
# Окна MPR в раскладке «4 окна» (Ez3D-i на весь экран 1920×1080).
MPR_PANES = {"cor": [192, 104, 1054, 568], "sag": [1058, 104, 1918, 568], "ax": [192, 574, 1054, 1036]}
MPR_LINES = {"cor": ("red", "blue"), "sag": ("yellow", "blue"), "ax": ("red", "yellow")}

# Надписи «Общий объём …» и «Мин. область …» (белый текст), сняты с вашей записи экрана
LABEL_TPL = {
    "volume": [
        "................####..................#..#...............####.................",
        ".......####....#.......................##...............#.....................",
        "......#....#..#........................................#......................",
        ".....#......#.#####..#..#..#..#....#.#....#......####..#####..###.....####..##",
        ".....#......#.#....#.#..#..#..#...##.#...##.....#....#.#....#...#....#....#.##",
        ".....#......#.#....#.#..#..#..#..#.#.#..#.#.....#....#.#....#...#....#....#.#.",
        ".....#......#.#....#.#..#..#..#..#.#.#..#.#.....#....#.#....#...###..######.#.",
        ".....#......#.#....#.#..#..#..#.#..#.#.#..#.....#....#.#....#...#..#.#......#.",
        "......#....#..#....#.#..#..#..##...#.##...#.....#....#.#....#...#..#.#....#.#.",
        ".......####....####..########.#....#.#....#......####...####....###...####..#.",
        "............................#.................................................",
        "............................#.................................................",
    ],
    "minarea": [
        "........................................####...............................",
        "##....##...............................#...................................",
        "##....##..............................#....................................",
        "#.#..#.#.#....#.#....#..........####..#####...#####..###...####.#####.#....",
        "#.#..#.#.#...##.#....#.........#....#.#....#..#...#.....#.#.......#...#....",
        "#.#..#.#.#..#.#.#....#.........#....#.#....#..#...#.....#.#.......#...#....",
        "#..##..#.#..#.#.######.........#....#.#....#..#...#..####.#.......#...####.",
        "#..##..#.#.#..#.#....#.........#....#.#....#..#...#.#...#.#.......#...#...#",
        "#......#.##...#.#....#..#......#....#.#....#..#...#.#...#.#.......#...#...#",
        "#......#.#....#.#....#..#.......####...####..#....#..####..####...#...####.",
    ],
}


def grab_np(rect):
    return np.asarray(grab(rect).convert("RGB")).astype(np.int16)


def _chroma(a, c):
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    if c == "red":
        return r - (g + b) / 2
    if c == "yellow":
        return (r + g) / 2 - b
    return b - (r + g) / 2  # blue


def _line_points(a, color, vertical):
    """Тонкие (1–2 px) яркие цветные линии перекрестия MPR."""
    if not vertical:
        a = a.transpose(1, 0, 2)
    L = a.sum(2) / 3.0
    ch = _chroma(a, color)
    pk = ((L[:, 2:-2] > L[:, :-4] + 25) & (L[:, 2:-2] > L[:, 4:] + 25) & (ch[:, 2:-2] > 14)
          & (ch[:, 2:-2] > ch[:, :-4] + 8) & (ch[:, 2:-2] > ch[:, 4:] + 8))
    ys, xs = np.nonzero(pk)
    return ys, xs + 2


def _ransac(ys, xs, maxslope=0.7, it=300, tol=1.5):
    n = len(xs)
    if n < 15:
        return None
    rng = np.random.default_rng(7)
    best = None
    for _ in range(it):
        i, j = rng.integers(0, n, 2)
        if abs(int(ys[i]) - int(ys[j])) < 20:
            continue
        a = (xs[j] - xs[i]) / (ys[j] - ys[i])
        if abs(a) > maxslope:
            continue
        b = xs[i] - a * ys[i]
        k = np.abs(xs - (a * ys + b)) < tol
        if best is None or k.sum() > best[0]:
            best = (int(k.sum()), k)
    if best is None or best[0] < 15:
        return None
    k = best[1]
    A = np.polyfit(ys[k], xs[k], 1)
    span = int(ys[k].max() - ys[k].min())
    return float(A[0]), float(A[1]), best[0], span


def fit_mpr_line(a, color, vertical):
    ys, xs = _line_points(a, color, vertical)
    return _ransac(ys, xs)


def mpr_center(pane):
    """Центр перекрестия в окне MPR (экранные координаты) и наклоны линий."""
    rect = MPR_PANES[pane]
    a = grab_np(rect)
    vc, hc = MPR_LINES[pane]
    V = fit_mpr_line(a, vc, True)
    Hh = fit_mpr_line(a, hc, False)
    if not V or not Hh:
        return None
    av, bv = V[0], V[1]
    ah, bh = Hh[0], Hh[1]
    x = (av * bh + bv) / (1 - av * ah)
    y = ah * x + bh
    return x + rect[0], y + rect[1], av, ah


def mpr_lines_visible(pane="cor"):
    a = grab_np(MPR_PANES[pane])
    vc, hc = MPR_LINES[pane]
    for c, v in ((vc, True), (hc, False)):
        f = fit_mpr_line(a, c, v)
        if f and f[2] > 60:
            return True
    return False


def spine_axis(gray):
    """Шейный отдел в сагиттальном срезе (лицо слева): ищем дыхательный путь (тёмный канал)
    и сразу за ним тела позвонков. Возвращает (наклон a в x=a*y+b, b, верх столба y) в координатах окна."""
    H, W = gray.shape
    pts = []
    k5 = np.ones(5) / 5
    for y in range(int(H * 0.3), int(H * 0.95), 4):
        r = np.convolve(gray[max(0, y - 2):y + 3].mean(0), k5, "same")
        lo, hi = int(W * 0.3), int(W * 0.8)
        dark = r[lo:hi] < 30
        runs, s = [], None
        for i, v in enumerate(np.append(dark, False)):
            if v and s is None:
                s = i
            if not v and s is not None:
                if i - s >= 6:
                    runs.append((s + lo, i + lo))
                s = None
        for _a0, a1 in reversed(runs):  # самый задний тёмный участок, за которым есть ткань
            seg = r[a1:a1 + 80]
            if len(seg) < 60 or seg[5:60].mean() < 45:
                continue
            idx = np.nonzero(seg > 63)[0]
            if len(idx) >= 6:
                pts.append((y, a1 + idx.mean()))
            break
    if len(pts) < 8:
        return None
    P = np.array(pts, dtype=float)
    # самый длинный непрерывный участок (разрыв не больше 12 px)
    best, cur = [], [P[0]]
    for p in P[1:]:
        if p[0] - cur[-1][0] <= 12:
            cur.append(p)
        else:
            best = cur if len(cur) > len(best) else best
            cur = [p]
    best = np.array(cur if len(cur) > len(best) else best)
    if len(best) < 8:
        return None
    A = np.polyfit(best[:, 0], best[:, 1], 1)
    res = np.abs(best[:, 1] - np.polyval(A, best[:, 0]))
    keep = res < np.percentile(res, 75) + 3
    A = np.polyfit(best[keep, 0], best[keep, 1], 1)
    return float(A[0]), float(A[1]), float(best[keep, 0].min())


def incisor_level(gray):
    """Уровень режущего края резцов (самая яркая эмаль в передней части сагиттального среза)."""
    H, W = gray.shape
    m = gray[40:H - 40, :int(W * 0.55)] > 200
    ys = np.nonzero(m)[0]
    if len(ys) < 30:
        return None
    return float(np.median(ys)) + 40


def airway_path(gray, box):
    """Тёмный канал дыхательного пути в большом сагиттальном окне. Возвращает [(y, x, ширина)] сверху вниз."""
    x0, y0, x1, y1 = box
    W = x1 - x0
    k5 = np.ones(5) / 5
    rows = {}
    for y in range(y0 + 10, y1 - 10, 3):
        r = np.convolve(gray[y - 1:y + 2].mean(0), k5, "same")
        lo, hi = x0 + int(W * 0.25), x0 + int(W * 0.85)
        d = r[lo:hi] < 32
        cand, s = [], None
        for i, v in enumerate(np.append(d, False)):
            if v and s is None:
                s = i
            if not v and s is not None:
                a, b = s + lo, i + lo
                s = None
                if b - a < 4 or b - a > 160:
                    continue
                left, right = r[max(x0, a - 25):a - 3], r[b + 3:b + 25]
                if len(left) < 10 or len(right) < 10 or left.mean() < 40 or right.mean() < 40:
                    continue
                cand.append(((a + b) / 2, b - a))
        rows[y] = cand
    ys = sorted(rows)
    best = None
    for y_seed in ys[len(ys) // 3: 2 * len(ys) // 3]:
        for c in rows[y_seed]:
            path = [(y_seed,) + c]
            for step in (-1, 1):
                xc, i, miss = c[0], ys.index(y_seed) + step, 0
                while 0 <= i < len(ys):
                    cs = [k for k in rows[ys[i]] if abs(k[0] - xc) < 30]
                    if not cs:
                        miss += 1
                        if miss > 3:
                            break
                    else:
                        miss = 0
                        kk = min(cs, key=lambda k: abs(k[0] - xc))
                        xc = kk[0]
                        path.append((ys[i],) + kk)
                    i += step
            if best is None or len(path) > len(best):
                best = path
    if not best or len(best) < 20:
        return None
    return sorted(best)


def _dark(gray, x, y, r=5, thr=40):
    a = gray[y - r:y + r + 1, x - r:x + r + 1]
    return a.size > 0 and float(a.max()) < thr


def _run_center(gray, x, y, thr=40):
    """Середина тёмного отрезка строки y вокруг x (чтобы точка была посередине канала)."""
    row = gray[y]
    a = b = x
    while a > 0 and row[a - 1] < thr and x - a < 120:
        a -= 1
    while b < len(row) - 1 and row[b + 1] < thr and b - x < 120:
        b += 1
    return (a + b) // 2


def airway_points(gray, box, shrink=0):
    """Две точки строго внутри чёрного канала: верх носоглотки и низ дыхательного пути.
    shrink — на сколько шагов отступать внутрь канала при повторной попытке."""
    p = airway_path(gray, box)
    if not p:
        return None
    # верх: первая строка, где канал уже широкий (носоглотка), а не узкий носовой ход
    i0 = next((i for i, q in enumerate(p) if q[2] >= 25), 0)
    # …и где путь уже повернул вниз к глотке (x близко к оси глотки), а не у хоан
    x_ph = float(np.median([q[1] for q in p[len(p) // 2:]]))
    i0 = next((i for i in range(i0, len(p)) if p[i][1] >= x_ph - 60), i0)
    i1 = len(p) - 1
    m = 4 + 4 * shrink  # отступ внутрь, в шагах по 3 пикселя
    cand_top = list(range(min(i0 + m, i1), i1))
    cand_bot = list(range(max(i1 - m, 0), 0, -1))

    def pick(order, r):
        for i in order:
            y, x, _ = p[i]
            y = int(y)
            x = _run_center(gray, int(x), y)
            if _dark(gray, x, y, r) and _dark(gray, x, y - r - 4, 3) and _dark(gray, x, y + r + 4, 3):
                return i, (x, y)
        return None, None

    # верхняя точка — там, где чёрная область просторная (носоглотка), а не узкий проход
    it, top = pick(cand_top, 10)
    if top is None:
        it, top = pick(cand_top, 5)
    ib, bot = pick(cand_bot, 5)
    if top is None or bot is None or ib - it < 15:
        return None
    return top, bot


def warning_dialog():
    """Окно Ez3D-i «Внимание!» посреди экрана: белая полоса заголовка, под ней ровное тёмно-серое тело."""
    a = np.asarray(grab([700, 400, 1220, 620]).convert("L")).astype(int)
    rows = (a[:, 30:-30] > 240).mean(1)
    tops = np.nonzero(rows > 0.95)[0]
    if len(tops) < 20:
        return False
    body = a[tops.max() + 15:tops.max() + 90, 60:-60]
    return body.size > 0 and 55 < float(np.median(body)) < 115 and float((np.abs(body - np.median(body)) < 6).mean()) > 0.8


SCALE_DIGITS = {
    "4": ["....#.", "...##.", "..#.#.", ".#..#.", "#...#.", "######", "....#.", "....#.", "....#."],
    "8": [".####.", "#....#", "#....#", "#....#", ".####.", "#....#", "#....#", "#....#", ".####."],
    "0": [".####.", "#....#", "#....#", "#....#", "#....#", "#....#", "#....#", "#....#", ".####."],
}
SCALE_POS = {"cor": (1011, 438), "sag": (1875, 438), "ax": (1011, 908)}


def scale_label(pane="cor"):
    """Читает две цифры масштаба («80 mm», «40 mm») в правом нижнем углу окна. Неизвестные цифры — «?»."""
    x0, y0 = SCALE_POS[pane]
    a = np.asarray(grab([x0 - 3, y0 - 3, x0 + 20, y0 + 13]).convert("L")) > 150
    out = ""
    for dx in (0, 7):
        best, bs = "?", 0.0
        for d, rows in SCALE_DIGITS.items():
            t = np.array([[c == "#" for c in r] for r in rows])
            for oy in range(0, 6):
                for ox in range(0, 6):
                    w = a[oy:oy + 9, ox + dx:ox + dx + 6]
                    if w.shape != t.shape:
                        continue
                    sc = float((w == t).mean())
                    if sc > bs:
                        best, bs = d, sc
        out += best if bs > 0.95 else "?"
    return out


def find_label(name, rect):
    """Ищет надпись (белый текст) в прямоугольнике экрана. Возвращает (x, y) левого верхнего угла и оценку."""
    tpl = np.array([[ch == "#" for ch in row] for row in LABEL_TPL[name]], dtype=float)
    a = grab_np(rect)
    mn, mx = a.min(2), a.max(2)
    m = ((mn > 150) & (mx - mn < 60)).astype(float)
    H, W = m.shape
    h, w = tpl.shape
    T = np.where(tpl > 0, 1.0, -0.6)
    S = (H + h, W + w)
    c = np.fft.irfft2(np.fft.rfft2(m, s=S) * np.fft.rfft2(T[::-1, ::-1], s=S), s=S)[h - 1:H, w - 1:W]
    y, x = np.unravel_index(int(np.argmax(c)), c.shape)
    return x + rect[0], y + rect[1], float(c.max() / tpl.sum())


def button_pressed(x, y):
    """Кнопка-переключатель панели инструментов нажата (тёмный фон ≈72, обычный ≈92)."""
    a = np.asarray(grab([x - 20, y - 17, x + 20, y + 18]).convert("L")).astype(int)
    border = np.concatenate([a[:3].ravel(), a[-3:].ravel(), a[:, :3].ravel(), a[:, -3:].ravel()])
    return float(np.median(border)) < 82


def checkbox_checked(x, y):
    a = grab_np([x - 6, y - 6, x + 7, y + 7])
    return int(((a[..., 1] > 140) & (a[..., 2] > 140) & (a[..., 0] < 120)).sum()) > 8


def long_hline(rect, color="blue", frac=0.5):
    """Длинная тонкая горизонтальная линия (крестик в 3D) — не путать с окраской дыхательного пути."""
    a = grab_np(rect)
    f = fit_mpr_line(a, color, False)
    return bool(f and f[3] > (rect[2] - rect[0]) * frac)



# ---------------------------------------------------------------- исполнитель

class Stopped(Exception):
    pass


class Runner:
    def __init__(self, cfg, folder, start_num, log, stop_event, patient_dir=None, overwrite=False, ui=None):
        self.cfg = cfg
        self.ui = ui  # окно программы: показывает ход работы (на саму съёмку не влияет)
        self.overwrite = overwrite
        self.vars = patient_vars(patient_dir, cfg)
        self.folder = folder
        self.num = start_num
        self.log = log
        self.stop = stop_event
        self.saved = []

    def sleep(self, sec):
        end = time.time() + sec * float(self.cfg.get("speed", 1.0))
        while time.time() < end:
            if self.stop.is_set():
                raise Stopped()
            time.sleep(0.05)

    def hu_to_x(self, hu):
        a = self.cfg["curve_axis"]
        return round(a["x1"] + (hu - a["hu1"]) * (a["x2"] - a["x1"]) / (a["hu2"] - a["hu1"]))

    def notify(self, name, *args):
        if self.ui is not None:
            try:
                getattr(self.ui, name)(*args)
            except Exception:
                pass

    def check_view(self):
        """Сетка включена, крестика нет."""
        self.log("  проверка: сетка и крестик")
        rect = self.cfg["view_rect"]
        grid_ok = cross_ok = None
        if self.cfg.get("ensure_grid", True):
            grid_ok = False
            for attempt in range(2):
                if grid_score(grab(grid_strip(self.cfg))) >= 0.004:
                    grid_ok = True
                    break
                self.log("  сетки нет — включаю")
                gx, gy = self.cfg.get("grid_button", [670, 75])
                pyautogui.click(gx, gy)
                self.sleep(1.2)
            else:
                self.log("  ВНИМАНИЕ: сетку включить не удалось — проверьте кнопку сетки в «Настройках»")
        if self.cfg.get("hide_cross", True):
            cross_ok = False
            for attempt in range(2):
                if not has_cross(grab([rect[0], rect[1] + 26, rect[2], rect[3] - 40])):
                    cross_ok = True
                    break
                self.log("  вижу крестик — нажимаю пробел")
                pyautogui.hotkey("space")
                self.sleep(1.0)
            else:
                self.log("  ВНИМАНИЕ: крестик не убрался")
        self.notify("on_check", grid_ok, cross_ok)

    def snap(self, st=None):
        st = st or {}
        if self.cfg.get("wait_stable", True):
            wait_stable(self.cfg, self.stop)
        park = st.get("park") or [self.cfg["view_rect"][0] + 5, self.cfg["view_rect"][3] - 5]
        pyautogui.moveTo(*park)
        if st.get("check", True):
            self.check_view()
        # убираем курсор из кадра
        pyautogui.moveTo(*park)
        time.sleep(0.3)
        img = grab(st["rect"]) if st.get("rect") else make_snapshot(self.cfg)
        os.makedirs(self.folder, exist_ok=True)
        ext = self.cfg.get("image_format", "jpg").lower()
        while True:
            path = os.path.join(self.folder, f"{self.num}.{ext}")
            if self.overwrite or not os.path.exists(path):
                break
            self.num += 1
        if ext in ("jpg", "jpeg"):
            img.save(path, "JPEG", quality=int(self.cfg.get("jpeg_quality", 95)))
        else:
            img.save(path)
        self.log(f"  сохранено: {path}  ({img.width}×{img.height})")
        self.saved.append(path)
        self.num += 1
        self.notify("on_saved", path)

    def run_step(self, st):
        t = st["type"]
        if t == "activate":
            title = st.get("title") or self.cfg.get("window_title", "Ez3D-i")
            hwnd = find_window(title)
            if not hwnd:
                raise RuntimeError(f"Окно «{title}» не найдено. Откройте его и повторите.")
            activate_window(hwnd)
            self.sleep(1.0)
        elif t == "type":
            text = st.get("text", "")
            for k, v in self.vars.items():
                text = text.replace(k, v)
            text = re.sub(r"\s+", " ", text).strip()
            self.log(f"  ввод: {text}")
            set_clipboard(text)
            pyautogui.hotkey("ctrl", "v")
        elif t == "wait_loaded":
            # ждём, пока вместо серого экрана загрузки появится картинка и перестанет меняться
            t0 = time.time()
            while True:
                img = grab(self.cfg["view_rect"]).convert("L").resize((192, 108))
                px = list(img.tobytes())
                mean = sum(px) / len(px)
                std = (sum((v - mean) ** 2 for v in px) / len(px)) ** 0.5
                if std > 25:
                    wait_stable(self.cfg, self.stop)
                    self.notify("on_loaded")
                    break
                if time.time() - t0 > float(st.get("timeout", 180)):
                    raise RuntimeError("Снимок пациента так и не загрузился.")
                self.sleep(1.0)
        elif t == "run":
            cmd = st.get("text", "")
            for k, v in self.vars.items():
                cmd = cmd.replace(k, v)
            self.log(f"  запуск: {cmd}")
            subprocess.Popen(cmd, shell=True)
        elif t == "wait_window":
            title = st.get("title", "Ez3D-i")
            t0 = time.time()
            while not find_window(title):
                if time.time() - t0 > float(st.get("timeout", 120)):
                    raise RuntimeError(f"Окно «{title}» так и не появилось — пациент не открылся?")
                self.sleep(0.5)
        elif t == "close_window":
            title = st.get("title", "Ez3D-i")
            hwnd = find_window(title)
            if hwnd:
                close_window(hwnd)
                t0 = time.time()
                while find_window(title) and time.time() - t0 < 30:
                    self.sleep(0.5)
        elif t == "click":
            pyautogui.click(st["x"], st["y"])
        elif t == "dblclick":
            pyautogui.doubleClick(st["x"], st["y"])
        elif t == "drag":
            pyautogui.moveTo(st["x"], st["y"])
            pyautogui.dragTo(st["x2"], st["y2"], duration=0.6, button="left")
        elif t == "curve":
            x1, x2 = self.hu_to_x(st["hu_from"]), self.hu_to_x(st["hu_to"])
            pyautogui.moveTo(x1, st["y"])
            time.sleep(0.2)
            pyautogui.dragTo(x2, st["y"], duration=0.8, button="left")
        elif t == "key":
            pyautogui.hotkey(*st["keys"].split("+"))
        elif t == "wait":
            pass
        elif t == "check_view":
            pyautogui.moveTo(self.cfg["view_rect"][0] + 5, self.cfg["view_rect"][3] - 5)
            if self.cfg.get("wait_stable", True):
                wait_stable(self.cfg, self.stop)
            self.check_view()
        elif t == "snap":
            self.snap(st)
        elif t == "rclick":
            pyautogui.rightClick(st["x"], st["y"])
        elif hasattr(self, "step_" + t):
            getattr(self, "step_" + t)(st)
        else:
            raise RuntimeError(f"Неизвестный тип шага: {t}")
        self.sleep(float(st.get("wait", 0.3)))

    # ---------- снимки 12 и 13 (без остановок: если что-то не найдено — берём лучший вариант и идём дальше)
    def drag(self, x1, y1, x2, y2, duration=0.8):
        pyautogui.moveTo(int(x1), int(y1))
        time.sleep(0.25)
        pyautogui.dragTo(int(x2), int(y2), duration=duration, button="left")
        time.sleep(0.4)

    def step_tools_off(self, st):
        for x in st.get("buttons", [229, 278]):
            if button_pressed(x, 75):
                self.log(f"  инструмент ({x}, 75) включён — выключаю")
                pyautogui.click(x, 75)
                self.sleep(0.6)

    @staticmethod
    def move_real(x, y, duration=0.5):
        getattr(pyautogui, "moveReal", pyautogui.moveTo)(int(x), int(y), duration)

    def hover(self, x, y, wait=0.6):
        """Плавно навести мышь и подождать, чтобы Ez3D-i показал нужный курсор (перемещение/поворот)."""
        self.move_real(x, y, 0.5)
        self.sleep(wait)

    def slow_drag(self, x1, y1, x2, y2, duration=1.2):
        self.hover(x1, y1)
        pyautogui.mouseDown()
        self.sleep(0.3)
        self.move_real(x2, y2, duration)
        self.sleep(0.3)
        pyautogui.mouseUp()
        self.sleep(0.6)

    def step_mpr_spine(self, st):
        sx0, sy0, sx1, sy1 = MPR_PANES["sag"]
        c = mpr_center("sag")
        if not c:
            self.log("  ВНИМАНИЕ: не вижу перекрестие в Sagittal — пропускаю выравнивание")
            return
        cx, cy = c[0], c[1]
        gray = np.asarray(grab(MPR_PANES["sag"]).convert("L")).astype(float)
        ax = spine_axis(gray)
        lvl = incisor_level(gray)
        H = sy1 - sy0
        if ax is None:
            self.log("  ВНИМАНИЕ: позвонки не найдены — оставляю центр как есть")
            return
        a = max(-0.3, min(0.3, ax[0]))
        ty = lvl if lvl else max(ax[2] + 60, H * 0.5)
        ty = max(H * 0.35, min(H * 0.8, ty))
        tx = a * ty + ax[1] + float(st.get("anterior_offset", 8))
        tx, ty = tx + sx0, ty + sy0
        self.log(f"  позвонки: центр ({tx:.0f}, {ty:.0f}), наклон {math.degrees(math.atan(a)):.1f}°")
        # 1) сделать окно Sagittal активным: просто завести туда мышь
        self.hover(sx1 - 60, sy0 + 60, 0.5)
        # 2) перетащить центр перекрестия (курсор-крестик со стрелками)
        moved = False
        for _ in range(2):
            self.slow_drag(cx, cy, tx, ty)
            c = mpr_center("sag")
            if not c:
                break
            if abs(c[0] - tx) < 12 and abs(c[1] - ty) < 12:
                moved = True
                break
            if abs(c[2]) > 0.05 or abs(c[3]) > 0.05:
                self.log("  ВНИМАНИЕ: вместо сдвига линии повернулись — дальше не трогаю")
                return
            cx, cy = c[0], c[1]
        if not moved:
            self.log("  ВНИМАНИЕ: центр перекрестия не сдвинулся — поворот пропускаю")
            return
        cx, cy, cur_a = c[0], c[1], c[2]
        # 3) поворот: ручка на жёлтой линии выше центра
        R = min(float(st.get("handle", 160)), cy - sy0 - 40)
        hy = cy - R
        for _ in range(2):
            if abs(cur_a - a) < 0.03:
                break
            hx = cx - cur_a * R
            goal = cx - a * R
            self.slow_drag(hx, hy, goal, hy, duration=1.0)
            c2 = mpr_center("sag")
            if not c2:
                break
            if abs(c2[2] - a) > abs(cur_a - a) + 0.05 or abs(c2[0] - cx) > 15 or abs(c2[1] - cy) > 15:
                self.log("  ВНИМАНИЕ: поворот пошёл не так — возвращаю линию обратно")
                self.slow_drag(c2[0] - c2[2] * R, hy, cx - cur_a * R, hy, duration=1.0)
                break
            cur_a = c2[2]
        self.log(f"  наклон после поворота: {math.degrees(math.atan(cur_a)):.1f}°")

    def step_mpr_pan(self, st):
        targets = st.get("targets") or {"cor": [551, 278], "sag": [210, 221], "ax": [557, 145]}
        for pane, (px, py) in targets.items():
            c = mpr_center(pane)
            if not c:
                self.log(f"  ВНИМАНИЕ: перекрестие в окне {pane} не найдено — не двигаю")
                continue
            r = MPR_PANES[pane]
            self.drag(c[0], c[1], r[0] + px, r[1] + py, duration=0.7)

    def step_checkbox(self, st):
        want = bool(st.get("state", True))
        if checkbox_checked(st["x"], st["y"]) != want:
            pyautogui.click(st["x"], st["y"])
            self.sleep(0.8)
            if checkbox_checked(st["x"], st["y"]) != want:
                self.log("  ВНИМАНИЕ: галочка не переключилась")

    def step_grid(self, st):
        want = bool(st.get("state", False))
        gx, gy = self.cfg.get("grid_button", [670, 75])
        if button_pressed(gx, gy) == want:
            return
        self.log("  " + ("включаю" if want else "выключаю") + " сетку")
        pyautogui.click(gx, gy)
        self.sleep(1.5)
        if button_pressed(gx, gy) != want:
            self.log("  ВНИМАНИЕ: сетка не переключилась")

    def step_hide_cross_mpr(self, st):
        panes = st.get("panes") or [st.get("pane", "cor")]
        ok = True
        for pane in panes:
            r = MPR_PANES[pane]
            for _ in range(2):
                if not mpr_lines_visible(pane):
                    break
                # окно становится активным, когда над ним мышь — пробел действует на него
                self.hover(r[2] - 40, r[1] + 70, 0.5)
                self.log(f"  вижу перекрестие в окне {pane} — нажимаю пробел")
                pyautogui.hotkey("space")
                self.sleep(1.2)
            if mpr_lines_visible(pane):
                self.log(f"  ВНИМАНИЕ: перекрестие в окне {pane} не убралось")
                ok = False
        park = st.get("park", [100, 1045])
        pyautogui.moveTo(park[0], park[1])
        self.notify("on_check", None, ok)

    def step_zoom40(self, st):
        x, y = st.get("x", 623), st.get("y", 336)
        if scale_label("cor") == "40":
            return
        for attempt in range(2):
            if not button_pressed(278, 75):
                pyautogui.click(278, 75)
                self.sleep(0.8)
            before = scale_label("cor")
            for _ in range(st.get("max_clicks", 6)):
                self.hover(x, y, 0.3)
                pyautogui.click(int(x), int(y))
                self.sleep(1.2)
                lab = scale_label("cor")
                if lab == "40":
                    self.log("  масштаб 40 mm")
                    return
            if scale_label("cor") != before:
                break
            self.log("  масштаб не меняется — заново выбираю лупу")
        self.log(f"  ВНИМАНИЕ: не вижу «40 mm» (сейчас: {scale_label('cor') or '?'})")

    def step_hide_cross_3d(self, st):
        rect = st.get("rect", [196, 104, 1340, 1036])
        if long_hline(rect):
            self.log("  вижу крестик в 3D — нажимаю пробел")
            pyautogui.hotkey("space")
            self.sleep(1.5)
            if long_hline(rect):
                self.log("  ВНИМАНИЕ: крестик в 3D не убрался")
                return
        self.notify("on_check", None, True)

    def step_airway(self, st):
        box = st.get("box", [196, 104, 1630, 1036])
        for attempt in range(3):
            gray = np.asarray(grab([0, 0, 1920, 1080]).convert("L")).astype(float)
            pts = airway_points(gray, box, shrink=attempt)
            if pts:
                top, bot = pts
                self.log(f"  дыхательный путь: от ({top[0]}, {top[1]}) до ({bot[0]}, {bot[1]})")
            else:
                top, bot = tuple(st.get("default_top", [812, 560])), tuple(st.get("default_bottom", [830, 860]))
                self.log("  ВНИМАНИЕ: канал не найден — веду линию по стандартным точкам")
            # Ez3D-i: щелчок — верхняя точка, затем щелчок — нижняя (каждую точку надо закрепить щелчком)
            pyautogui.click(int(top[0]), int(top[1]))
            self.sleep(0.8)
            self.move_real(bot[0], bot[1], 0.8)
            self.sleep(0.4)
            pyautogui.click(int(bot[0]), int(bot[1]))
            self.sleep(1.5)
            if not warning_dialog():
                return
            self.log("  Ez3D-i: точка вне дыхательного пути — закрываю окно и пробую точки глубже в канале")
            pyautogui.press("enter")
            self.sleep(1.0)
        self.log("  ВНИМАНИЕ: дыхательный путь так и не принят программой Ez3D-i")

    def step_wait_busy(self, st):
        self.sleep(float(st.get("min", 4)))
        wait_stable(self.cfg, self.stop, timeout=float(st.get("timeout", 120)))

    def step_drag_label(self, st):
        rect = st.get("rect", [196, 104, 1340, 1036])
        x, y, score = find_label(st["label"], rect)
        if score < 0.45:
            self.log(f"  ВНИМАНИЕ: надпись не найдена (оценка {score:.2f}) — пропускаю")
            return
        tx, ty = st["to"]
        self.drag(x + 20, y + 7, tx + 20, ty + 7, duration=0.8)

    def run(self, steps):
        for i, st in enumerate(steps, 1):
            if not st.get("on", True):
                continue
            if self.stop.is_set():
                raise Stopped()
            self.log(f"[{i}] {st['name']}")
            self.notify("on_step", st)
            self.run_step(st)


# ---------------------------------------------------------------- GUI

STEP_TYPES = {
    "activate": "активировать окно",
    "click": "клик",
    "dblclick": "двойной клик",
    "drag": "перетаскивание",
    "curve": "кривая (HU)",
    "key": "клавиши",
    "wait": "пауза",
    "snap": "СНИМОК",
    "type": "ввод текста",
    "wait_window": "ждать окно",
    "close_window": "закрыть окно",
    "run": "запустить команду",
    "wait_loaded": "ждать загрузку",
    "check_view": "проверить сетку/крестик",
    "rclick": "правый клик",
    "tools_off": "снять инструмент",
    "mpr_spine": "найти позвонки (авто)",
    "mpr_pan": "сдвинуть срезы (авто)",
    "checkbox": "галочка вкл/выкл",
    "grid": "сетка вкл/выкл",
    "hide_cross_mpr": "убрать перекрестие MPR",
    "hide_cross_3d": "убрать крестик 3D",
    "airway": "дыхательный путь (авто)",
    "wait_busy": "ждать расчёт",
    "drag_label": "перетащить надпись",
}


# ---------------------------------------------------------------- тёмная тема главного окна

C = {
    "bg": "#141820", "side": "#10141b", "panel": "#1a202a", "line": "#2a3340", "card": "#0b0e13",
    "text": "#d7dce4", "dim": "#7d8794", "white": "#ffffff", "blue": "#2f7de1", "blue2": "#3b8cf0",
    "link": "#5fb0ff", "cur": "#1b2a3d", "curline": "#2c5a8c",
    "ok_bg": "#173b2a", "ok": "#5fd69a", "run_bg": "#16365a", "run": "#69b4ff",
    "wait_bg": "#232a34", "wait": "#8a95a3", "err_bg": "#40201f", "err": "#ff8c80",
    "chip_bg": "#152218", "chip_line": "#23402c", "chip": "#7fdca6",
    "red": "#b3261e",
}
FONT = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"
DATE_RE = re.compile(r"\s*(\d{1,2}[.\-]\d{1,2}[.\-]\d{2,4})\s*$")

try:
    from PIL import ImageTk
except Exception:  # pragma: no cover
    ImageTk = None


def split_name(folder_name):
    m = DATE_RE.search(folder_name)
    if m:
        return folder_name[:m.start()].strip(), m.group(1)
    return folder_name, ""


def snap_titles(cfg):
    """Подписи снимков из названий шагов «СНИМОК: …»."""
    out = []
    for st in cfg.get("steps", []):
        if st.get("on", True) and st.get("type") == "snap":
            n = st.get("name", "")
            n = n.split(":", 1)[1].strip() if ":" in n else n
            out.append(n[:1].upper() + n[1:])
    return out


class PatientList(tk.Frame):
    """Список пациентов с галочками (клик — выбрать/снять)."""

    def __init__(self, master, on_change, on_open, on_preview):
        super().__init__(master, bg=C["side"])
        self.on_change, self.on_open, self.on_preview = on_change, on_open, on_preview
        self.canvas = tk.Canvas(self, bg=C["side"], highlightthickness=0, bd=0)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=C["side"])
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.sb.pack(side="right", fill="y")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))
        self.order, self.rows, self.sel, self.current = [], {}, set(), None

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120), "units")

    # совместимость со старым списком
    def get_children(self):
        return list(self.order)

    def selection(self):
        return [p for p in self.order if p in self.sel]

    def selection_set(self, items):
        self.sel = set(i for i in items if i in self.rows)
        self._paint_all()
        self.on_change()

    def exists(self, p):
        return p in self.rows

    def fill(self, items):
        """items: [(path, name, sub, badge_kind, badge_text)]"""
        for w in self.inner.winfo_children():
            w.destroy()
        self.order, self.rows = [], {}
        for path, name, sub, kind, btxt in items:
            self._add(path, name, sub, kind, btxt)
        self.sel &= set(self.order)
        self._paint_all()
        self.canvas.yview_moveto(0)

    def _add(self, path, name, sub, kind, btxt):
        r = tk.Frame(self.inner, bg=C["side"], highlightthickness=1, highlightbackground=C["side"], cursor="hand2")
        r.pack(fill="x", padx=2, pady=2)
        chk = tk.Label(r, text="", width=2, font=(FONT, 9, "bold"), fg=C["white"], bg=C["side"],
                       highlightthickness=1, highlightbackground="#3a4452")
        chk.pack(side="left", padx=(10, 10), pady=10)
        mid = tk.Frame(r, bg=C["side"])
        mid.pack(side="left", fill="x", expand=True, pady=6)
        l1 = tk.Label(mid, text=name, font=(FONT, 10, "bold"), fg=C["text"], bg=C["side"], anchor="w")
        l1.pack(fill="x")
        l2 = tk.Label(mid, text=sub, font=(FONT, 9), fg=C["dim"], bg=C["side"], anchor="w")
        l2.pack(fill="x")
        badge = tk.Label(r, text=btxt, font=(FONT, 9), padx=8, pady=1)
        badge.pack(side="right", padx=10)
        self.rows[path] = {"frame": r, "chk": chk, "parts": [r, mid, l1, l2], "badge": badge, "kind": kind}
        self.order.append(path)
        self.set_badge(path, kind, btxt)
        for w in (r, chk, mid, l1, l2, badge):
            w.bind("<Button-1>", lambda e, p=path: self._click(p))
            w.bind("<Double-1>", lambda e, p=path: self.on_open(p))

    def _click(self, p):
        if p in self.sel:
            self.sel.discard(p)
        else:
            self.sel.add(p)
        self._paint(p)
        self.on_change()
        self.on_preview(p)

    def set_badge(self, p, kind, text):
        row = self.rows.get(p)
        if not row:
            return
        row["kind"] = kind
        fg, bg = {"ok": (C["ok"], C["ok_bg"]), "run": (C["run"], C["run_bg"]),
                  "err": (C["err"], C["err_bg"])}.get(kind, (C["wait"], C["wait_bg"]))
        row["badge"].configure(text=text, fg=fg, bg=bg)

    def set_current(self, p):
        old, self.current = self.current, p
        for q in (old, p):
            if q in self.rows:
                self._paint(q)
        if p in self.rows:
            self.update_idletasks()
            y = self.rows[p]["frame"].winfo_y()
            h = max(1, self.inner.winfo_height())
            self.canvas.yview_moveto(max(0, (y - 80) / h))

    def _paint(self, p):
        row = self.rows[p]
        bg = C["cur"] if p == self.current else C["side"]
        for w in row["parts"]:
            w.configure(bg=bg)
        row["frame"].configure(highlightbackground=C["curline"] if p == self.current else C["side"])
        on = p in self.sel
        row["chk"].configure(text="✓" if on else "", bg=C["blue"] if on else bg,
                             highlightbackground=C["blue"] if on else "#3a4452")

    def _paint_all(self):
        for p in self.order:
            self._paint(p)


def dark_button(parent, text, cmd, primary=False, big=False):
    bg = C["blue"] if primary else "#1c232e"
    b = tk.Button(parent, text=text, command=cmd, relief="flat", bd=0, cursor="hand2",
                  bg=bg, fg=C["white"] if primary else C["text"], activebackground=C["blue2"] if primary else "#263040",
                  activeforeground=C["white"], font=(FONT, 12 if big else 9, "bold" if primary else "normal"),
                  padx=8, pady=12 if big else 7, highlightthickness=0 if primary else 1,
                  highlightbackground=C["line"])
    return b


class App:
    def __init__(self):
        self.cfg = load_config()
        self.stop_event = threading.Event()
        self.worker = None
        self.patient_event = threading.Event()
        self.patient_answer = None
        self.waiting_patient = False
        self.prompt_win = None
        self.thumbs = []
        self.run_state = None
        self.batch_avg = None

        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} {APP_VERSION} — снимки КПКТ для Ez3D-i")
        self.root.geometry("1180x780")
        self.root.minsize(1020, 680)
        self.root.configure(bg=C["bg"])
        st = ttk.Style(self.root)
        st.configure("Dark.Vertical.TScrollbar", background="#1c232e", troughcolor=C["side"])

        # «Сценарий» и «Настройки» — в отдельном окне (кнопка ⚙)
        self.settings_win = tk.Toplevel(self.root)
        self.settings_win.title(f"{APP_NAME} — сценарий и настройки")
        self.settings_win.geometry("980x720")
        self.settings_win.withdraw()
        self.settings_win.protocol("WM_DELETE_WINDOW", self.hide_settings)
        nb = ttk.Notebook(self.settings_win)
        nb.pack(fill="both", expand=True, padx=6, pady=6)
        self.tab_steps = ttk.Frame(nb)
        self.tab_settings = ttk.Frame(nb)
        nb.add(self.tab_steps, text="Сценарий (шаги)")
        nb.add(self.tab_settings, text="Настройки")
        self.settings_nb = nb

        self.build_main()
        self.build_steps()
        self.build_settings()
        self.register_hotkeys()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.check_screen()

    def show_settings(self):
        self.settings_win.deiconify()
        self.settings_win.lift()

    def hide_settings(self):
        self.save_settings(quiet=True)
        self.settings_win.withdraw()
        self.refresh_patients()

    # ---------- главное окно
    def build_main(self):
        root = self.root
        side = tk.Frame(root, bg=C["side"], width=360)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(root, bg="#222a35", width=1).pack(side="left", fill="y")
        content = tk.Frame(root, bg=C["bg"])
        content.pack(side="left", fill="both", expand=True)

        # --- папка
        pf = tk.Frame(side, bg=C["panel"], highlightthickness=1, highlightbackground=C["line"])
        pf.pack(fill="x", padx=16, pady=(16, 8))
        self.v_root_main = tk.StringVar(value=self.cfg["root_folder"])
        e = tk.Entry(pf, textvariable=self.v_root_main, bg=C["panel"], fg=C["text"], insertbackground=C["text"],
                     relief="flat", font=(FONT, 10), highlightthickness=0)
        e.pack(side="left", fill="x", expand=True, padx=(10, 4), pady=8)
        e.bind("<Return>", lambda ev: self.refresh_patients())
        lk = tk.Label(pf, text="Обзор…", fg=C["link"], bg=C["panel"], font=(FONT, 10), cursor="hand2")
        lk.pack(side="right", padx=10)
        lk.bind("<Button-1>", lambda ev: self.browse_root_main())

        sf = tk.Frame(side, bg=C["side"])
        sf.pack(fill="x", padx=16)
        tk.Label(sf, text="🔍", bg=C["side"], fg=C["dim"], font=(FONT, 9)).pack(side="left")
        self.v_search = tk.StringVar()
        self.v_search.trace_add("write", lambda *a: self.refresh_patients())
        tk.Entry(sf, textvariable=self.v_search, bg=C["side"], fg=C["text"], insertbackground=C["text"],
                 relief="flat", font=(FONT, 9), highlightthickness=1, highlightbackground="#222a35",
                 highlightcolor=C["curline"]).pack(side="left", fill="x", expand=True, padx=(4, 0), ipady=3)

        hf = tk.Frame(side, bg=C["side"])
        hf.pack(fill="x", padx=16, pady=(12, 2))
        self.v_count = tk.StringVar()
        self.v_sel_info = tk.StringVar()
        tk.Label(hf, textvariable=self.v_count, bg=C["side"], fg=C["dim"], font=(FONT, 8, "bold")).pack(side="left")
        tk.Label(hf, textvariable=self.v_sel_info, bg=C["side"], fg=C["dim"], font=(FONT, 8, "bold")).pack(side="right")
        lf = tk.Frame(side, bg=C["side"])
        lf.pack(fill="x", padx=16, pady=(0, 4))
        for txt, fn in (("все", lambda: self.ptree.selection_set(self.ptree.get_children())),
                        ("без снимков", self.select_not_done),
                        ("снять выбор", lambda: self.ptree.selection_set([]))):
            l = tk.Label(lf, text=txt, fg=C["link"], bg=C["side"], font=(FONT, 9), cursor="hand2")
            l.pack(side="left", padx=(0, 12))
            l.bind("<Button-1>", lambda ev, f=fn: f())
        rf = tk.Label(lf, text="↻ обновить", fg=C["link"], bg=C["side"], font=(FONT, 9), cursor="hand2")
        rf.pack(side="right")
        rf.bind("<Button-1>", lambda ev: self.refresh_all())
        self.root.bind_all("<F5>", lambda ev: self.refresh_all())

        # --- кнопки (снизу)
        bf = tk.Frame(side, bg=C["side"])
        bf.pack(side="bottom", fill="x", padx=16, pady=16)
        self.btn_main = dark_button(bf, "▶  Выбранные папки (F9)", self.main_button, primary=True, big=True)
        self.btn_main.pack(fill="x")
        row = tk.Frame(bf, bg=C["side"])
        row.pack(fill="x", pady=(8, 0))
        for i, (txt, fn) in enumerate((("▶▶ Все папки", self.start_all), ("📷 Один снимок", self.start_single),
                                       ("📂 Папка", self.open_folder), ("⚙", self.show_settings))):
            b = dark_button(row, txt, fn)
            b.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
            row.columnconfigure(i, weight=0 if txt == "⚙" else 1)

        self.ptree = PatientList(side, self.update_sel_info, self.open_patient_folder, self.preview_patient)
        self.ptree.pack(fill="both", expand=True, padx=14)

        # --- правая часть
        tf = tk.Frame(content, bg=C["bg"])
        tf.pack(fill="x", padx=24, pady=(18, 0))
        self.v_head = tk.StringVar(value="Выберите пациентов")
        self.v_headsub = tk.StringVar()
        tk.Label(tf, textvariable=self.v_head, bg=C["bg"], fg=C["white"], font=(FONT, 18, "bold")).pack(side="left")
        tk.Label(tf, textvariable=self.v_headsub, bg=C["bg"], fg=C["dim"], font=(FONT, 11)).pack(side="left", padx=12, pady=(6, 0))

        self.bar = tk.Canvas(content, height=8, bg="#1c232e", highlightthickness=0, bd=0)
        self.bar.pack(fill="x", padx=24, pady=(12, 6))
        self.bar_val = 0.0
        self.bar.bind("<Configure>", lambda e: self.set_progress(self.bar_val))

        sl = tk.Frame(content, bg=C["bg"])
        sl.pack(fill="x", padx=24)
        self.v_status = tk.StringVar(value="Откройте Ez3D-i на весь экран, отметьте пациентов слева и нажмите "
                                           "«Выбранные папки». Во время работы не трогайте мышь.")
        self.v_eta = tk.StringVar()
        tk.Label(sl, textvariable=self.v_status, bg=C["bg"], fg="#9aa4b2", font=(FONT, 10), anchor="w",
                 justify="left", wraplength=640).pack(side="left", fill="x", expand=True)
        tk.Label(sl, textvariable=self.v_eta, bg=C["bg"], fg="#9aa4b2", font=(FONT, 10)).pack(side="right")

        cf = tk.Frame(content, bg=C["bg"])
        cf.pack(fill="x", padx=24, pady=10)
        self.chips = {}
        for k, txt in (("grid", "Сетка включена"), ("cross", "Крестик убран"), ("loaded", "Пациент загружен")):
            l = tk.Label(cf, text="○ " + txt, font=(FONT, 9), padx=10, pady=4, highlightthickness=1)
            l.pack(side="left", padx=(0, 8))
            self.chips[k] = (l, txt)
        self.reset_chips()

        gf = tk.Frame(content, bg=C["bg"])
        gf.pack(fill="x", padx=24)
        self.cards = []
        titles = snap_titles(self.cfg) or [""] * 7
        fn = int(self.cfg.get("first_number", 5))
        COLS = 5
        for i in range(max(7, len(titles))):
            card = tk.Frame(gf, bg=C["card"], highlightthickness=1, highlightbackground="#232b36")
            card.grid(row=i // COLS, column=i % COLS, padx=(0, 10), pady=(0, 10), sticky="nsew")
            img = tk.Label(card, bg="#05070a", fg=C["link"], font=(FONT, 28), bd=0)
            img.pack(fill="both")
            cap = tk.Label(card, bg=C["card"], fg="#9aa4b2", font=(FONT, 9), anchor="w", padx=8, pady=5,
                           text=f"{fn + i}.jpg  {titles[i] if i < len(titles) else ''}")
            cap.pack(fill="x")
            self.cards.append({"frame": card, "img": img, "cap": cap})
        for c in range(COLS):
            gf.columnconfigure(c, weight=1, uniform="cards")
        self.thumb_state = (None, None)
        self._resize_job = None
        self._last_w = 0

        def on_resize(e):
            if abs(e.width - self._last_w) < 8:
                return
            self._last_w = e.width
            if self._resize_job:
                self.root.after_cancel(self._resize_job)
            self._resize_job = self.root.after(250, lambda: self.show_thumbs(*self.thumb_state))
        gf.bind("<Configure>", on_resize)

        lb = tk.Frame(content, bg=C["card"], highlightthickness=1, highlightbackground="#222a35")
        lb.pack(fill="both", expand=True, padx=24, pady=(4, 18))
        self.txt = tk.Text(lb, height=6, wrap="word", bg=C["card"], fg="#8a95a3", insertbackground=C["text"],
                           relief="flat", font=(MONO, 9), padx=10, pady=8, highlightthickness=0)
        self.txt.pack(fill="both", expand=True)
        self.refresh_patients()
        self.root.after(200, lambda: self.show_thumbs(None))

    # --- полоска, «чипы», миниатюры
    def set_progress(self, v):
        self.bar_val = max(0.0, min(1.0, v))
        w = self.bar.winfo_width()
        self.bar.delete("all")
        if self.bar_val > 0:
            self.bar.create_rectangle(0, 0, int(w * self.bar_val), 8, fill=C["blue2"], width=0)

    def reset_chips(self):
        for k, (l, txt) in self.chips.items():
            l.configure(text="○ " + txt, fg=C["dim"], bg=C["bg"], highlightbackground=C["line"])

    def set_chip(self, k, ok, text=None):
        if k not in self.chips:
            return
        l, txt = self.chips[k]
        if ok is None:
            return
        if ok:
            l.configure(text="✓ " + (text or txt), fg=C["chip"], bg=C["chip_bg"], highlightbackground=C["chip_line"])
        else:
            l.configure(text="✕ " + (text or txt), fg=C["err"], bg=C["err_bg"], highlightbackground="#5a2a28")

    def card_size(self):
        gw = self.cards[0]["frame"].master.winfo_width()
        w = (gw // 5 - 12) if gw > 200 else 160
        return w - 2, int((w - 2) * 0.66)

    def show_thumbs(self, folder, current=None):
        """Миниатюры 5…11.jpg из папки пациента; current — номер карточки, которая снимается сейчас."""
        self.thumbs = []
        self.thumb_state = (folder, current)
        ext = self.cfg.get("image_format", "jpg")
        fn = int(self.cfg.get("first_number", 5))
        tw, th = self.card_size()
        for i, c in enumerate(self.cards):
            path = os.path.join(folder, f"{fn + i}.{ext}") if folder else None
            ph = None
            if path and os.path.exists(path) and ImageTk and (current is None or i < current):
                try:
                    im = Image.open(path)
                    im.thumbnail((tw, th))
                    bgim = Image.new("RGB", (tw, th), (5, 7, 10))
                    bgim.paste(im.convert("RGB"), ((tw - im.width) // 2, (th - im.height) // 2))
                    ph = ImageTk.PhotoImage(bgim)
                except Exception:
                    ph = None
            if not ph:
                ph = tk.PhotoImage(width=tw, height=th)
            c["img"].configure(image=ph, text="◌" if i == current else "", compound="center",
                               width=tw, height=th)
            self.thumbs.append(ph)
            c["frame"].configure(highlightbackground=C["blue2"] if i == current else "#232b36")
            c["cap"].configure(fg=C["text"] if i == current else "#9aa4b2")

    def preview_patient(self, d):
        if self.worker and self.worker.is_alive():
            return
        self.cur_preview = d
        name, date = split_name(os.path.basename(d))
        tgt = target_folder(self.cfg, d)
        _, ndcm = dicom_info(self.cfg, d)
        have = self.count_shots(tgt)
        self.v_head.set(name)
        self.v_headsub.set(" · ".join(x for x in (date, f"{ndcm} .dcm", f"снимков {have} из {len(self.cards)}") if x))
        self.set_progress(have / max(1, len(self.cards)))
        self.v_status.set(tgt)
        self.v_eta.set("")
        self.reset_chips()
        self.ptree.set_current(d)
        self.show_thumbs(tgt)

    def count_shots(self, folder):
        ext = self.cfg.get("image_format", "jpg")
        fn = int(self.cfg.get("first_number", 5))
        return sum(1 for i in range(len(self.cards)) if os.path.exists(os.path.join(folder, f"{fn + i}.{ext}")))

    def update_sel_info(self):
        self.v_sel_info.set(f"ВЫБРАНО {len(self.ptree.selection())}")

    def open_patient_folder(self, d):
        t = target_folder(self.cfg, d)
        folder = t if os.path.isdir(t) else d
        if os.path.isdir(folder) and hasattr(os, "startfile"):
            os.startfile(folder)

    def main_button(self):
        if self.worker and self.worker.is_alive():
            self.request_stop()
        else:
            self.start_selected()

    def set_running(self, running):
        if running:
            self.btn_main.configure(text="■  Остановить (Esc)", bg=C["blue"])
        else:
            self.btn_main.configure(text="▶  Выбранные папки (F9)", bg=C["blue"])

    # --- события от исполнителя (из рабочего потока)
    def ui(self, fn, *a):
        self.root.after(0, lambda: fn(*a))

    def on_step(self, st):
        def f():
            rs = self.run_state
            if not rs:
                return
            if st.get("type") == "snap":
                n = rs["shot"]
                self.v_headsub.set(f"пациент {rs['k']} из {rs['n']} · снимок {n + 1} из {len(self.cards)}")
                self.show_thumbs(rs["tgt"], current=n)
                self.set_progress((rs["k"] - 1 + n / len(self.cards)) / rs["n"])
            self.v_status.set(st.get("name", ""))
        self.ui(f)

    def on_check(self, grid_ok, cross_ok):
        def f():
            self.set_chip("grid", grid_ok, None if grid_ok or grid_ok is None else "Сетку включить не удалось")
            self.set_chip("cross", cross_ok, None if cross_ok or cross_ok is None else "Крестик не убрался")
        self.ui(f)

    def on_loaded(self):
        self.ui(lambda: self.set_chip("loaded", True))

    def on_saved(self, path):
        def f():
            rs = self.run_state
            if not rs:
                return
            rs["shot"] += 1
            self.show_thumbs(rs["tgt"], current=rs["shot"] if rs["shot"] < len(self.cards) else None)
            self.ptree.set_badge(rs["d"], "run", f"● {rs['shot']}/{len(self.cards)}")
            self.set_progress((rs["k"] - 1 + rs["shot"] / len(self.cards)) / rs["n"])
        self.ui(f)

    def on_patient(self, d, k, n):
        def f():
            name, date = split_name(os.path.basename(d))
            tgt = target_folder(self.cfg, d)
            self.run_state = {"d": d, "k": k, "n": n, "tgt": tgt, "shot": 0, "t0": time.time()}
            self.v_head.set(name)
            self.v_headsub.set(f"пациент {k} из {n}")
            self.reset_chips()
            self.ptree.set_current(d)
            self.ptree.set_badge(d, "run", f"● 0/{len(self.cards)}")
            self.show_thumbs(None)
            self.set_progress((k - 1) / n)
            self.tick_eta()
        self.ui(f)

    def tick_eta(self):
        rs = self.run_state
        if not rs or not (self.worker and self.worker.is_alive()):
            self.v_eta.set("")
            return
        per = self.batch_avg or 60.0
        left = per * (rs["n"] - rs["k"] + 1) - (time.time() - rs["t0"])
        left = max(left, 5)
        self.v_eta.set(f"осталось ≈ {int(left // 60)} мин {int(left % 60):02d} с" if left >= 60
                       else f"осталось ≈ {int(left)} с")
        self.root.after(1000, self.tick_eta)

    def browse_root_main(self):
        d = filedialog.askdirectory(initialdir=self.v_root_main.get() or "C:\\")
        if d:
            d = os.path.normpath(d)
            self.v_root_main.set(d)
            if hasattr(self, "v_root"):
                self.v_root.set(d)
            self.cfg["root_folder"] = d
            save_config(self.cfg)
            self.refresh_patients()

    def refresh_all(self):
        """Кнопка «Обновить» / F5: заново прочитать папки и миниатюры (например, после удаления снимка)."""
        if self.worker and self.worker.is_alive():
            return
        self.refresh_patients()
        d = getattr(self, "cur_preview", None)
        if d and os.path.isdir(d):
            self.preview_patient(d)
        self.log("Список и снимки обновлены")

    def refresh_patients(self):
        root = self.v_root_main.get().strip()
        if root != self.cfg["root_folder"]:
            self.cfg["root_folder"] = root
            if hasattr(self, "v_root"):
                self.v_root.set(root)
        q = self.v_search.get().strip().lower() if hasattr(self, "v_search") else ""
        n_img = len(self.cards) if hasattr(self, "cards") else 7
        items, total = [], 0
        for d in list_patient_dirs(root):
            base = os.path.basename(d)
            total += 1
            if q and q not in base.lower():
                continue
            name, date = split_name(base)
            tgt = target_folder(self.cfg, d)
            _, ndcm = dicom_info(self.cfg, d)
            sub = " · ".join(x for x in (date, f"{ndcm} .dcm") if x)
            if is_done(self.cfg, tgt):
                kind, btxt = "ok", f"✓ {self.count_shots(tgt) if hasattr(self, 'cards') else n_img}/{n_img}"
            elif not ndcm:
                kind, btxt = "err", "нет DICOM"
            else:
                kind, btxt = "wait", "нет снимков"
            items.append((d, name, sub, kind, btxt))
        self.ptree.fill(items)
        self.v_count.set(f"ПАЦИЕНТЫ · {total}")
        self.update_sel_info()

    def select_not_done(self):
        ids = [i for i in self.ptree.get_children()
               if not is_done(self.cfg, target_folder(self.cfg, i))]
        self.ptree.selection_set(ids)

    def selected_dirs(self):
        return self.ptree.selection()

    def log(self, msg):
        line = f"{datetime.now():%H:%M:%S} {msg}"
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass
        self.root.after(0, lambda: (self.txt.insert("end", line + "\n"), self.txt.see("end")))


    # ---------- вкладка «Сценарий»
    def cur_steps(self):
        return self.cfg.setdefault(self.cur_key, json.loads(json.dumps(SCENARIO_DEFAULTS[self.cur_key])))

    def on_scenario(self, _e=None):
        label = self.v_scen.get()
        self.cur_key = next(k for k, l in SCENARIOS if l == label)
        self.refresh_steps()

    def build_steps(self):
        f = self.tab_steps
        self.cur_key = "steps"
        top = ttk.Frame(f)
        top.pack(fill="x", padx=8, pady=(8, 0))
        ttk.Label(top, text="Сценарий:").pack(side="left")
        self.v_scen = tk.StringVar(value=dict(SCENARIOS)["steps"])
        cb = ttk.Combobox(top, textvariable=self.v_scen, values=[l for _, l in SCENARIOS],
                          state="readonly", width=24)
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", self.on_scenario)
        ttk.Label(top, text="Для каждого пациента: 1 → 2 → 3. Если в «Открытии» все шаги выключены,\n"
                            "программа попросит открыть пациента вручную (F9).", foreground="#555").pack(side="left", padx=8)
        cols = ("on", "type", "name", "coords", "wait")
        self.tree = ttk.Treeview(f, columns=cols, show="headings", selectmode="browse")
        for c, t, w in (("on", "Вкл", 40), ("type", "Тип", 110), ("name", "Описание", 480),
                        ("coords", "Координаты", 170), ("wait", "Пауза, с", 70)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True, padx=8, pady=8)
        self.tree.bind("<Double-1>", lambda e: self.toggle_step())

        b = ttk.Frame(f)
        b.pack(fill="x", padx=8, pady=4)
        ttk.Button(b, text="Вкл/выкл", command=self.toggle_step).pack(side="left", padx=2)
        ttk.Button(b, text="Записать координату (3 сек)", command=self.record_coord).pack(side="left", padx=2)
        ttk.Button(b, text="Изменить…", command=self.edit_step).pack(side="left", padx=2)
        ttk.Button(b, text="Выполнить шаг", command=self.test_step).pack(side="left", padx=2)
        ttk.Button(b, text="↑", width=3, command=lambda: self.move_step(-1)).pack(side="left", padx=2)
        ttk.Button(b, text="↓", width=3, command=lambda: self.move_step(1)).pack(side="left", padx=2)
        ttk.Button(b, text="+ Добавить", command=self.add_step).pack(side="left", padx=2)
        ttk.Button(b, text="Удалить", command=self.del_step).pack(side="left", padx=2)
        ttk.Button(b, text="Сбросить", command=self.reset_steps).pack(side="right", padx=2)
        ttk.Label(f, text="«Записать координату»: выберите шаг, нажмите кнопку, за 3 секунды наведите мышь "
                          "на нужную кнопку в Ez3D-i и не двигайте. Координаты сохранятся автоматически.",
                  wraplength=900, foreground="#555").pack(fill="x", padx=10, pady=4)
        self.refresh_steps()

    def coords_text(self, st):
        t = st["type"]
        if t in ("click", "dblclick"):
            return f"{st['x']}, {st['y']}"
        if t == "drag":
            return f"{st['x']},{st['y']} → {st['x2']},{st['y2']}"
        if t == "curve":
            return f"HU {st['hu_from']} → {st['hu_to']}, y={st['y']}"
        if t == "key":
            return st.get("keys", "")
        if t in ("type", "run"):
            return st.get("text", "")
        if t in ("wait_window", "close_window", "activate"):
            return st.get("title", "")
        return ""

    def refresh_steps(self, select=None):
        self.tree.delete(*self.tree.get_children())
        for i, st in enumerate(self.cur_steps()):
            self.tree.insert("", "end", iid=str(i), values=(
                "✔" if st.get("on", True) else "—", STEP_TYPES.get(st["type"], st["type"]),
                st["name"], self.coords_text(st), st.get("wait", "")))
        if select is not None and 0 <= select < len(self.cur_steps()):
            self.tree.selection_set(str(select))
            self.tree.see(str(select))
        save_config(self.cfg)

    def sel(self):
        s = self.tree.selection()
        return int(s[0]) if s else None

    def toggle_step(self):
        i = self.sel()
        if i is None:
            return
        self.cur_steps()[i]["on"] = not self.cur_steps()[i].get("on", True)
        self.refresh_steps(i)

    def move_step(self, d):
        i = self.sel()
        if i is None or not (0 <= i + d < len(self.cur_steps())):
            return
        s = self.cur_steps()
        s[i], s[i + d] = s[i + d], s[i]
        self.refresh_steps(i + d)

    def add_step(self):
        i = self.sel()
        st = {"on": True, "type": "click", "name": "Новый шаг", "x": 960, "y": 540, "wait": 1.0}
        pos = (i + 1) if i is not None else len(self.cur_steps())
        self.cur_steps().insert(pos, st)
        self.refresh_steps(pos)
        self.edit_step()

    def del_step(self):
        i = self.sel()
        if i is not None and messagebox.askyesno(APP_NAME, "Удалить шаг?"):
            del self.cur_steps()[i]
            self.refresh_steps(min(i, len(self.cur_steps()) - 1))

    def reset_steps(self):
        if messagebox.askyesno(APP_NAME, "Вернуть этот сценарий к исходному? Ваши изменения шагов пропадут."):
            self.cfg[self.cur_key] = json.loads(json.dumps(SCENARIO_DEFAULTS[self.cur_key]))
            self.refresh_steps()

    def record_coord(self):
        i = self.sel()
        if i is None:
            return
        st = self.cur_steps()[i]
        if st["type"] not in ("click", "dblclick", "drag", "curve"):
            messagebox.showinfo(APP_NAME, "У этого шага нет координат.")
            return
        self.root.iconify()

        def worker():
            time.sleep(3)
            x, y = pyautogui.position()
            if st["type"] == "curve":
                st["y"] = y
            elif st["type"] == "drag":
                st["x"], st["y"] = x, y
                time.sleep(0.2)
                self.root.after(0, lambda: messagebox.showinfo(
                    APP_NAME, "Начальная точка записана. Конечную точку задайте через «Изменить…»."))
            else:
                st["x"], st["y"] = x, y
            self.root.after(0, lambda: (self.root.deiconify(), self.refresh_steps(i)))
            self.log(f"Записана координата для шага {i + 1}: {x}, {y}")

        threading.Thread(target=worker, daemon=True).start()

    def edit_step(self):
        i = self.sel()
        if i is None:
            return
        st = self.cur_steps()[i]
        w = tk.Toplevel(self.root)
        w.title("Шаг сценария")
        w.transient(self.root)
        fields = ["name", "type", "x", "y", "x2", "y2", "hu_from", "hu_to", "keys", "text", "title",
                  "timeout", "wait"]
        labels = {"name": "Описание", "type": "Тип", "x": "X", "y": "Y", "x2": "X2 (drag)",
                  "y2": "Y2 (drag)", "hu_from": "HU из (curve)", "hu_to": "HU в (curve)",
                  "keys": "Клавиши, напр. ctrl+s", "text": "Текст/команда: {фамилия} {имя} {фио} {дата} {dicom} {dicom_файл}",
                  "title": "Заголовок окна (часть)", "timeout": "Таймаут ожидания, с",
                  "wait": "Пауза после, с"}
        vars_ = {}
        for r, k in enumerate(fields):
            ttk.Label(w, text=labels[k]).grid(row=r, column=0, sticky="e", padx=4, pady=2)
            v = tk.StringVar(value=str(st.get(k, "")))
            vars_[k] = v
            if k == "type":
                ttk.Combobox(w, textvariable=v, values=list(STEP_TYPES.keys()), state="readonly",
                             width=20).grid(row=r, column=1, sticky="w")
            else:
                ttk.Entry(w, textvariable=v, width=60 if k in ("name", "text", "title") else 12).grid(row=r, column=1, sticky="w")

        def ok():
            for k, v in vars_.items():
                val = v.get().strip()
                if val == "":
                    st.pop(k, None) if k not in ("name", "type") else None
                    continue
                if k in ("x", "y", "x2", "y2", "hu_from", "hu_to"):
                    st[k] = int(float(val))
                elif k in ("wait", "timeout"):
                    st[k] = float(val)
                else:
                    st[k] = val
            w.destroy()
            self.refresh_steps(i)

        ttk.Button(w, text="OK", command=ok).grid(row=len(fields), column=1, sticky="e", pady=6)

    def test_step(self):
        i = self.sel()
        if i is None:
            return
        st = dict(self.cur_steps()[i], on=True)
        self.launch([st], single_test=True)

    # ---------- вкладка «Настройки»
    def build_settings(self):
        f = self.tab_settings
        g = ttk.Frame(f)
        g.pack(fill="x", padx=10, pady=10)
        self.v_root = tk.StringVar(value=self.cfg["root_folder"])
        self.v_tpl = tk.StringVar(value=self.cfg["subfolder_template"])
        self.v_sub = tk.BooleanVar(value=self.cfg["save_into_subfolder"])
        self.v_pause = tk.BooleanVar(value=self.cfg["pause_before_patient"])
        self.v_skip = tk.BooleanVar(value=self.cfg["skip_done"])
        self.v_first = tk.IntVar(value=self.cfg.get("first_number", 5))
        self.v_dcm = tk.StringVar(value=self.cfg.get("dicom_subfolder", "д"))
        self.v_fmt = tk.StringVar(value=self.cfg["image_format"])
        self.v_q = tk.IntVar(value=self.cfg["jpeg_quality"])
        self.v_crop = tk.BooleanVar(value=self.cfg["autocrop"])
        self.v_pad = tk.IntVar(value=self.cfg["crop_padding"])
        self.v_stable = tk.BooleanVar(value=self.cfg["wait_stable"])
        self.v_speed = tk.DoubleVar(value=self.cfg["speed"])
        self.v_open = tk.BooleanVar(value=self.cfg["open_folder_after"])
        self.v_min = tk.BooleanVar(value=self.cfg["minimize_during_run"])
        self.v_title = tk.StringVar(value=self.cfg["window_title"])
        self.v_rect = tk.StringVar(value=", ".join(map(str, self.cfg["view_rect"])))
        self.v_cross = tk.BooleanVar(value=self.cfg.get("hide_cross", True))
        self.v_grid = tk.BooleanVar(value=self.cfg.get("ensure_grid", True))
        self.v_gridbtn = tk.StringVar(value=", ".join(map(str, self.cfg.get("grid_button", [670, 75]))))

        r = 0
        ttk.Label(g, text="Корневая папка:").grid(row=r, column=0, sticky="e", pady=3)
        ttk.Entry(g, textvariable=self.v_root, width=42).grid(row=r, column=1, sticky="w")
        ttk.Button(g, text="Обзор…", command=self.browse_root).grid(row=r, column=2, padx=4)
        r += 1
        ttk.Checkbutton(g, text="Сохранять в подпапку пациента с именем:", variable=self.v_sub).grid(
            row=r, column=0, sticky="e", pady=3)
        ttk.Entry(g, textvariable=self.v_tpl, width=42).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Label(g, text="{фио} = имя папки без даты рождения, {папка} = имя папки целиком",
                  foreground="#555").grid(row=r, column=1, columnspan=2, sticky="w")
        r += 1
        ttk.Checkbutton(g, text="Перед каждым пациентом ждать, пока его откроют в EasyDent",
                        variable=self.v_pause).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Checkbutton(g, text="Пропускать пациентов, у которых снимки уже есть (иначе перезаписать)",
                        variable=self.v_skip).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Label(g, text="Номер первого снимка:").grid(row=r, column=0, sticky="e", pady=3)
        fr2 = ttk.Frame(g)
        fr2.grid(row=r, column=1, sticky="w")
        ttk.Spinbox(fr2, from_=1, to=999, textvariable=self.v_first, width=5).pack(side="left")
        ttk.Label(fr2, text="   папка с DICOM внутри пациента:").pack(side="left")
        ttk.Entry(fr2, textvariable=self.v_dcm, width=8).pack(side="left")
        r += 1
        ttk.Label(g, text="Формат:").grid(row=r, column=0, sticky="e", pady=3)
        fr = ttk.Frame(g)
        fr.grid(row=r, column=1, sticky="w")
        ttk.Combobox(fr, textvariable=self.v_fmt, values=["jpg", "png"], width=6, state="readonly").pack(side="left")
        ttk.Label(fr, text="  качество JPEG:").pack(side="left")
        ttk.Spinbox(fr, from_=50, to=100, textvariable=self.v_q, width=5).pack(side="left")
        r += 1
        ttk.Checkbutton(g, text="Обрезать по черепу, поле (пикс.):", variable=self.v_crop).grid(
            row=r, column=0, columnspan=1, sticky="e")
        ttk.Spinbox(g, from_=0, to=300, textvariable=self.v_pad, width=6).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Checkbutton(g, text="Ждать, пока 3D-картинка дорисуется", variable=self.v_stable).grid(
            row=r, column=1, sticky="w")
        r += 1
        ttk.Label(g, text="Множитель пауз (медленный ПК → 1.5–2):").grid(row=r, column=0, sticky="e", pady=3)
        ttk.Spinbox(g, from_=0.3, to=5, increment=0.1, textvariable=self.v_speed, width=6).grid(
            row=r, column=1, sticky="w")
        r += 1
        ttk.Checkbutton(g, text="Открыть папку пациента после завершения", variable=self.v_open).grid(
            row=r, column=1, sticky="w")
        r += 1
        ttk.Checkbutton(g, text="Сворачивать окно программы во время работы", variable=self.v_min).grid(
            row=r, column=1, sticky="w")
        r += 1
        ttk.Label(g, text="Заголовок окна 3D-программы:").grid(row=r, column=0, sticky="e", pady=3)
        ttk.Entry(g, textvariable=self.v_title, width=20).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Checkbutton(g, text="Перед снимком убирать крестик (пробел)", variable=self.v_cross).grid(
            row=r, column=1, sticky="w")
        r += 1
        ttk.Checkbutton(g, text="Перед снимком включать сетку, кнопка X, Y:", variable=self.v_grid).grid(
            row=r, column=0, sticky="e")
        ttk.Entry(g, textvariable=self.v_gridbtn, width=12).grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Label(g, text="Область 3D-окна (лев, верх, прав, низ):").grid(row=r, column=0, sticky="e", pady=3)
        ttk.Entry(g, textvariable=self.v_rect, width=24).grid(row=r, column=1, sticky="w")
        ttk.Button(g, text="Пробный снимок", command=self.preview_snap).grid(row=r, column=2, padx=4)
        r += 1
        ttk.Button(g, text="Сохранить настройки", command=self.save_settings).grid(row=r, column=1, sticky="w", pady=10)
        ttk.Label(f, text=f"Файл настроек: {CONFIG_PATH}\nЖурнал: {LOG_PATH}", foreground="#555").pack(
            anchor="w", padx=12)

    def browse_root(self):
        d = filedialog.askdirectory(initialdir=self.v_root.get() or "C:\\")
        if d:
            self.v_root.set(os.path.normpath(d))

    def save_settings(self, quiet=False):
        c = self.cfg
        c["root_folder"] = self.v_root.get().strip()
        c["subfolder_template"] = self.v_tpl.get().strip()
        c["save_into_subfolder"] = bool(self.v_sub.get())
        c["pause_before_patient"] = bool(self.v_pause.get())
        c["skip_done"] = bool(self.v_skip.get())
        c["first_number"] = int(self.v_first.get())
        c["dicom_subfolder"] = self.v_dcm.get().strip() or "д"
        c["image_format"] = self.v_fmt.get()
        c["jpeg_quality"] = int(self.v_q.get())
        c["autocrop"] = bool(self.v_crop.get())
        c["crop_padding"] = int(self.v_pad.get())
        c["wait_stable"] = bool(self.v_stable.get())
        c["speed"] = float(self.v_speed.get())
        c["open_folder_after"] = bool(self.v_open.get())
        c["minimize_during_run"] = bool(self.v_min.get())
        c["window_title"] = self.v_title.get().strip() or "Ez3D-i"
        try:
            rect = [int(x) for x in re.split(r"[,\s]+", self.v_rect.get().strip()) if x]
            if len(rect) == 4:
                c["view_rect"] = rect
        except ValueError:
            pass
        c["hide_cross"] = bool(self.v_cross.get())
        c["ensure_grid"] = bool(self.v_grid.get())
        try:
            gb = [int(x) for x in re.split(r"[,\s]+", self.v_gridbtn.get().strip()) if x]
            if len(gb) == 2:
                c["grid_button"] = gb
        except ValueError:
            pass
        save_config(c)
        if hasattr(self, "v_root_main"):
            self.v_root_main.set(c["root_folder"])
            self.refresh_patients()
        if not quiet:
            self.log("Настройки сохранены")

    def preview_snap(self):
        self.save_settings(quiet=True)
        self.root.iconify()

        def w():
            time.sleep(1.0)
            hwnd = find_window(self.cfg["window_title"])
            if hwnd:
                activate_window(hwnd)
                time.sleep(0.8)
            img = make_snapshot(self.cfg)
            p = os.path.join(config_dir(), "preview.png")
            img.save(p)
            self.root.after(0, self.root.deiconify)
            os.startfile(p)

        threading.Thread(target=w, daemon=True).start()

    # ---------- запуск
    def check_screen(self):
        sw, sh = pyautogui.size()
        if (sw, sh) != (1920, 1080):
            self.log(f"ВНИМАНИЕ: экран {sw}×{sh}, а координаты сняты для 1920×1080. "
                     f"Проверьте шаги на вкладке «Сценарий» (кнопка «Записать координату»).")

    def register_hotkeys(self):
        if not keyboard:
            self.log("Горячие клавиши недоступны (нет модуля keyboard).")
            return
        try:
            keyboard.add_hotkey("f9", lambda: self.root.after(0, self.on_f9))
            keyboard.add_hotkey("f10", lambda: self.root.after(0, self.start_single))
            keyboard.add_hotkey("esc", self.request_stop)
        except Exception as e:
            self.log(f"Горячие клавиши не зарегистрированы: {e}")

    def request_stop(self):
        if self.worker and self.worker.is_alive():
            self.stop_event.set()
            self.log("Остановка…")

    def on_f9(self):
        # F9: если программа ждёт «откройте пациента» — продолжить, иначе запустить выбранные папки
        if self.waiting_patient:
            self.answer_patient("go")
        else:
            self.start_selected()

    def start_selected(self):
        dirs = self.selected_dirs()
        if not dirs:
            messagebox.showinfo(APP_NAME, "Выделите одну или несколько папок пациентов "
                                          "(или нажмите «Все папки»).")
            return
        self.launch_batch(dirs)

    def start_all(self):
        dirs = list(self.ptree.get_children())
        if not dirs:
            messagebox.showinfo(APP_NAME, "В выбранной папке нет папок пациентов.")
            return
        if messagebox.askyesno(APP_NAME, f"Обработать все папки ({len(dirs)} шт.)?"):
            self.launch_batch(dirs)

    def start_single(self):
        dirs = self.selected_dirs()
        if len(dirs) != 1:
            messagebox.showinfo(APP_NAME, "Для одного снимка выделите одну папку пациента.")
            return
        steps = [{"on": True, "type": "activate", "name": "Активировать Ez3D-i"},
                 {"on": True, "type": "snap", "name": "СНИМОК текущего вида"}]
        self.launch_batch(dirs, steps=steps, ask=False)

    # --- окошко «Откройте пациента»
    def ask_patient(self, k, total, name):
        """Вызывается из рабочего потока; блокирует до ответа. Возвращает go / skip / stop."""
        self.patient_answer = None
        self.patient_event.clear()
        self.root.after(0, lambda: self.show_patient_prompt(k, total, name))
        while not self.patient_event.wait(0.2):
            if self.stop_event.is_set():
                self.root.after(0, self.close_patient_prompt)
                return "stop"
        return self.patient_answer

    def show_patient_prompt(self, k, total, name):
        self.waiting_patient = True
        w = tk.Toplevel()
        self.prompt_win = w
        w.title(f"{APP_NAME}: пациент {k} из {total}")
        w.attributes("-topmost", True)
        w.resizable(False, False)
        w.geometry("+200+120")
        ttk.Label(w, text=f"Пациент {k} из {total}", font=("Segoe UI", 10)).pack(padx=16, pady=(12, 0))
        ttk.Label(w, text=name, font=("Segoe UI", 14, "bold"), foreground="#1a5fb4").pack(padx=16, pady=6)
        ttk.Label(w, text="Откройте этого пациента в EasyDent (окно Ez3D-i, вкладка MPR),\n"
                          "затем нажмите «Готово» или F9.").pack(padx=16)
        b = ttk.Frame(w)
        b.pack(pady=12)
        ttk.Button(b, text="Готово (F9)", command=lambda: self.answer_patient("go")).pack(side="left", padx=4)
        ttk.Button(b, text="Пропустить", command=lambda: self.answer_patient("skip")).pack(side="left", padx=4)
        ttk.Button(b, text="Стоп", command=lambda: self.answer_patient("stop")).pack(side="left", padx=4)
        w.protocol("WM_DELETE_WINDOW", lambda: self.answer_patient("stop"))
        w.lift()

    def close_patient_prompt(self):
        self.waiting_patient = False
        if self.prompt_win is not None:
            try:
                self.prompt_win.destroy()
            except Exception:
                pass
            self.prompt_win = None

    def answer_patient(self, ans):
        if not self.waiting_patient:
            return
        self.root.after(0, self.close_patient_prompt)
        self.patient_answer = ans
        self.patient_event.set()

    # --- пакетная обработка
    def launch_batch(self, dirs, steps=None, ask=None):
        if self.worker and self.worker.is_alive():
            return
        self.save_settings(quiet=True)
        steps = steps or self.cfg["steps"]
        main = steps is self.cfg["steps"]
        auto_open = main and any(s.get("on", True) for s in self.cfg.get("open_steps", []))
        if ask is None:
            ask = self.cfg.get("pause_before_patient", True) and not auto_open
        self.stop_event.clear()
        self.batch_avg = None
        self.set_running(True)
        if self.cfg.get("minimize_during_run", True):
            self.root.iconify()
            self.settings_win.withdraw()

        def work():
            t0 = time.time()
            durations = []
            done, skipped, total_imgs = 0, 0, 0
            try:
                for k, d in enumerate(dirs, 1):
                    if self.stop_event.is_set():
                        raise Stopped()
                    name = os.path.basename(d)
                    tgt = target_folder(self.cfg, d)
                    done_already = main and is_done(self.cfg, tgt)
                    if done_already and self.cfg.get("skip_done", True):
                        self.log(f"=== {k}/{len(dirs)} {name}: уже есть {os.path.basename(first_file(self.cfg, tgt))} — пропуск")
                        skipped += 1
                        continue
                    if auto_open and not patient_vars(d, self.cfg)["{dicom_файл}"]:
                        self.log(f"=== {k}/{len(dirs)} {name}: нет файлов .dcm в «{self.cfg.get('dicom_subfolder', 'д')}» — пропуск")
                        skipped += 1
                        continue
                    if ask:
                        ans = self.ask_patient(k, len(dirs), name)
                        if ans == "skip":
                            self.log(f"=== {k}/{len(dirs)} {name}: пропущено")
                            skipped += 1
                            continue
                        if ans != "go":
                            raise Stopped()
                        time.sleep(0.5)
                    self.log(f"=== {k}/{len(dirs)} {name} → {tgt}")
                    tp = time.time()
                    self.on_patient(d, k, len(dirs))
                    start = int(self.cfg.get("first_number", 5)) if main else next_number(tgt)
                    runner = Runner(self.cfg, tgt, start, self.log, self.stop_event, d, overwrite=main,
                                    ui=self if main else None)
                    if auto_open:
                        self.log("  открываю пациента в EasyDent…")
                        runner.run(self.cfg["open_steps"])
                    runner.run(steps)
                    if main:
                        runner.run(self.cfg.get("close_steps", []))
                    total_imgs += len(runner.saved)
                    done += 1
                    durations.append(time.time() - tp)
                    self.batch_avg = sum(durations) / len(durations)
                self.log(f"Готово за {time.time() - t0:.0f} с. Пациентов: {done}, пропущено: {skipped}, "
                         f"снимков: {total_imgs}")
                if done == 1 and self.cfg.get("open_folder_after") and total_imgs:
                    os.startfile(target_folder(self.cfg, dirs[-1]))
            except Stopped:
                self.log("Остановлено пользователем.")
            except pyautogui.FailSafeException:
                self.log("Остановлено: мышь в углу экрана.")
            except Exception as e:
                self.log(f"ОШИБКА: {e}")
                with open(LOG_PATH, "a", encoding="utf-8") as fh:
                    fh.write(traceback.format_exc())
            finally:
                self.root.after(0, lambda: self.batch_finished(dirs, main))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def batch_finished(self, dirs, main):
        self.close_patient_prompt()
        self.root.deiconify()
        self.set_running(False)
        rs, self.run_state = self.run_state, None
        self.refresh_patients()
        self.v_eta.set("")
        if rs and main:
            self.ptree.set_current(rs["d"])
            self.show_thumbs(rs["tgt"])
            self.v_headsub.set(f"пациент {rs['k']} из {rs['n']} · снимков {self.count_shots(rs['tgt'])} из {len(self.cards)}")
            self.set_progress(rs["k"] / rs["n"] if rs["k"] == rs["n"] else (rs["k"] - 1) / rs["n"])
        last = self.txt.get("end-2l", "end-1c").strip()
        self.v_status.set(last[9:] if len(last) > 9 else last)

    def launch(self, steps, single_test=False):
        """Выполнение отдельных шагов (кнопка «Выполнить шаг» на вкладке «Сценарий»)."""
        if self.worker and self.worker.is_alive():
            return
        dirs = self.selected_dirs()
        if any(s["type"] == "snap" for s in steps):
            if len(dirs) != 1:
                messagebox.showinfo(APP_NAME, "Для шага «СНИМОК» выделите одну папку пациента "
                                              "на первой вкладке.")
                return
            self.launch_batch(dirs, steps=steps, ask=False)
            return
        self.stop_event.clear()
        self.root.iconify()

        def work():
            try:
                pd = dirs[0] if len(dirs) == 1 else None
                Runner(self.cfg, None, 1, self.log, self.stop_event, pd).run(steps)
            except Exception as e:
                self.log(f"ОШИБКА: {e}")
            finally:
                self.root.after(0, self.root.deiconify)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def open_folder(self):
        dirs = self.selected_dirs()
        folder = self.cfg["root_folder"]
        if dirs:
            t = target_folder(self.cfg, dirs[0])
            folder = t if os.path.isdir(t) else dirs[0]
        if os.path.isdir(folder):
            os.startfile(folder)

    def on_close(self):
        self.save_settings(quiet=True)
        try:
            if keyboard:
                keyboard.unhook_all()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
