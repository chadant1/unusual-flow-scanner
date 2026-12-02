#!/usr/bin/env python3
"""
Unusual Flow Scanner - desktop app
==================================

A standalone Windows/Mac/Linux app (Tkinter, Python standard library only) that finds unusually
large option and stock buying from free data, and lets you look back over days and weeks.

Run:   python flow_scanner.py            (GUI)
       python flow_engine.py -h          (command line)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import webbrowser

import flow_engine as E

APP_NAME = E.APP_NAME
APP_VERSION = E.APP_VERSION

THEMES = {
    "Light": {
        "bg": "#f3f5f8", "panel": "#ffffff", "fg": "#1f2933", "muted": "#6b7480", "border": "#d5dbe3",
        "accent": "#0f766e", "accent_fg": "#ffffff", "accent_hover": "#115e59", "header": "#12333a",
        "header_fg": "#ffffff", "header_btn": "#1d4a52", "header_btn_hover": "#265d67", "entry": "#ffffff",
        "select": "#c9ece7", "select_fg": "#0b1220", "tree": "#ffffff", "heading": "#e8edf4",
        "buy_bg": "#e8f6ec", "buy_fg": "#14532d", "sell_bg": "#fbeaea", "sell_fg": "#7f1d1d",
        "hot_bg": "#c4ecd1", "hot_fg": "#0b3d20", "hotsell_bg": "#f5c6c6", "hotsell_fg": "#6b0f0f",
        "routine_bg": "#f3f3f3", "routine_fg": "#5f6670", "group_bg": "#dde8ea", "group_fg": "#102a33",
        "card": "#ffffff", "good": "#15803d", "bad": "#b91c1c", "dark": False, "sub": "#bcd6d9"},
    "Dark": {
        "bg": "#15171c", "panel": "#1e2229", "fg": "#e5e7eb", "muted": "#9aa3af", "border": "#323844",
        "accent": "#14b8a6", "accent_fg": "#06201d", "accent_hover": "#2dd4bf", "header": "#0d0f13",
        "header_fg": "#f3f4f6", "header_btn": "#23272f", "header_btn_hover": "#2e3440", "entry": "#272c35",
        "select": "#1f4a46", "select_fg": "#ffffff", "tree": "#1a1d23", "heading": "#252a33",
        "buy_bg": "#16301f", "buy_fg": "#a7f3c0", "sell_bg": "#371b1e", "sell_fg": "#fca5a5",
        "hot_bg": "#1d4a31", "hot_fg": "#d1fae5", "hotsell_bg": "#5a1d23", "hotsell_fg": "#ffe1e1",
        "routine_bg": "#1d2026", "routine_fg": "#878f9c", "group_bg": "#26323a", "group_fg": "#f3f4f6",
        "card": "#21262e", "good": "#4ade80", "bad": "#f87171", "dark": True, "sub": "#9aa3af"},
    "Midnight Blue": {
        "bg": "#1a2232", "panel": "#212b3d", "fg": "#dbe4f0", "muted": "#93a3ba", "border": "#34425c",
        "accent": "#5b9cf6", "accent_fg": "#0d1726", "accent_hover": "#7ab0f8", "header": "#121a28",
        "header_fg": "#e6eefb", "header_btn": "#24314a", "header_btn_hover": "#2e3e5d", "entry": "#28344b",
        "select": "#34507d", "select_fg": "#ffffff", "tree": "#1e2738", "heading": "#29354d",
        "buy_bg": "#1c3a35", "buy_fg": "#b5f0d3", "sell_bg": "#3b2433", "sell_fg": "#f5b3c4",
        "hot_bg": "#21523f", "hot_fg": "#dcfce7", "hotsell_bg": "#5a2638", "hotsell_fg": "#ffe4ec",
        "routine_bg": "#202a3b", "routine_fg": "#8797ae", "group_bg": "#2d3a55", "group_fg": "#f1f5fb",
        "card": "#24304a", "good": "#6ee7a8", "bad": "#fb8a9a", "dark": True, "sub": "#93a3ba"},
    "Sepia (warm)": {
        "bg": "#f2eadb", "panel": "#fbf6ec", "fg": "#3b2f24", "muted": "#7a6a58", "border": "#d9cbb3",
        "accent": "#9a5b2e", "accent_fg": "#fffaf1", "accent_hover": "#82491f", "header": "#5a3e2b",
        "header_fg": "#fdf6ea", "header_btn": "#6d4c36", "header_btn_hover": "#7d5a41", "entry": "#fffaf1",
        "select": "#e8d5b5", "select_fg": "#2b2018", "tree": "#fbf6ec", "heading": "#eee2cd",
        "buy_bg": "#e3efd9", "buy_fg": "#2f5320", "sell_bg": "#f3dcd5", "sell_fg": "#7a2a1b",
        "hot_bg": "#cfe5bf", "hot_fg": "#22401a", "hotsell_bg": "#ebc3b6", "hotsell_fg": "#5e1d10",
        "routine_bg": "#efe8dc", "routine_fg": "#857865", "group_bg": "#e6d9c2", "group_fg": "#2f241a",
        "card": "#fffaf1", "good": "#4d7c2f", "bad": "#a3361f", "dark": False, "sub": "#e8d6c2"},
}

LOOKBACK = {"Today": 1, "Last 3 days": 3, "Last 5 days": 5, "Last 10 days": 10, "Last 20 days": 20,
            "Last 30 days": 30, "Last 60 days": 60, "Last 90 days": 90}
UNIVERSE = {"default": "Default list (~230 popular tickers) + watchlist", "watch": "Watchlist only",
            "all": "All U.S. stocks (stock volume only; slow the first time)"}
PREMIUMS = {"$50K": 50e3, "$100K": 100e3, "$250K": 250e3, "$500K": 500e3, "$1M": 1e6, "$5M": 5e6}
DOLLARS = {"$5M": 5e6, "$20M": 20e6, "$50M": 50e6, "$100M": 100e6, "$500M": 500e6}
SIDES = {"Everything": "both", "Calls": "calls", "Puts": "puts", "Bullish": "bullish", "Bearish": "bearish"}
SCAN_MIN_REL = 2.0          # stock scans keep days >= 2x volume and >= $5M; the filters narrow it instantly
SCAN_MIN_DOLLAR = 5e6

OPT_COLS = [  # key, heading, width, anchor
    ("day", "Date", 76, "w"), ("ticker", "Ticker", 68, "w"), ("score", "Score", 58, "center"),
    ("sentiment", "Bias", 78, "w"), ("cp", "Type", 54, "center"), ("expiry", "Expires", 92, "w"),
    ("strike", "Strike", 74, "e"), ("dte", "Days", 54, "e"), ("volume", "Volume", 84, "e"),
    ("oi", "Open Int.", 88, "e"), ("ratio", "Vol/OI", 70, "e"), ("next_oi", "OI Next Day", 110, "e"),
    ("price", "Price", 72, "e"), ("lean", "Last At", 76, "center"), ("premium", "≈ Premium", 104, "e"),
    ("under", "Stock $", 84, "e"), ("otm", "OTM %", 80, "e"), ("iv", "IV", 60, "e"),
    ("cluster", "Same Day", 90, "center"), ("repeat_days", "Days Hit", 84, "center"),
    ("contract", "Contract", 170, "w")]
STK_COLS = [
    ("day", "Date", 76, "w"), ("ticker", "Ticker", 68, "w"), ("score", "Score", 58, "center"),
    ("direction", "Direction", 80, "w"), ("close", "Close", 78, "e"), ("chg", "Change", 72, "e"),
    ("volume", "Volume", 90, "e"), ("avg_vol", "20d Avg Vol", 108, "e"), ("rel", "× Avg", 66, "e"),
    ("dollar", "$ Traded", 92, "e"), ("clv", "Close in Range", 124, "e"), ("gap", "Gap", 70, "e"),
    ("since", "Since", 76, "e"), ("off_high", "Off 52w Hi", 104, "e"), ("repeat_days", "Days Hit", 84, "center")]
STAKE_COLS = [
    ("day", "Filed", 76, "w"), ("ticker", "Ticker", 68, "w"), ("score", "Score", 58, "center"),
    ("form", "Form", 64, "center"), ("subject", "Company", 220, "w"), ("filer", "Filed By", 260, "w"),
    ("pct", "% Owned", 92, "e"), ("shares", "Shares", 96, "e"), ("link", "SEC Filing", 320, "w")]
COLS = {"opt": OPT_COLS, "stk": STK_COLS, "stake": STAKE_COLS}
VIEWS = {"opt": [("all", "All contracts"), ("ticker", "By ticker"), ("repeat", "Repeat tickers"),
                 ("premium", "Largest premium")],
         "stk": [("all", "All days"), ("ticker", "By ticker")],
         "stake": [("all", "All filings"), ("ticker", "By company")]}
TAB_TITLES = {"opt": "Options flow", "stk": "Stock volume", "stake": "13D / 13G stakes"}
TOOLTIPS = {
    "score": "0-100. Right-click a row > 'Why this score?' for every point.",
    "ratio": "Today's volume divided by open interest at the start of the day. 'New' = no open interest before.",
    "next_oi": "Change in open interest the next trading day. A rise close to the volume means new positions; "
               "no rise means the trades were closed the same day or were closing trades.",
    "lean": "Where the last trade printed: at the Ask (buyer paid up), the Bid (seller), or Mid. A weak hint only: "
            "free data shows the day's total, not each trade.",
    "premium": "Volume × last price × 100. An estimate of the money spent.",
    "sentiment": "Calls at the ask / puts at the bid = Bullish. Puts at the ask / calls at the bid = Bearish.",
    "cluster": "Unusual contracts on the same ticker, same day and same direction.",
    "repeat_days": "Different days this ticker was flagged in the same direction during the period.",
    "clv": "Where the close sat in the day's range: 100% = at the high, 0% = at the low.",
    "rel": "Volume divided by the average of the previous 20 sessions.",
}


def resource_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


# ----------------------------------------------------------------------------
# SEC sign-in (only needed for 13D/13G and the all-U.S.-stocks list)
# ----------------------------------------------------------------------------
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
PLACEHOLDER_DOMAINS = {"example.com", "example.org", "example.net", "test.com", "email.com", "domain.com"}


def identity_problem(name: str, email: str) -> str:
    name = " ".join((name or "").split())
    email = (email or "").strip()
    if not name or "@" in name or len(name) < 2 or not any(ch.isalpha() for ch in name):
        return "Enter your real name (first and last name)."
    if name.lower() in {"jane doe", "john doe", "test", "name", "your name"}:
        return "Enter your own name, not an example name."
    if not EMAIL_RE.match(email):
        return "That email address doesn't look right. Example: jsmith@gmail.com"
    if email.split("@", 1)[1].lower() in PLACEHOLDER_DOMAINS:
        return "Enter your own email address, not an example address."
    return ""


def sec_user_agent(name: str, email: str) -> str:
    import unicodedata
    name = " ".join((name or "").split())
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    ascii_name = " ".join(re.sub(r"[^A-Za-z0-9 .,'-]", " ", ascii_name).split()) or "FlowScanner user"
    return f"{ascii_name} {(email or '').strip()}"


def identity_path() -> str:
    return os.path.join(E.app_data_dir(), "identity.json")


def load_identity() -> tuple[str, str]:
    try:
        with open(identity_path(), "r", encoding="utf-8") as fh:
            d = json.load(fh)
        return str(d.get("name", "")), str(d.get("email", ""))
    except Exception:
        return "", ""


def save_identity(name: str, email: str) -> None:
    try:
        with open(identity_path(), "w", encoding="utf-8") as fh:
            json.dump({"name": " ".join(name.split()), "email": email.strip()}, fh, indent=2)
    except Exception:
        pass


def dark_titlebar(win, dark: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception:
        pass


def ask_sec_identity(parent, T: dict) -> str | None:
    import tkinter as tk
    win = tk.Toplevel(parent)
    win.title(f"{APP_NAME} - SEC sign-in")
    win.configure(bg=T["bg"])
    win.resizable(False, False)
    fam = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
    font, bold = (fam, 10), (fam, 10, "bold")
    result = {"ua": None}
    head = tk.Frame(win, bg=T["header"])
    head.pack(fill="x")
    tk.Label(head, text="Your name and email for SEC", font=(fam, 14, "bold"), bg=T["header"], fg=T["header_fg"],
             anchor="w", padx=22, pady=12).pack(fill="x")
    body = tk.Frame(win, bg=T["bg"], padx=22, pady=16)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    tk.Label(body, text=("13D/13G filings and the all-stocks list come from SEC EDGAR, which requires programs "
                         "to identify the person using them. Your name and email are sent only to sec.gov and "
                         "remembered only on this computer. Options and stock volume don't need this."),
             wraplength=460, justify="left", bg=T["bg"], fg=T["muted"], font=font
             ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
    n0, e0 = load_identity()
    name_v, email_v, err_v = tk.StringVar(value=n0), tk.StringVar(value=e0), tk.StringVar()
    for row, label, var in ((1, "Full name", name_v), (2, "Email", email_v)):
        tk.Label(body, text=label, bg=T["bg"], fg=T["fg"], font=bold).grid(row=row, column=0, sticky="w",
                                                                         padx=(0, 12), pady=5)
        tk.Entry(body, textvariable=var, width=38, font=font, bg=T["entry"], fg=T["fg"], insertbackground=T["fg"],
                 relief="flat", highlightthickness=1, highlightbackground=T["border"],
                 highlightcolor=T["accent"]).grid(row=row, column=1, sticky="we", pady=5, ipady=5)
    tk.Label(body, textvariable=err_v, bg=T["bg"], fg=T["bad"], font=font, anchor="w", wraplength=460
             ).grid(row=3, column=0, columnspan=2, sticky="we", pady=(6, 0))
    btns = tk.Frame(body, bg=T["bg"])
    btns.grid(row=4, column=0, columnspan=2, sticky="e", pady=(12, 0))

    def ok(*_):
        problem = identity_problem(name_v.get(), email_v.get())
        if problem:
            err_v.set(problem)
            return
        save_identity(name_v.get(), email_v.get())
        result["ua"] = sec_user_agent(name_v.get(), email_v.get())
        win.destroy()

    for text, cmd, primary in (("Cancel", win.destroy, False), ("Continue", ok, True)):
        tk.Button(btns, text=text, command=cmd, font=bold, bg=T["accent"] if primary else T["panel"],
                  fg=T["accent_fg"] if primary else T["fg"], relief="flat", bd=0, padx=18, pady=6,
                  activebackground=T["accent_hover"] if primary else T["border"], cursor="hand2"
                  ).pack(side="left", padx=(8, 0))
    win.bind("<Return>", ok)
    win.bind("<Escape>", lambda e: win.destroy())
    win.transient(parent)
    dark_titlebar(win, T["dark"])
    win.update_idletasks()
    win.geometry(f"+{parent.winfo_rootx() + 120}+{parent.winfo_rooty() + 120}")
    try:
        win.grab_set()
    except Exception:
        pass
    win.focus_force()
    win.wait_window()
    return result["ua"]


# ----------------------------------------------------------------------------
# Display formatting
# ----------------------------------------------------------------------------
def cell(kind: str, key: str, r: dict) -> str:
    v = r.get(key)
    if key == "day":
        return E.short_date(v) if v else ""
    if key == "score":
        return "" if v is None else str(v)
    if kind == "opt":
        if key == "cp":
            return "Call" if v == "C" else "Put"
        if key == "expiry":
            return E.short_date(v)
        if key == "strike":
            return f"{v:,.2f}".rstrip("0").rstrip(".")
        if key in ("volume", "oi"):
            return f"{v:,}"
        if key == "ratio":
            return E.fmt_ratio(r)
        if key == "next_oi":
            return "" if v is None else f"{v - r['oi']:+,}"
        if key in ("price", "under"):
            return "" if v is None else f"{v:,.2f}"
        if key == "premium":
            return E.fmt_compact(v)
        if key == "otm":
            return "" if v is None else f"{v:+.1f}%"
        if key == "iv":
            return "" if not v else f"{v * 100:.0f}%"
        if key in ("cluster", "repeat_days"):
            return "" if not v or v <= 1 else str(v)
    if kind == "stk":
        if key == "close":
            return f"{v:,.2f}"
        if key in ("chg", "gap", "since", "off_high"):
            return E.fmt_pct(v)
        if key in ("volume", "avg_vol"):
            return E.fmt_count(v)
        if key == "rel":
            return f"{v:.1f}×"
        if key == "dollar":
            return E.fmt_compact(v)
        if key == "clv":
            return f"{v * 100:.0f}%"
        if key == "repeat_days":
            return "" if not v or v <= 1 else str(v)
    if kind == "stake":
        if key == "pct":
            return "" if v is None else f"{v:g}%"
        if key == "shares":
            return "" if v is None else f"{v:,.0f}"
    return "" if v is None else str(v)


def sort_value(kind: str, key: str, r: dict):
    v = r.get(key)
    if kind == "opt" and key == "ratio":
        return float("inf") if not r.get("oi") else r["volume"] / r["oi"]
    if kind == "opt" and key == "next_oi":
        return -1e18 if v is None else v - r["oi"]
    if isinstance(v, (int, float)):
        return v
    if v is None:
        return -1e18
    return str(v).lower()


def row_tags(kind: str, r: dict) -> tuple:
    s = r.get("score") or 0
    if kind == "opt":
        if r["sentiment"] == "Bullish":
            return ("hot",) if s >= 80 else ("buy",)
        if r["sentiment"] == "Bearish":
            return ("hotsell",) if s >= 80 else ("sell",)
        return ("dim",)
    if kind == "stk":
        if r["direction"] == "Buying":
            return ("hot",) if s >= 75 else ("buy",)
        if r["direction"] == "Selling":
            return ("sell",)
        return ()
    if r.get("form") == "13D":
        return ("hot",) if s >= 70 else ("buy",)
    if r.get("form") == "13G/A":
        return ("dim",)
    return ()


def search_text(kind: str, r: dict) -> str:
    if kind == "stake":
        return f"{r.get('ticker', '')} {r.get('subject', '')} {r.get('filer', '')} {r.get('form', '')}".lower()
    return f"{r.get('ticker', '')} {r.get('contract', '')} {r.get('sentiment', '')} {r.get('direction', '')}".lower()


# ----------------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------------
def run_gui() -> None:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import filedialog, messagebox, simpledialog, ttk

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FlowScanner.UnusualFlow")
        except Exception:
            pass

    class App:
        def __init__(self, root: tk.Tk):
            self.root = root
            self.st = E.load_settings()
            self.store = E.Store()
            self.q: queue.Queue = queue.Queue()
            self.cancel: threading.Event | None = None
            self.worker: threading.Thread | None = None
            self.session_ua = ""
            self.data = {"opt": [], "stk": [], "stake": []}
            self.shown = {"opt": [], "stk": [], "stake": []}
            self.iid_row: dict = {"opt": {}, "stk": {}, "stake": {}}
            self.sort = {"opt": ("score", True), "stk": ("score", True), "stake": ("score", True)}
            self.info: dict = {}
            root.title(APP_NAME)
            root.geometry("1480x900")
            root.minsize(1100, 680)
            if sys.platform == "win32":
                try:
                    root.state("zoomed")
                except tk.TclError:
                    pass
            try:
                ico = resource_path(os.path.join("assets", "app.ico"))
                if sys.platform == "win32" and os.path.exists(ico):
                    root.iconbitmap(default=ico)
                else:
                    self._icon_img = tk.PhotoImage(file=resource_path(os.path.join("assets", "app.png")))
                    root.iconphoto(True, self._icon_img)
            except Exception:
                pass
            self._init_style()
            self._menu()
            self._header()
            self._controls()
            self._cards()
            self._tabs()
            self._footer()
            self.apply_theme(self.theme_name)
            root.protocol("WM_DELETE_WINDOW", self.on_close)
            root.after(100, self._poll)
            root.after(300, self.load_saved)

        # ---- style -------------------------------------------------------
        def _init_style(self):
            s = ttk.Style(self.root)
            s.theme_use("clam")
            self.style = s
            base = ("Segoe UI", 10) if sys.platform == "win32" else ("DejaVu Sans", 10)
            self.base_font = base
            for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
                try:
                    tkfont.nametofont(name).configure(family=base[0], size=base[1])
                except tk.TclError:
                    pass
            ls = tkfont.Font(family=base[0], size=base[1]).metrics("linespace")
            self.row_height = max(24, int(ls * 1.6))
            self.bold_font = tkfont.Font(family=base[0], size=base[1], weight="bold")
            self.title_font = tkfont.Font(family=base[0], size=17, weight="bold")
            self.card_value_font = tkfont.Font(family=base[0], size=16, weight="bold")
            self._menus: list = []
            self._listeners: list = []
            name = self.st.get("theme", "Light")
            self.theme_name = name if name in THEMES else "Light"
            self.T = THEMES[self.theme_name]

        def apply_theme(self, name: str):
            name = name if name in THEMES else "Light"
            self.theme_name, T, s, base = name, THEMES[name], self.style, self.base_font
            self.T = T
            self.theme_var.set(name)
            s.configure(".", background=T["bg"], foreground=T["fg"], fieldbackground=T["entry"],
                        bordercolor=T["border"], lightcolor=T["bg"], darkcolor=T["bg"], troughcolor=T["border"],
                        selectbackground=T["select"], selectforeground=T["select_fg"], insertcolor=T["fg"],
                        focuscolor=T["accent"], font=base)
            s.map(".", foreground=[("disabled", T["muted"])])
            for st_ in ("TFrame", "TLabel"):
                s.configure(st_, background=T["bg"], foreground=T["fg"])
            s.configure("Hint.TLabel", background=T["bg"], foreground=T["muted"], font=(base[0], 9))
            s.configure("TLabelframe", background=T["bg"], bordercolor=T["border"], lightcolor=T["bg"],
                        darkcolor=T["bg"])
            s.configure("TLabelframe.Label", background=T["bg"], foreground=T["accent"], font=(base[0], 10, "bold"))
            s.configure("TButton", background=T["panel"], foreground=T["fg"], bordercolor=T["border"],
                        lightcolor=T["panel"], darkcolor=T["panel"], padding=(10, 4))
            s.map("TButton", background=[("disabled", T["bg"]), ("pressed", T["select"]), ("active", T["heading"])],
                  foreground=[("disabled", T["muted"])])
            s.configure("Accent.TButton", background=T["accent"], foreground=T["accent_fg"], bordercolor=T["accent"],
                        lightcolor=T["accent"], darkcolor=T["accent"], font=(base[0], 10, "bold"), padding=(18, 6))
            s.map("Accent.TButton", background=[("disabled", T["border"]), ("pressed", T["accent_hover"]),
                                                ("active", T["accent_hover"])], foreground=[("disabled", T["muted"])])
            for st_ in ("Header.TButton", "Header.TMenubutton"):
                s.configure(st_, background=T["header_btn"], foreground=T["header_fg"], bordercolor=T["header_btn"],
                            lightcolor=T["header_btn"], darkcolor=T["header_btn"], arrowcolor=T["header_fg"],
                            padding=(12, 5), font=(base[0], 10, "bold"))
                s.map(st_, background=[("pressed", T["header_btn_hover"]), ("active", T["header_btn_hover"])])
            s.configure("HeaderAccent.TButton", background=T["accent"], foreground=T["accent_fg"],
                        bordercolor=T["accent"], lightcolor=T["accent"], darkcolor=T["accent"], padding=(12, 5),
                        font=(base[0], 10, "bold"))
            s.map("HeaderAccent.TButton", background=[("pressed", T["accent_hover"]), ("active", T["accent_hover"])])
            for st_ in ("TCheckbutton", "TRadiobutton"):
                s.configure(st_, background=T["bg"], foreground=T["fg"], indicatorbackground=T["entry"],
                            indicatorforeground=T["accent"], upperbordercolor=T["border"],
                            lowerbordercolor=T["border"])
                s.map(st_, background=[("active", T["bg"])],
                      indicatorbackground=[("pressed", T["select"]), ("selected", T["entry"])])
            s.configure("Seg.Toolbutton", background=T["panel"], foreground=T["fg"], bordercolor=T["border"],
                        lightcolor=T["panel"], darkcolor=T["panel"], padding=(12, 4), anchor="center")
            s.map("Seg.Toolbutton", background=[("selected", T["accent"]), ("active", T["heading"])],
                  foreground=[("selected", T["accent_fg"])])
            for st_ in ("TEntry", "TCombobox", "TSpinbox"):
                s.configure(st_, fieldbackground=T["entry"], foreground=T["fg"], background=T["panel"],
                            bordercolor=T["border"], lightcolor=T["entry"], darkcolor=T["entry"], arrowcolor=T["fg"],
                            insertcolor=T["fg"])
                s.map(st_, fieldbackground=[("readonly", T["entry"]), ("disabled", T["bg"])],
                      foreground=[("disabled", T["muted"])], bordercolor=[("focus", T["accent"])])
            s.configure("TProgressbar", background=T["accent"], troughcolor=T["border"], bordercolor=T["border"],
                        lightcolor=T["accent"], darkcolor=T["accent"])
            s.configure("Treeview", background=T["tree"], fieldbackground=T["tree"], foreground=T["fg"],
                        bordercolor=T["border"], lightcolor=T["tree"], darkcolor=T["tree"], font=base,
                        rowheight=self.row_height)
            s.map("Treeview", background=[("selected", T["select"])], foreground=[("selected", T["select_fg"])])
            s.configure("Treeview.Heading", background=T["heading"], foreground=T["fg"], bordercolor=T["border"],
                        lightcolor=T["heading"], darkcolor=T["heading"], relief="flat", font=(base[0], base[1], "bold"))
            s.map("Treeview.Heading", background=[("active", T["select"])])
            s.configure("TNotebook", background=T["bg"], bordercolor=T["border"], lightcolor=T["bg"], darkcolor=T["bg"])
            s.configure("TNotebook.Tab", background=T["panel"], foreground=T["fg"], padding=(16, 6),
                        bordercolor=T["border"], lightcolor=T["panel"], darkcolor=T["panel"],
                        font=(base[0], 10, "bold"))
            s.map("TNotebook.Tab", background=[("selected", T["accent"])], foreground=[("selected", T["accent_fg"])])
            s.configure("TScrollbar", background=T["panel"], troughcolor=T["bg"], bordercolor=T["border"],
                        arrowcolor=T["fg"], lightcolor=T["panel"], darkcolor=T["panel"])
            self.root.configure(bg=T["bg"])
            for opt, key in (("background", "entry"), ("foreground", "fg"), ("selectBackground", "select"),
                             ("selectForeground", "select_fg")):
                self.root.option_add(f"*TCombobox*Listbox.{opt}", T[key])
            for m in self._menus:
                try:
                    m.configure(bg=T["panel"], fg=T["fg"], activebackground=T["select"],
                                activeforeground=T["select_fg"], selectcolor=T["accent"], relief="flat")
                except tk.TclError:
                    pass
            for kind in self.trees:
                self._tree_tags(self.trees[kind])
            self.header.configure(bg=T["header"])
            for w in self._header_widgets:
                w.configure(bg=T["header"])
                if isinstance(w, tk.Label) and w.cget("text"):
                    w.configure(fg=T["header_fg"])
            self.sub_lbl.configure(fg=T["sub"])
            for c in self._cards_w.values():
                c["frame"].configure(bg=T["card"], highlightbackground=T["border"])
                c["value"].configure(bg=T["card"], fg=T[c["color"]] if c["color"] else T["fg"])
                c["label"].configure(bg=T["card"], fg=T["muted"])
                c["detail"].configure(bg=T["card"], fg=T["muted"])
            dark_titlebar(self.root, T["dark"])
            for fn in list(self._listeners):
                try:
                    fn(T)
                except tk.TclError:
                    self._listeners.remove(fn)

        def _tree_tags(self, tree):
            T = self.T
            tree.tag_configure("buy", background=T["buy_bg"], foreground=T["buy_fg"])
            tree.tag_configure("sell", background=T["sell_bg"], foreground=T["sell_fg"])
            tree.tag_configure("hot", background=T["hot_bg"], foreground=T["hot_fg"], font=self.bold_font)
            tree.tag_configure("hotsell", background=T["hotsell_bg"], foreground=T["hotsell_fg"], font=self.bold_font)
            tree.tag_configure("dim", background=T["routine_bg"], foreground=T["routine_fg"])
            tree.tag_configure("group", background=T["group_bg"], foreground=T["group_fg"], font=self.bold_font)

        def set_theme(self, name):
            self.apply_theme(name)
            self._save()

        # ---- menu ----------------------------------------------------------
        def _menu(self):
            m = tk.Menu(self.root)
            fm, pm, vm, hm = (tk.Menu(m, tearoff=0) for _ in range(4))
            self._menus += [m, fm, pm, vm, hm]
            fm.add_command(label="Start scan", command=self.start_scan, accelerator="F5")
            fm.add_command(label="Download cloud history now", command=self.sync_now)
            fm.add_command(label="Export current tab to CSV...", command=self.export_csv, accelerator="Ctrl+E")
            fm.add_separator()
            fm.add_command(label="Cloud history source...", command=self.set_repo)
            fm.add_command(label="Phone push alerts (ntfy)...", command=self.setup_ntfy)
            fm.add_command(label="SEC name and email...", command=self.switch_user)
            fm.add_separator()
            fm.add_command(label="Open data folder", command=self.open_data_folder)
            fm.add_command(label="Clear download cache", command=self.clear_cache)
            fm.add_separator()
            fm.add_command(label="Exit", command=self.on_close)
            m.add_cascade(label="File", menu=fm)
            pm.add_command(label="★  Big bullish bets", command=lambda: self.preset("bull"))
            pm.add_command(label="▼  Big bearish bets", command=lambda: self.preset("bear"))
            pm.add_command(label="⟳  Repeat buyers (last 10 days)", command=lambda: self.preset("repeat"))
            pm.add_command(label="▲  Stock accumulation", command=lambda: self.preset("stock"))
            pm.add_command(label="◆  New activist stakes (13D)", command=lambda: self.preset("13d"))
            pm.add_separator()
            pm.add_command(label="Reset filters to defaults", command=lambda: self.preset("reset"))
            m.add_cascade(label="Presets", menu=pm)
            self.theme_var = tk.StringVar(value=self.theme_name)
            tm = tk.Menu(vm, tearoff=0)
            self._menus.append(tm)
            for name in THEMES:
                tm.add_radiobutton(label=name, value=name, variable=self.theme_var, command=lambda n=name: self.set_theme(n))
            vm.add_cascade(label="Theme", menu=tm)
            vm.add_command(label="Show / hide settings", command=self.toggle_settings, accelerator="Ctrl+H")
            m.add_cascade(label="View", menu=vm)
            hm.add_command(label="How it works", command=self.show_help)
            hm.add_command(label="Cloud scan, phone page and push alerts", command=self.show_cloud_help)
            hm.add_command(label="Project page on GitHub", command=lambda: webbrowser.open(
                f"https://github.com/{self.repo()}"))
            m.add_cascade(label="Help", menu=hm)
            self.root.config(menu=m)
            self.root.bind_all("<F5>", lambda e: self.start_scan())
            self.root.bind_all("<Control-e>", lambda e: self.export_csv())
            self.root.bind_all("<Control-h>", lambda e: self.toggle_settings())

        # ---- header ----------------------------------------------------------
        def _header(self):
            T = self.T
            self.header = tk.Frame(self.root, bg=T["header"], padx=16, pady=10)
            self.header.pack(fill="x")
            self._header_widgets = []
            try:
                img = tk.PhotoImage(file=resource_path(os.path.join("assets", "app.png")))
                self._hdr_icon = img.subsample(max(1, img.width() // 40))
                lbl = tk.Label(self.header, image=self._hdr_icon, bg=T["header"], bd=0)
                lbl.pack(side="left", padx=(0, 10))
                self._header_widgets.append(lbl)
            except Exception:
                pass
            box = tk.Frame(self.header, bg=T["header"])
            box.pack(side="left")
            t = tk.Label(box, text="Unusual Flow Scanner", font=self.title_font, bg=T["header"], fg=T["header_fg"])
            t.pack(anchor="w")
            self.sub_lbl = tk.Label(box, text="Unusually large option and stock buying, from free data",
                                    font=(self.base_font[0], 9), bg=T["header"])
            self.sub_lbl.pack(anchor="w")
            right = tk.Frame(self.header, bg=T["header"])
            right.pack(side="right")
            self._header_widgets += [box, t, right, self.sub_lbl]
            tm = tk.Menu(self.root, tearoff=0)
            self._menus.append(tm)
            for name in THEMES:
                tm.add_radiobutton(label=name, value=name, variable=self.theme_var, command=lambda n=name: self.set_theme(n))
            ttk.Menubutton(right, text="◐  Theme", style="Header.TMenubutton", menu=tm).pack(side="right", padx=(6, 0))
            ttk.Button(right, text="Export CSV", style="Header.TButton", command=self.export_csv).pack(side="right", padx=(6, 0))
            ttk.Button(right, text="◆  13D stakes", style="Header.TButton", command=lambda: self.preset("13d")).pack(side="right", padx=(6, 0))
            ttk.Button(right, text="▲  Accumulation", style="Header.TButton", command=lambda: self.preset("stock")).pack(side="right", padx=(6, 0))
            ttk.Button(right, text="⟳  Repeat buyers", style="Header.TButton", command=lambda: self.preset("repeat")).pack(side="right", padx=(6, 0))
            ttk.Button(right, text="▼  Bearish bets", style="Header.TButton", command=lambda: self.preset("bear")).pack(side="right", padx=(6, 0))
            ttk.Button(right, text="★  Bullish bets", style="HeaderAccent.TButton", command=lambda: self.preset("bull")).pack(side="right", padx=(6, 0))

        # ---- settings ----------------------------------------------------------
        def _controls(self):
            st = self.st
            outer = ttk.Frame(self.root, padding=(14, 6, 14, 2))
            outer.pack(fill="x")
            self.settings_frame = ttk.Frame(outer)
            self.settings_frame.pack(fill="x")
            top = ttk.Frame(self.settings_frame)
            top.pack(fill="x")

            f = ttk.LabelFrame(top, text="What to scan", padding=(10, 6))
            f.pack(side="left", fill="y", padx=(0, 10))
            self.do_opt = tk.BooleanVar(value=st.get("do_opt", True))
            self.do_stk = tk.BooleanVar(value=st.get("do_stk", True))
            self.do_stake = tk.BooleanVar(value=st.get("do_stake", False))
            ttk.Checkbutton(f, text="Options flow", variable=self.do_opt).grid(row=0, column=0, sticky="w")
            ttk.Checkbutton(f, text="Stock volume", variable=self.do_stk).grid(row=1, column=0, sticky="w")
            ttk.Checkbutton(f, text="13D / 13G stakes (SEC)", variable=self.do_stake).grid(row=2, column=0, sticky="w")
            self.live_var = tk.BooleanVar(value=st.get("live", True))
            self.sync_var = tk.BooleanVar(value=st.get("sync", True))
            ttk.Checkbutton(f, text="Fetch today's option chains", variable=self.live_var).grid(row=0, column=1, sticky="w", padx=(14, 0))
            ttk.Checkbutton(f, text="Download cloud history", variable=self.sync_var).grid(row=1, column=1, sticky="w", padx=(14, 0))

            f = ttk.LabelFrame(top, text="Period and tickers", padding=(10, 6))
            f.pack(side="left", fill="both", expand=True, padx=(0, 10))
            f.columnconfigure(1, weight=1)
            ttk.Label(f, text="Look back").grid(row=0, column=0, sticky="w")
            self.lookback_var = tk.StringVar(value=st.get("lookback", "Last 5 days"))
            lb = ttk.Frame(f)
            lb.grid(row=0, column=1, sticky="w", padx=(8, 0))
            ttk.Combobox(lb, textvariable=self.lookback_var, values=list(LOOKBACK), state="readonly", width=14
                         ).pack(side="left")
            ttk.Label(lb, text="trading days, ending today", style="Hint.TLabel").pack(side="left", padx=(8, 0))
            ttk.Label(f, text="Tickers").grid(row=1, column=0, sticky="w", pady=(4, 0))
            self.universe_var = tk.StringVar(value=st.get("universe", "default"))
            ucb = ttk.Combobox(f, values=list(UNIVERSE.values()), state="readonly", width=52)
            ucb.set(UNIVERSE.get(self.universe_var.get(), UNIVERSE["default"]))
            ucb.bind("<<ComboboxSelected>>", lambda e: self.universe_var.set(
                next(k for k, v in UNIVERSE.items() if v == ucb.get())))
            ucb.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(4, 0))
            ttk.Label(f, text="Watchlist").grid(row=2, column=0, sticky="w", pady=(4, 0))
            self.watch_var = tk.StringVar(value=st.get("watchlist", ""))
            ttk.Entry(f, textvariable=self.watch_var).grid(row=2, column=1, sticky="we", padx=(8, 0), pady=(4, 0))
            ttk.Label(f, text="e.g. PLTR, SOFI, $RKLB (added to the default list)", style="Hint.TLabel"
                      ).grid(row=3, column=1, sticky="w", padx=(8, 0))

            btns = ttk.Frame(top)
            btns.pack(side="right", fill="y")
            self.start_btn = ttk.Button(btns, text="▶  Start Scan", style="Accent.TButton", command=self.start_scan)
            self.start_btn.pack(fill="x", pady=(8, 6))
            self.cancel_btn = ttk.Button(btns, text="Cancel", command=self.cancel_scan, state="disabled")
            self.cancel_btn.pack(fill="x")

            # instant filters
            fl = ttk.Frame(self.settings_frame)
            fl.pack(fill="x", pady=(6, 0))
            f = ttk.LabelFrame(fl, text="Options filters (apply instantly)", padding=(10, 6))
            f.pack(side="left", fill="both", expand=True, padx=(0, 10))
            self.f_prem = tk.StringVar(value=st.get("f_prem", "$250K"))
            self.f_vol = tk.StringVar(value=st.get("f_vol", "500"))
            self.f_ratio = tk.StringVar(value=st.get("f_ratio", "2"))
            self.f_dte = tk.StringVar(value=st.get("f_dte", "0"))
            self.f_side = tk.StringVar(value=st.get("f_side", "Everything"))
            self.f_score = tk.StringVar(value=st.get("f_score", "60"))
            self.f_index = tk.BooleanVar(value=st.get("f_index", True))
            self.f_ask = tk.BooleanVar(value=st.get("f_ask", False))
            col = 0
            for label, var, vals, w in (("Min premium", self.f_prem, list(PREMIUMS), 7),
                                        ("Min contracts", self.f_vol, ["100", "250", "500", "1000", "2500", "5000"], 6),
                                        ("Min vol/OI", self.f_ratio, ["0", "1", "2", "3", "5", "10"], 4),
                                        ("Max days to exp.", self.f_dte, ["0", "7", "14", "30", "60", "90", "180"], 4),
                                        ("Show", self.f_side, list(SIDES), 10),
                                        ("Min score", self.f_score, ["0", "40", "50", "60", "70", "80", "90"], 4)):
                ttk.Label(f, text=label).grid(row=0, column=col, sticky="w", padx=(0 if col == 0 else 10, 4))
                cb = ttk.Combobox(f, textvariable=var, values=vals, width=w)
                cb.grid(row=0, column=col + 1, sticky="w")
                cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
                cb.bind("<Return>", lambda e: self.refresh())
                cb.bind("<FocusOut>", lambda e: self.refresh())
                col += 2
            ttk.Checkbutton(f, text="Hide index ETFs (SPY, QQQ, IWM...)", variable=self.f_index, command=self.refresh
                            ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 0))
            ttk.Checkbutton(f, text="Last trade at the ask only", variable=self.f_ask, command=self.refresh
                            ).grid(row=1, column=4, columnspan=4, sticky="w", pady=(4, 0), padx=(10, 0))
            ttk.Label(f, text="0 days = any expiry", style="Hint.TLabel").grid(row=1, column=8, columnspan=4, sticky="w",
                                                                                 padx=(10, 0), pady=(4, 0))

            f = ttk.LabelFrame(fl, text="Stock & stake filters", padding=(10, 6))
            f.pack(side="left", fill="y")
            self.f_rel = tk.StringVar(value=st.get("f_rel", "3"))
            self.f_dollar = tk.StringVar(value=st.get("f_dollar", "$20M"))
            self.f_buying = tk.BooleanVar(value=st.get("f_buying", False))
            self.f_13g = tk.BooleanVar(value=st.get("f_13g", True))
            self.f_13ga = tk.BooleanVar(value=st.get("f_13ga", False))
            ttk.Label(f, text="Min × avg volume").grid(row=0, column=0, sticky="w")
            for col, (var, vals, w) in enumerate(((self.f_rel, ["2", "3", "4", "5", "8", "10"], 4),
                                                  (self.f_dollar, list(DOLLARS), 6))):
                cb = ttk.Combobox(f, textvariable=var, values=vals, width=w)
                cb.grid(row=0, column=1 + col * 2, sticky="w", padx=(4, 0))
                cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
                cb.bind("<Return>", lambda e: self.refresh())
            ttk.Label(f, text="Min $ traded").grid(row=0, column=2, sticky="w", padx=(10, 0))
            ttk.Checkbutton(f, text="Buying days only", variable=self.f_buying, command=self.refresh
                            ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
            ttk.Checkbutton(f, text="Include new 13G", variable=self.f_13g, command=self.refresh
                            ).grid(row=1, column=2, columnspan=2, sticky="w", pady=(4, 0), padx=(10, 0))
            ttk.Checkbutton(f, text="Include 13G amendments", variable=self.f_13ga
                            ).grid(row=2, column=2, columnspan=2, sticky="w", padx=(10, 0))

            bar = ttk.Frame(outer)
            bar.pack(fill="x", pady=(4, 0))
            self.toggle_btn = ttk.Button(bar, text="▲ Hide settings", command=self.toggle_settings)
            self.toggle_btn.pack(side="left")
            self.status_hint = ttk.Label(bar, text="", style="Hint.TLabel")
            self.status_hint.pack(side="left", padx=(12, 0))

        def toggle_settings(self):
            if self.settings_frame.winfo_ismapped():
                self.settings_frame.pack_forget()
                self.toggle_btn.configure(text="▼ Show settings")
            else:
                self.settings_frame.pack(fill="x", before=self.toggle_btn.master)
                self.toggle_btn.configure(text="▲ Hide settings")

        # ---- summary cards -------------------------------------------------------
        def _cards(self):
            row = ttk.Frame(self.root, padding=(14, 8, 14, 4))
            row.pack(fill="x")
            self._cards_w = {}
            for key, label, color in (("n_opt", "Unusual contracts", None), ("bull", "Bullish premium", "good"),
                                      ("bear", "Bearish premium", "bad"), ("top", "Top option score", None),
                                      ("n_stk", "Heavy-volume days", None), ("n_13d", "New 13D filings", None)):
                fr = tk.Frame(row, highlightthickness=1, padx=14, pady=8)
                fr.pack(side="left", fill="x", expand=True, padx=(0, 8))
                lab = tk.Label(fr, text=label.upper(), font=(self.base_font[0], 8, "bold"), anchor="w")
                lab.pack(fill="x")
                val = tk.Label(fr, text="–", font=self.card_value_font, anchor="w")
                val.pack(fill="x")
                det = tk.Label(fr, text="", font=(self.base_font[0], 9), anchor="w")
                det.pack(fill="x")
                self._cards_w[key] = {"frame": fr, "label": lab, "value": val, "detail": det, "color": color}

        def set_card(self, key, value, detail=""):
            c = self._cards_w[key]
            c["value"].configure(text=value)
            c["detail"].configure(text=detail)

        # ---- tabs + tables -----------------------------------------------------
        def _tabs(self):
            self.nb = ttk.Notebook(self.root)
            self.nb.pack(fill="both", expand=True, padx=14, pady=(4, 0))
            self.trees, self.view_vars, self.search_vars, self.tab_frames = {}, {}, {}, {}
            for kind in ("opt", "stk", "stake"):
                page = ttk.Frame(self.nb, padding=(0, 6, 0, 0))
                self.nb.add(page, text=TAB_TITLES[kind])
                self.tab_frames[kind] = page
                bar = ttk.Frame(page)
                bar.pack(fill="x", pady=(0, 6))
                vv = tk.StringVar(value=self.st.get(f"view_{kind}", "all"))
                self.view_vars[kind] = vv
                for key, label in VIEWS[kind]:
                    ttk.Radiobutton(bar, text=label, value=key, variable=vv, style="Seg.Toolbutton",
                                    command=lambda k=kind: self.render(k)).pack(side="left")
                sv = tk.StringVar()
                self.search_vars[kind] = sv
                ent = ttk.Entry(bar, textvariable=sv, width=26)
                ent.pack(side="right")
                ttk.Label(bar, text="Search").pack(side="right", padx=(0, 6))
                sv.trace_add("write", lambda *a, k=kind: self._search_later(k))
                ttk.Button(bar, text="Collapse all", command=lambda k=kind: self.expand_all(k, False)).pack(side="right", padx=(0, 12))
                ttk.Button(bar, text="Expand all", command=lambda k=kind: self.expand_all(k, True)).pack(side="right", padx=(0, 4))
                holder = ttk.Frame(page)
                holder.pack(fill="both", expand=True)
                cols = [c[0] for c in COLS[kind]]
                tree = ttk.Treeview(holder, columns=cols, show="headings", selectmode="extended")
                tree.column("#0", width=340, stretch=False)
                tree.heading("#0", text="Group")
                for key, head, w, anchor in COLS[kind]:
                    tree.heading(key, text=head, command=lambda k=kind, c=key: self.sort_by(k, c))
                    tree.column(key, width=w, anchor=anchor, stretch=key in ("contract", "filer", "link", "subject"))
                ys = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
                xs = ttk.Scrollbar(holder, orient="horizontal", command=tree.xview)
                tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
                tree.grid(row=0, column=0, sticky="nsew")
                ys.grid(row=0, column=1, sticky="ns")
                xs.grid(row=1, column=0, sticky="ew")
                holder.rowconfigure(0, weight=1)
                holder.columnconfigure(0, weight=1)
                tree.bind("<Double-1>", lambda e, k=kind: self.open_row(k))
                tree.bind("<Button-3>", lambda e, k=kind: self.context_menu(k, e))
                tree.bind("<Button-2>", lambda e, k=kind: self.context_menu(k, e))
                tree.bind("<Motion>", lambda e, k=kind: self._heading_tip(k, e))
                tree.bind("<Leave>", lambda e: self._hide_tip())
                self.trees[kind] = tree
            self.nb.select(self.tab_frames[self.st.get("tab", "opt")] if self.st.get("tab") in self.tab_frames else 0)
            self._search_jobs = {}
            self._tip = None

        def _search_later(self, kind):
            job = self._search_jobs.get(kind)
            if job:
                self.root.after_cancel(job)
            self._search_jobs[kind] = self.root.after(200, lambda: self.render(kind))

        def _heading_tip(self, kind, e):
            tree = self.trees[kind]
            if tree.identify_region(e.x, e.y) != "heading":
                self._hide_tip()
                return
            col = tree.identify_column(e.x)
            try:
                key = tree.column(col, "id")
            except tk.TclError:
                return
            text = TOOLTIPS.get(key)
            if not text:
                self._hide_tip()
                return
            if self._tip and self._tip[0] == (kind, key):
                return
            self._hide_tip()
            tw = tk.Toplevel(self.root)
            tw.wm_overrideredirect(True)
            tk.Label(tw, text=text, wraplength=340, justify="left", bg=self.T["panel"], fg=self.T["fg"],
                     relief="solid", bd=1, padx=8, pady=6, font=(self.base_font[0], 9)).pack()
            tw.geometry(f"+{e.x_root + 12}+{e.y_root + 18}")
            self._tip = ((kind, key), tw)

        def _hide_tip(self):
            if self._tip:
                try:
                    self._tip[1].destroy()
                except tk.TclError:
                    pass
                self._tip = None

        def _footer(self):
            f = ttk.Frame(self.root, padding=(14, 6, 14, 8))
            f.pack(fill="x")
            self.progress = ttk.Progressbar(f, mode="determinate", length=260)
            self.progress.pack(side="left")
            self.status_var = tk.StringVar(value="Ready. Click Start Scan (F5).")
            ttk.Label(f, textvariable=self.status_var).pack(side="left", padx=(12, 0))
            ttk.Label(f, text=f"v{APP_VERSION} · Research tool, not investment advice", style="Hint.TLabel"
                      ).pack(side="right")

        # ---- helpers --------------------------------------------------------------
        def repo(self) -> str:
            return self.st.get("repo") or E.DATA_REPO

        def _num(self, var, default, mapping=None):
            raw = var.get().strip()
            if mapping and raw in mapping:
                return mapping[raw]
            raw = raw.replace("$", "").replace(",", "").upper()
            mult = 1
            if raw.endswith("K"):
                mult, raw = 1e3, raw[:-1]
            elif raw.endswith("M"):
                mult, raw = 1e6, raw[:-1]
            try:
                return float(raw) * mult
            except ValueError:
                return default

        def tickers(self) -> list[str]:
            watch = E.parse_tickers(self.watch_var.get())
            if self.universe_var.get() == "watch":
                return watch
            return E.DEFAULT_TICKERS + [t for t in watch if t not in E.DEFAULT_TICKERS]

        def _save(self):
            st = self.st
            st.update({"theme": self.theme_name, "do_opt": self.do_opt.get(), "do_stk": self.do_stk.get(),
                       "do_stake": self.do_stake.get(), "live": self.live_var.get(), "sync": self.sync_var.get(),
                       "lookback": self.lookback_var.get(), "universe": self.universe_var.get(),
                       "watchlist": self.watch_var.get(), "f_prem": self.f_prem.get(), "f_vol": self.f_vol.get(),
                       "f_ratio": self.f_ratio.get(), "f_dte": self.f_dte.get(), "f_side": self.f_side.get(),
                       "f_score": self.f_score.get(), "f_index": self.f_index.get(), "f_ask": self.f_ask.get(),
                       "f_rel": self.f_rel.get(), "f_dollar": self.f_dollar.get(), "f_buying": self.f_buying.get(),
                       "f_13g": self.f_13g.get(), "f_13ga": self.f_13ga.get()})
            for kind in self.view_vars:
                st[f"view_{kind}"] = self.view_vars[kind].get()
            try:
                st["tab"] = ["opt", "stk", "stake"][self.nb.index(self.nb.select())]
            except Exception:
                pass
            E.save_settings(st)

        # ---- presets -----------------------------------------------------------------
        def preset(self, which):
            vals = {"f_prem": "$250K", "f_vol": "500", "f_ratio": "2", "f_dte": "0", "f_side": "Everything",
                    "f_score": "60", "f_index": True, "f_ask": False}
            tab, view = "opt", "all"
            if which == "bull":
                vals.update(f_prem="$500K", f_side="Bullish", f_score="70", f_dte="60", f_ratio="3")
            elif which == "bear":
                vals.update(f_prem="$500K", f_side="Bearish", f_score="70", f_dte="60", f_ratio="3")
            elif which == "repeat":
                vals.update(f_prem="$250K", f_score="60")
                view = "repeat"
                self.lookback_var.set("Last 10 days")
                self.do_opt.set(True)
            elif which == "stock":
                tab = "stk"
                self.f_rel.set("3")
                self.f_dollar.set("$20M")
                self.f_buying.set(True)
                self.do_stk.set(True)
            elif which == "13d":
                tab = "stake"
                self.f_13g.set(False)
                self.f_13ga.set(False)
                self.do_stake.set(True)
                if LOOKBACK.get(self.lookback_var.get(), 5) < 10:
                    self.lookback_var.set("Last 20 days")
            for k, v in vals.items():
                getattr(self, k).set(v)
            self.view_vars[tab].set(view)
            self.nb.select(self.tab_frames[tab])
            self.refresh()
            if not self.data[tab] and not self._busy():
                self.status_var.set("Preset applied. Click Start Scan (F5) to fetch data.")

        # ---- scanning --------------------------------------------------------------------
        def _busy(self):
            return self.worker is not None and self.worker.is_alive()

        def load_saved(self):
            """Show saved option history right away (no network)."""
            days = LOOKBACK.get(self.lookback_var.get(), 5)
            tick = set(self.tickers()) if self.universe_var.get() == "watch" else None
            rows = E.finalize_options(E.option_history(self.store, days, None, tick))
            if rows:
                self.data["opt"] = rows
                have = sorted({r["day"] for r in rows})
                self.status_var.set(f"Saved option history: {E.short_date(have[0])} to {E.short_date(have[-1])}. "
                                    "Click Start Scan to update.")
                self.refresh()

        def start_scan(self):
            if self._busy():
                return
            if not (self.do_opt.get() or self.do_stk.get() or self.do_stake.get()):
                messagebox.showinfo(APP_NAME, "Tick at least one thing to scan.", parent=self.root)
                return
            tickers = self.tickers()
            if not tickers and (self.do_opt.get() or (self.do_stk.get() and self.universe_var.get() != "all")):
                messagebox.showinfo(APP_NAME, "Your watchlist is empty. Add tickers or use the default list.",
                                    parent=self.root)
                return
            need_sec = self.do_stake.get() or (self.do_stk.get() and self.universe_var.get() == "all")
            if need_sec and not self.session_ua:
                ua = ask_sec_identity(self.root, self.T)
                if not ua:
                    return
                self.session_ua = ua
            self._save()
            params = {
                "opt": self.do_opt.get(), "stk": self.do_stk.get(), "stake": self.do_stake.get(),
                "live": self.live_var.get(), "sync": self.sync_var.get(), "days": LOOKBACK.get(self.lookback_var.get(), 5),
                "tickers": tickers, "universe": self.universe_var.get(), "ua": self.session_ua, "repo": self.repo(),
                "forms": {"13D", "13D/A"} | ({"13G"} if self.f_13g.get() else set()) | (
                    {"13G", "13G/A"} if self.f_13ga.get() else set()),
            }
            self.cancel = threading.Event()
            self.info = {}
            self.start_btn.configure(state="disabled")
            self.cancel_btn.configure(state="normal")
            self.progress.configure(value=0, maximum=100)
            self.started = time.time()
            self.worker = threading.Thread(target=self._work, args=(params, self.cancel), daemon=True)
            self.worker.start()

        def cancel_scan(self):
            if self.cancel:
                self.cancel.set()
                self.status_var.set("Cancelling...")

        def _work(self, p, cancel):
            post = self.q.put
            log = lambda m: post(("status", m))   # noqa: E731
            store = self.store
            try:
                today = E.now_eastern().date()
                start = E.weekdays_back(today, p["days"])
                if p["opt"]:
                    if p["sync"]:
                        post(("status", "Downloading cloud option history from GitHub..."))
                        try:
                            E.sync_history(E.Http(E.BROWSER_UA, cancel, rps=6), store, p["repo"],
                                           (start - dt.timedelta(days=p["days"] * 2 + 7)).isoformat(),
                                           today.isoformat(), log)
                        except E.Cancelled:
                            raise
                        except Exception as exc:
                            post(("status", f"Cloud history unavailable ({exc.__class__.__name__}); continuing."))
                    end = None
                    stats = None
                    if p["live"] and p["tickers"]:
                        def prog(done, total, t):
                            post(("progress", (done, total, f"Options {done}/{total}: {t}")))
                        try:
                            _, stats = E.live_option_scan(p["tickers"], store, cancel, log, prog)
                            end = stats["session"] or None
                        except E.SourceUnavailable as exc:
                            post(("paused", str(exc)))
                    tick = set(p["tickers"]) if p["universe"] == "watch" else None
                    rows = E.finalize_options(E.option_history(store, p["days"], end, tick))
                    post(("opt", (rows, stats)))
                if p["stk"]:
                    tickers = p["tickers"]
                    if p["universe"] == "all":
                        post(("status", "Loading the list of U.S. stocks from SEC..."))
                        tickers = E.all_us_tickers(E.Http(p["ua"], cancel, rps=E.SEC_RPS), store)
                        tickers += [t for t in p["tickers"] if t not in tickers]

                    def prog(done, total, t):
                        post(("progress", (done, total, f"Stocks {done}/{total}: {t}")))
                    rows, stats = E.stock_scan(tickers, start.isoformat(), today.isoformat(), store, cancel,
                                               SCAN_MIN_REL, SCAN_MIN_DOLLAR, log=log, progress=prog)
                    post(("stk", (rows, stats)))
                if p["stake"]:
                    def prog(done, total, t):
                        post(("progress", (done, total, f"SEC filings {done}/{total}")))
                    post(("status", "Reading SEC daily indexes..."))
                    rows, stats = E.stake_scan(start, today, p["ua"], store, p["forms"], cancel=cancel, log=log,
                                               progress=prog)
                    post(("stake", (rows, stats)))
                post(("done", None))
            except E.Cancelled:
                post(("cancelled", None))
            except E.AccessDenied as exc:
                post(("error", str(exc)))
            except Exception as exc:
                traceback.print_exc()
                post(("error", f"{exc.__class__.__name__}: {exc}"))

        def _poll(self):
            try:
                while True:
                    kind, payload = self.q.get_nowait()
                    if kind == "status":
                        self.status_var.set(payload)
                    elif kind == "progress":
                        done, total, label = payload
                        self.progress.configure(maximum=max(1, total), value=done)
                        self.status_var.set(label)
                    elif kind == "paused":
                        self.info["paused"] = "Options: live data paused (see the message)."
                        if not getattr(self, "_paused_shown", False):
                            self._paused_shown = True
                            messagebox.showinfo(APP_NAME, payload, parent=self.root)
                    elif kind in ("opt", "stk", "stake"):
                        rows, stats = payload
                        self.data[kind] = rows
                        self._note_stats(kind, rows, stats)
                        self.render(kind)
                        self._update_cards()
                    elif kind in ("done", "cancelled", "error"):
                        self.start_btn.configure(state="normal")
                        self.cancel_btn.configure(state="disabled")
                        self.progress.configure(value=0)
                        secs = time.time() - getattr(self, "started", time.time())
                        if kind == "done":
                            self.status_var.set(f"Done in {secs:.0f}s. " + " ".join(self.info.values()))
                        elif kind == "cancelled":
                            self.status_var.set("Scan cancelled. Results so far are shown.")
                        else:
                            self.status_var.set("Scan stopped: " + payload)
                            messagebox.showerror(APP_NAME, payload, parent=self.root)
            except queue.Empty:
                pass
            self.root.after(100, self._poll)

        def _note_stats(self, kind, rows, stats):
            if kind == "opt":
                have = sorted({r["day"] for r in rows})
                span = (f"{E.short_date(have[0])} to {E.short_date(have[-1])}" if len(have) > 1 else
                        E.short_date(have[0])) if have else "no saved days"
                live = ""
                if stats:
                    live = f" Live: {stats['ok']} of {stats['tickers']} chains, session {E.short_date(stats['session'])}."
                    if stats.get("missing") and len(stats["missing"]) <= 6:
                        live += " Not found: " + ", ".join(stats["missing"]) + "."
                want = LOOKBACK.get(self.lookback_var.get(), 5)
                short = f" Only {len(have)} of {want} days saved so far." if len(have) < want else ""
                self.info[kind] = (f"Options: {span} ({len(have)} days).{live}{short}" if have or stats else
                                   "Options: no saved history.")
                self.status_hint.configure(text=self.info[kind])
            elif kind == "stk" and stats:
                self.info[kind] = f"Stocks: {stats['ok']} of {stats['tickers']} tickers had prices."
            elif kind == "stake" and stats:
                self.info[kind] = f"SEC: {stats['filings']} filings read."

        # ---- filters + render --------------------------------------------------------------
        def refresh(self):
            for kind in ("opt", "stk", "stake"):
                self.render(kind)
            self._update_cards()

        def filtered(self, kind) -> list[dict]:
            rows = self.data[kind]
            if kind == "opt":
                mp = self._num(self.f_prem, 250e3, PREMIUMS)
                mv, mr = self._num(self.f_vol, 500), self._num(self.f_ratio, 2)
                md, ms = int(self._num(self.f_dte, 0)), int(self._num(self.f_score, 0))
                side = SIDES.get(self.f_side.get(), "both")
                out = [r for r in rows if E.default_option_filter(r, mp, mv, mr, md, side, self.f_index.get(), ms,
                                                                   self.f_ask.get())]
            elif kind == "stk":
                mr, md = self._num(self.f_rel, 3), self._num(self.f_dollar, 20e6, DOLLARS)
                out = [r for r in rows if r["rel"] >= mr and r["dollar"] >= md
                       and (not self.f_buying.get() or r["direction"] == "Buying")]
            else:
                ok = {"13D", "13D/A"} | ({"13G"} if self.f_13g.get() else set()) | (
                    {"13G/A"} if self.f_13ga.get() else set())
                out = [r for r in rows if r.get("form") in ok]
            q = self.search_vars[kind].get().strip().lower()
            if q:
                out = [r for r in out if all(w in search_text(kind, r) for w in q.split())]
            return out

        def sort_by(self, kind, key):
            cur, desc = self.sort[kind]
            self.sort[kind] = (key, not desc if cur == key else key in ("score", "premium", "volume", "ratio", "rel",
                                                                          "dollar", "pct", "day", "repeat_days"))
            self.render(kind)

        def render(self, kind):
            tree = self.trees[kind]
            tree.delete(*tree.get_children())
            self.iid_row[kind] = {}
            rows = self.filtered(kind)
            key, desc = self.sort[kind]
            rows.sort(key=lambda r: sort_value(kind, key, r), reverse=desc)
            view = self.view_vars[kind].get()
            if kind == "opt" and view == "premium":
                rows.sort(key=lambda r: -r["premium"])
            self.shown[kind] = rows
            cols = [c[0] for c in COLS[kind]]
            for c, head, _w, _a in COLS[kind]:
                arrow = (" ▼" if desc else " ▲") if c == key else ""
                tree.heading(c, text=head + arrow)

            def add(parent, r):
                iid = tree.insert(parent, "end", values=[cell(kind, c, r) for c in cols], tags=row_tags(kind, r))
                self.iid_row[kind][iid] = r

            grouped = view in ("ticker", "repeat")
            tree.configure(show="tree headings" if grouped else "headings")
            if not grouped:
                for r in rows:
                    add("", r)
            else:
                groups: dict = {}
                for r in rows:
                    g = (r.get("ticker") or r.get("subject", "?"), r["sentiment"]) if view == "repeat" else (
                        r.get("ticker") or r.get("subject", "?"))
                    groups.setdefault(g, []).append(r)
                items = []
                for g, rs in groups.items():
                    if view == "repeat":
                        days = len({r["day"] for r in rs})
                        if days < 2 or g[1] == "Unclear":
                            continue
                        prem = sum(r["premium"] for r in rs)
                        items.append(((days, prem), f"{g[0]}  {g[1].lower()} on {days} days · {E.fmt_compact(prem)}", rs))
                    elif kind == "opt":
                        bull = sum(r["premium"] for r in rs if r["sentiment"] == "Bullish")
                        bear = sum(r["premium"] for r in rs if r["sentiment"] == "Bearish")
                        top = max(r["score"] for r in rs)
                        parts = [g] + ([f"▲ {E.fmt_compact(bull)} bullish"] if bull else []) + (
                            [f"▼ {E.fmt_compact(bear)} bearish"] if bear else []) + [f"{len(rs)} · top {top}"]
                        items.append(((top, bull + bear), "   ".join(parts), rs))
                    elif kind == "stk":
                        top = max(r["score"] for r in rs)
                        items.append(((len(rs), top), f"{g}  {len(rs)} heavy day{'s' if len(rs) > 1 else ''} · top {top}", rs))
                    else:
                        top = max(r["score"] for r in rs)
                        items.append(((top, len(rs)), f"{g}  {len(rs)} filing{'s' if len(rs) > 1 else ''}", rs))
                items.sort(key=lambda x: x[0], reverse=True)
                for _, label, rs in items:
                    gid = tree.insert("", "end", text=label, open=True, tags=("group",))
                    for r in rs:
                        add(gid, r)
                if view == "repeat" and not items and rows:
                    tree.insert("", "end", text="No ticker was flagged in the same direction on 2+ days.")
            n = len(rows)
            self.nb.tab(self.tab_frames[kind], text=f"{TAB_TITLES[kind]}  ({n:,})")

        def expand_all(self, kind, open_):
            tree = self.trees[kind]
            for iid in tree.get_children(""):
                tree.item(iid, open=open_)

        def _update_cards(self):
            opt = self.filtered("opt")
            bull = [r for r in opt if r["sentiment"] == "Bullish"]
            bear = [r for r in opt if r["sentiment"] == "Bearish"]
            nt = len({r["ticker"] for r in opt})
            self.set_card("n_opt", f"{len(opt):,}", f"{nt} ticker{'' if nt == 1 else 's'}")
            self.set_card("bull", E.fmt_compact(sum(r["premium"] for r in bull)) if bull else "–",
                          f"{len(bull)} contracts")
            self.set_card("bear", E.fmt_compact(sum(r["premium"] for r in bear)) if bear else "–",
                          f"{len(bear)} contracts")
            if opt:
                best = max(opt, key=lambda r: (r["score"], r["premium"]))
                self.set_card("top", str(best["score"]), f"{best['ticker']} {E.option_label(best)}")
            else:
                self.set_card("top", "–")
            stk = self.filtered("stk")
            self.set_card("n_stk", f"{len(stk):,}" if self.data["stk"] else "–",
                          f"{sum(1 for r in stk if r['direction'] == 'Buying')} buying" if stk else "")
            d13 = [r for r in self.data["stake"] if r.get("form") == "13D"]
            self.set_card("n_13d", f"{len(d13):,}" if self.data["stake"] else "–",
                          ", ".join(sorted({r['ticker'] for r in d13})[:4]))

        # ---- row actions ------------------------------------------------------------------------
        def _selected(self, kind):
            tree = self.trees[kind]
            return [self.iid_row[kind][i] for i in tree.selection() if i in self.iid_row[kind]]

        def open_row(self, kind):
            rows = self._selected(kind)
            if not rows:
                return
            r = rows[0]
            if kind == "stake":
                if r.get("link"):
                    webbrowser.open(r["link"])
            elif kind == "opt":
                webbrowser.open(f"https://finance.yahoo.com/quote/{r['contract']}/")
            else:
                webbrowser.open(f"https://finance.yahoo.com/quote/{E.yahoo_symbol(r['ticker'])}/chart")

        def context_menu(self, kind, e):
            tree = self.trees[kind]
            iid = tree.identify_row(e.y)
            if not iid or iid not in self.iid_row[kind]:
                return
            if iid not in tree.selection():
                tree.selection_set(iid)
            r = self.iid_row[kind][iid]
            m = tk.Menu(self.root, tearoff=0)
            m.configure(bg=self.T["panel"], fg=self.T["fg"], activebackground=self.T["select"],
                        activeforeground=self.T["select_fg"])
            m.add_command(label="Why this score?", command=lambda: self.show_why(kind, r))
            t = r.get("ticker")
            if t:
                ys = E.yahoo_symbol(t)
                m.add_command(label=f"Price chart ({t})", command=lambda: webbrowser.open(
                    f"https://finance.yahoo.com/quote/{ys}/chart"))
                m.add_command(label=f"Option chain ({t}) on CBOE", command=lambda: webbrowser.open(
                    f"https://www.cboe.com/delayed_quotes/{t.lower()}/quote_table"))
                m.add_command(label=f"Show only {t}", command=lambda: self.search_vars[kind].set(t))
            if kind == "opt":
                m.add_command(label="Contract quote on Yahoo", command=lambda: self.open_row(kind))
                m.add_command(label=f"All saved days for {t}", command=lambda: self.ticker_history(t))
            if kind == "stake" and r.get("link"):
                m.add_command(label="Open SEC filing", command=lambda: webbrowser.open(r["link"]))
            m.add_separator()
            m.add_command(label="Copy row", command=lambda: self.copy_rows(kind))
            m.tk_popup(e.x_root, e.y_root)

        def copy_rows(self, kind):
            cols = [c[0] for c in COLS[kind]]
            lines = ["\t".join(c[1] for c in COLS[kind])]
            for r in self._selected(kind):
                lines.append("\t".join(cell(kind, c, r) for c in cols))
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(lines))

        def text_window(self, title, body, width=86, height=26):
            win = tk.Toplevel(self.root)
            win.title(title)
            win.configure(bg=self.T["bg"])
            txt = tk.Text(win, wrap="word", width=width, height=height, relief="flat", padx=16, pady=14,
                          bg=self.T["panel"], fg=self.T["fg"], font=(self.base_font[0], 10), insertbackground=self.T["fg"])
            txt.tag_configure("h", font=(self.base_font[0], 12, "bold"))
            txt.tag_configure("pos", foreground=self.T["good"])
            txt.tag_configure("neg", foreground=self.T["bad"])
            for chunk, tag in body:
                txt.insert("end", chunk, tag)
            txt.configure(state="disabled")
            txt.pack(fill="both", expand=True)
            ttk.Button(win, text="Close", command=win.destroy).pack(pady=8)
            win.transient(self.root)
            dark_titlebar(win, self.T["dark"])
            win.bind("<Escape>", lambda e: win.destroy())
            return win

        def show_why(self, kind, r):
            if kind == "opt":
                head = f"{r['ticker']}  {E.option_label(r)}  ·  score {r['score']}\n"
                sub = E.option_summary(r) + f"\n{r['sentiment']} · {E.short_date(r['day'])} · {r['contract']}\n\n"
            elif kind == "stk":
                head = f"{r['ticker']}  {E.short_date(r['day'])}  ·  score {r['score']}\n"
                sub = (f"{E.fmt_count(r['volume'])} shares ({r['rel']:.1f}× the 20-day average), "
                       f"{E.fmt_compact(r['dollar'])} traded, close {E.fmt_pct(r['chg'])}\n\n")
            else:
                head = f"{r.get('ticker') or r.get('subject')}  {r['form']}  ·  score {r['score']}\n"
                pct = f"{r['pct']:g}%" if r.get("pct") is not None else "percent not found in the filing"
                sub = f"{r.get('filer', '')} → {r.get('subject', '')}: {pct}. Filed {E.short_date(r['day'])}.\n\n"
            base = {"opt": 35, "stk": 30, "stake": 40}[kind]
            body = [(head, "h"), (sub, None), (f"Starts at {base}\n", None)]
            for w in r.get("why") or []:
                body.append((w + "\n", "neg" if w.startswith("-") else "pos"))
            body.append((f"\n= {r['score']} (kept between 0 and 100)\n", None))
            if kind == "opt":
                body.append(("\nFree data shows each contract's total for the day, not individual trades, so the "
                             "buy/sell side is a hint taken from where the last trade printed. Check the next day's "
                             "open interest: if it rose by about the volume, the trades opened new positions.", None))
            self.text_window("Why this score?", body, height=22)

        def ticker_history(self, t):
            rows = [r for r in E.finalize_options(self.store.load_rows("2000-01-01", "2100-01-01", {t}))]
            rows.sort(key=lambda r: (r["day"], r["premium"]), reverse=True)
            body = [(f"{t}: every saved unusual contract ({len(rows)})\n\n", "h")]
            for r in rows[:300]:
                body.append((f"{r['day']}  {r['score']:>3}  {r['sentiment']:<8} {E.option_summary(r)}\n",
                             "pos" if r["sentiment"] == "Bullish" else "neg" if r["sentiment"] == "Bearish" else None))
            self.text_window(f"{t} option history", body, width=120)

        # ---- file menu -----------------------------------------------------------------------------
        def export_csv(self):
            kind = ["opt", "stk", "stake"][self.nb.index(self.nb.select())]
            rows = self.shown[kind]
            if not rows:
                messagebox.showinfo(APP_NAME, "Nothing to export on this tab.", parent=self.root)
                return
            path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".csv",
                                                initialfile=f"{kind}_{dt.date.today():%Y%m%d}.csv",
                                                filetypes=[("CSV", "*.csv")])
            if path:
                E.write_csv(path, rows, {"opt": E.OPTION_CSV, "stk": E.STOCK_CSV, "stake": E.STAKE_CSV}[kind])
                self.status_var.set(f"Saved {len(rows):,} rows to {path}")

        def sync_now(self):
            if self._busy():
                return
            p = {"opt": True, "stk": False, "stake": False, "live": False, "sync": True,
                 "days": LOOKBACK.get(self.lookback_var.get(), 5), "tickers": self.tickers(),
                 "universe": self.universe_var.get(), "ua": "", "repo": self.repo(), "forms": set()}
            self.cancel = threading.Event()
            self.start_btn.configure(state="disabled")
            self.cancel_btn.configure(state="normal")
            self.started = time.time()
            self.worker = threading.Thread(target=self._work, args=(p, self.cancel), daemon=True)
            self.worker.start()

        def set_repo(self):
            v = simpledialog.askstring(APP_NAME, "GitHub repository whose 'data' branch holds the daily option "
                                       "snapshots (owner/name):", initialvalue=self.repo(), parent=self.root)
            if v and re.fullmatch(r"[\w.-]+/[\w.-]+", v.strip()):
                self.st["repo"] = v.strip()
                self._save()

        def setup_ntfy(self):
            v = simpledialog.askstring(
                APP_NAME, "Your ntfy topic (the same secret topic name you subscribed to in the ntfy phone app). "
                          "The app sends a test notification to it:", initialvalue=self.st.get("ntfy_topic", ""),
                parent=self.root)
            if not v:
                return
            self.st["ntfy_topic"] = v.strip()
            self._save()
            ok = E.send_ntfy(v.strip(), "Unusual Flow Scanner", "Test notification from the desktop app. "
                             "Cloud alerts will arrive like this.", tags="chart_with_upwards_trend")
            messagebox.showinfo(APP_NAME, "Test sent. Check your phone." if ok else
                                "Couldn't reach ntfy.sh. Check the topic name and your connection.", parent=self.root)

        def switch_user(self):
            ua = ask_sec_identity(self.root, self.T)
            if ua:
                self.session_ua = ua

        def open_data_folder(self):
            path = E.app_data_dir()
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606
            else:
                webbrowser.open("file://" + path)

        def clear_cache(self):
            if self._busy():
                return
            if messagebox.askyesno(APP_NAME, "Clear downloaded prices and SEC filings? Saved option history is kept.",
                                   parent=self.root):
                self.store.clear_downloads()
                self.status_var.set("Download cache cleared.")

        def show_help(self):
            body = [("How it works\n\n", "h"), (
                "OPTIONS FLOW\nThe app downloads each ticker's option chain from CBOE's free delayed quotes (about 15 "
                "minutes behind). For every contract it compares the day's volume with the open interest at the start "
                "of the day. Volume far above open interest, lots of premium, short-dated and out-of-the-money, with "
                "the last trade at the ask, is the classic sign of someone making a big directional bet.\n\n"
                "Free data gives each contract's total for the day, not each trade, so it can't separate one big "
                "block from many small trades, and the buy/sell side is a hint. The next day's open interest settles "
                "it: a rise close to the volume means new positions were opened.\n\n"
                "LOOKING BACK\nFree sources don't keep past option volume, so every scan saves the day's unusual "
                "contracts. The cloud job on GitHub saves one every trading day; the app downloads those (File > "
                "Download cloud history). History begins on the day the cloud job was switched on.\n\n"
                "STOCK VOLUME\nDaily prices from Yahoo Finance. A day is flagged when volume is several times its "
                "20-day average. Closing up near the day's high suggests buying; down near the low, selling. Earnings "
                "and news also cause volume spikes, so check the chart.\n\n"
                "13D / 13G STAKES\nSEC filings made when someone owns 5% or more of a company. A 13D means the owner "
                "may push for changes (activists); a 13G is a passive stake. These go back as far as you like.\n\n"
                "SCORES\nEach row has a 0-100 score. Right-click > Why this score? to see every point. Scores are a "
                "way to sort research, not investment advice.", None)]
            self.text_window("How it works", body, height=32)

        def show_cloud_help(self):
            body = [("Cloud scan, phone page and push alerts\n\n", "h"), (
                f"The GitHub repository ({self.repo()}) runs a free scheduled job that:\n"
                "• scans the default tickers every 30 minutes while the market is open, and after the close;\n"
                "• saves each day's unusual contracts to the repository's 'data' branch (this app downloads them);\n"
                "• publishes a phone-friendly page on GitHub Pages;\n"
                "• sends push notifications for the strongest new hits through ntfy.\n\n"
                "Push alerts on your phone:\n"
                "1. Install the free ntfy app (App Store or Google Play).\n"
                "2. Subscribe to a long, hard-to-guess topic name (anyone who knows it can read it).\n"
                "3. In the GitHub repo: Settings > Secrets and variables > Actions > New secret NTFY_TOPIC = that name.\n"
                "4. Use File > Phone push alerts to send yourself a test.\n\n"
                "See the README on GitHub for the full setup.", None)]
            self.text_window("Cloud and phone", body, height=22)

        def on_close(self):
            self._save()
            if self.cancel:
                self.cancel.set()
            self.store.close()
            self.root.destroy()

    root = tk.Tk()
    App(root)
    root.mainloop()


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] in ("options", "stocks", "stakes", "-h", "--help"):
        sys.exit(E.run_cli(sys.argv[1:]))
    run_gui()


if __name__ == "__main__":
    main()
