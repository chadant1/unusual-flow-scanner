#!/usr/bin/env python3
"""
Unusual Flow Scanner - engine
=============================

Finds unusually large option and stock buying using free data only:

* Options:  CBOE's free delayed option chains (volume, open interest, quotes). No key needed.
* Stocks:   Yahoo Finance's free daily price history (volume spikes vs the 20-day average).
* Stakes:   SEC EDGAR Schedule 13D / 13G filings (someone crossed 5% of a company).

Free options data has no history, so every scan saves a snapshot of the day's unusual contracts.
The cloud job (cloud/collect.py) saves one every trading day to the repository's `data` branch;
the desktop app downloads those so it can look back over days and weeks.

Pure Python standard library (3.9+). The desktop GUI lives in flow_scanner.py.

    python flow_engine.py options --days 5 --csv out.csv
    python flow_engine.py stocks --days 20 --min-rel 4
    python flow_engine.py stakes --days 14 --ua "Pat Smith pat@gmail.com"
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed

APP_NAME = "Unusual Flow Scanner"
APP_VERSION = "1.0.0"
DATA_REPO = "chadant1/unusual-flow-scanner"     # where the cloud job keeps daily option snapshots
DATA_BRANCH = "data"

CBOE_URL = "https://cdn.cboe.com/api/global/delayed_quotes/options/{sym}.json"
YAHOO_URL = "https://{host}.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval=1d"
SEC_WWW = "https://www.sec.gov"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
CBOE_RPS = 4
YAHOO_RPS = 4
SEC_RPS = 8                 # SEC's published limit is 10/sec
WORKERS = 4
STORE_VERSION = 1

# ----------------------------------------------------------------------------
# Tickers scanned by default (popular, liquid, optionable). Add your own with the watchlist.
# A ticker CBOE or Yahoo doesn't know is skipped quietly.
# ----------------------------------------------------------------------------
DEFAULT_TICKERS = """
SPY QQQ IWM DIA TQQQ SQQQ SOXL SOXS TNA UVXY SMH XBI KRE XLF XLE XLK XLV XLI XLY XLP XLU XLB XLC XLRE
GLD SLV GDX TLT HYG EEM EWZ FXI KWEB ARKK USO UNG
AAPL MSFT NVDA AMZN GOOGL GOOG META TSLA AVGO ORCL CRM ADBE NFLX AMD INTC QCOM TXN MU AMAT LRCX KLAC
ADI MRVL ARM SMCI DELL HPQ IBM CSCO ANET TSM ASML PANW CRWD ZS NET SNOW DDOG MDB PLTR NOW INTU WDAY
SHOP UBER LYFT ABNB DASH PYPL COIN HOOD SOFI MSTR MARA RIOT AFRM UPST RBLX U ROKU SNAP PINS SPOT TTD
APP RDDT CVNA IONQ RGTI QBTS SOUN ACHR JOBY OKLO SMR CEG VST NRG ASTS HIMS NU TOST CELH ENPH FSLR
ZM DOCU TWLO OKTA BABA JD PDD NIO XPEV LI BIDU NVO
JPM BAC WFC C GS MS SCHW AXP BLK V MA
UNH LLY JNJ PFE MRK ABBV AMGN GILD BMY MRNA BIIB REGN VRTX ISRG TMO ABT MDT DHR CI HUM ELV CVS
XOM CVX OXY COP SLB HAL DVN MPC VLO FCX NEM AA CLF
WMT COST HD LOW TGT BBY KO PEP MCD SBUX NKE LULU DIS CMCSA T VZ TMUS MO PM PG
BA LMT RTX NOC GD GE CAT DE HON MMM UPS FDX F GM RIVN LCID CCL RCL NCLH DAL UAL AAL LUV
GME AMC CHWY ETSY EBAY DKNG PENN WBD
""".split()

# Index products: huge volume that is mostly hedging, so they score lower.
INDEX_PRODUCTS = {"SPY", "QQQ", "IWM", "DIA", "SPX", "SPXW", "XSP", "NDX", "NDXP", "RUT", "VIX", "VIXW",
                  "TQQQ", "SQQQ", "UVXY", "TLT", "HYG"}
CBOE_INDEXES = {"SPX", "XSP", "NDX", "RUT", "VIX", "DJX", "OEX", "XEO", "MRUT"}   # fetched as _SPX etc.

# Large passive / index managers: their 13G filings say little about a company.
PASSIVE_FILERS = re.compile(r"vanguard|blackrock|state street|fmr llc|fidelity|capital research|"
                            r"capital world|capital international|t\. ?rowe|geode|northern trust|"
                            r"invesco|dimensional fund|schwab|norges bank|jpmorgan chase|morgan stanley|"
                            r"goldman sachs|bank of america|wellington management|charles schwab", re.I)
ENTITY_RE = re.compile(r"\b(LLC|L\.L\.C|LP|L\.P|LLP|INC|CORP|CORPORATION|CO\b|COMPANY|LTD|LIMITED|FUND|"
                       r"TRUST|CAPITAL|PARTNERS|MANAGEMENT|ADVISORS|ADVISERS|HOLDINGS|GROUP|BANK|PLC|"
                       r"AG\b|SA\b|N\.V|GMBH|INVESTMENTS?|ASSET|ASSOCIATES|FOUNDATION|VENTURES)\b", re.I)


# ----------------------------------------------------------------------------
# Paths / settings
# ----------------------------------------------------------------------------
def app_data_dir() -> str:
    base = (os.environ.get("FLOWSCANNER_HOME") or os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            or os.path.join(os.path.expanduser("~"), ".local", "share"))
    path = base if os.environ.get("FLOWSCANNER_HOME") else os.path.join(base, "FlowScanner")
    os.makedirs(path, exist_ok=True)
    return path


def store_path() -> str:
    return os.path.join(app_data_dir(), "flow.sqlite3")


def settings_path() -> str:
    return os.path.join(app_data_dir(), "settings.json")


def load_settings() -> dict:
    try:
        with open(settings_path(), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_settings(data: dict) -> None:
    try:
        with open(settings_path(), "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Errors
# ----------------------------------------------------------------------------
class Cancelled(Exception):
    pass


class NotFound(Exception):
    pass


class AccessDenied(Exception):
    pass


class SourceUnavailable(Exception):
    """The options data source refused us outright (not a single missing ticker)."""


OPTIONS_PAUSED_NOTE = ("CBOE's free option feed now refuses automated requests, so options flow is paused until "
                       "an options data source with a free API key (such as Alpaca or Tradier) is added. "
                       "Stock volume and 13D/13G stakes still work, and saved option history still shows.")


# ----------------------------------------------------------------------------
# HTTP client: rate limit, gzip, retry with backoff, cancellable
# ----------------------------------------------------------------------------
class Http:
    def __init__(self, user_agent: str = BROWSER_UA, cancel: threading.Event | None = None, rps: float = 4,
                 timeout: float = 45):
        self.user_agent = user_agent
        self.cancel = cancel or threading.Event()
        self._interval = 1.0 / rps
        self._lock = threading.Lock()
        self._next = 0.0
        self.timeout = timeout
        self.requests = 0

    def _sleep(self, seconds: float) -> None:
        if seconds > 0 and self.cancel.wait(seconds):
            raise Cancelled()
        if self.cancel.is_set():
            raise Cancelled()

    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self._interval
        self._sleep(slot - now)

    @staticmethod
    def _decode(data: bytes, encoding: str) -> bytes:
        encoding = (encoding or "").lower()
        if encoding == "gzip" or data[:2] == b"\x1f\x8b":
            return gzip.decompress(data)
        if encoding == "deflate":
            try:
                return zlib.decompress(data)
            except zlib.error:
                return zlib.decompress(data, -zlib.MAX_WBITS)
        return data

    def get(self, url: str, retries: int = 3, headers: dict | None = None) -> bytes:
        last: Exception | None = None
        for attempt in range(retries + 1):
            if self.cancel.is_set():
                raise Cancelled()
            self._throttle()
            h = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate", "Accept": "*/*"}
            h.update(headers or {})
            req = urllib.request.Request(url, headers=h)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = resp.read()
                    enc = resp.headers.get("Content-Encoding", "")
                self.requests += 1
                return self._decode(data, enc)
            except urllib.error.HTTPError as exc:
                self.requests += 1
                if exc.code in (404, 410):
                    raise NotFound(url) from None
                body = b""
                try:
                    body = exc.read()[:3000]
                except Exception:
                    pass
                if exc.code == 403 and "sec.gov" in url and (b"Undeclared Automated Tool" in body
                                                             or b"User-Agent" in body):
                    raise AccessDenied("SEC rejected the name/email sent with the request. "
                                       "Enter your real name and email.") from None
                if exc.code in (403, 429, 500, 502, 503, 504):
                    last = exc
                    if exc.code == 403 and attempt >= 1 and "sec.gov" not in url:
                        break                      # CBOE/Yahoo 403 = not available, don't hammer
                    self._sleep(min(45.0, (2 ** attempt) * (4.0 if exc.code in (403, 429) else 1.5)))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last = exc
                self._sleep(min(20.0, 2 ** attempt))
        if isinstance(last, urllib.error.HTTPError) and last.code == 403:
            raise AccessDenied(f"403 Forbidden: {url}")
        raise last if last else RuntimeError(f"Failed to fetch {url}")


# ----------------------------------------------------------------------------
# Local store (sqlite): download cache + option history
# ----------------------------------------------------------------------------
class Store:
    def __init__(self, path: str | None = None):
        self.path = path or store_path()
        self.conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        self.lock = threading.RLock()
        c = self.conn
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("CREATE TABLE IF NOT EXISTS blobs (key TEXT PRIMARY KEY, ts REAL, data BLOB)")
        c.execute("CREATE TABLE IF NOT EXISTS opt_hist (day TEXT, contract TEXT, ticker TEXT, data TEXT, "
                  "next_oi INTEGER, PRIMARY KEY (day, contract))")
        c.execute("CREATE INDEX IF NOT EXISTS opt_hist_ticker ON opt_hist (ticker, day)")
        c.execute("CREATE TABLE IF NOT EXISTS opt_days (day TEXT PRIMARY KEY, ts REAL, source TEXT, "
                  "tickers INTEGER)")
        c.execute("CREATE TABLE IF NOT EXISTS stakes (acc TEXT PRIMARY KEY, ver INTEGER, data TEXT)")
        c.commit()

    # -- blobs --
    def get_blob(self, key: str, max_age: float | None = None) -> bytes | None:
        with self.lock:
            row = self.conn.execute("SELECT ts, data FROM blobs WHERE key=?", (key,)).fetchone()
        if not row or (max_age is not None and time.time() - row[0] > max_age):
            return None
        return row[1]

    def put_blob(self, key: str, data: bytes) -> None:
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO blobs (key, ts, data) VALUES (?,?,?)", (key, time.time(), data))
            self.conn.commit()

    # -- option history --
    def day_info(self, day: str) -> tuple | None:
        with self.lock:
            return self.conn.execute("SELECT ts, source, tickers FROM opt_days WHERE day=?", (day,)).fetchone()

    def days(self) -> list[str]:
        with self.lock:
            return [r[0] for r in self.conn.execute("SELECT day FROM opt_days ORDER BY day")]

    def save_day(self, day: str, rows: list, ts: float, source: str, tickers: int, replace_tickers: set | None = None,
                 merge_next_oi: bool = True) -> None:
        """Store a day's candidate contracts. Rows for `replace_tickers` (default: those in `rows`) are
        replaced, so a later snapshot of the same day (volume keeps growing) wins."""
        tick = replace_tickers if replace_tickers is not None else {r["ticker"] for r in rows}
        with self.lock:
            c = self.conn
            old_noi = {}
            if merge_next_oi:
                for contract, noi in c.execute("SELECT contract, next_oi FROM opt_hist WHERE day=? AND "
                                               "next_oi IS NOT NULL", (day,)):
                    old_noi[contract] = noi
            for t in tick:
                c.execute("DELETE FROM opt_hist WHERE day=? AND ticker=?", (day, t))
            c.executemany("INSERT OR REPLACE INTO opt_hist (day, contract, ticker, data, next_oi) VALUES (?,?,?,?,?)",
                          [(day, r["contract"], r["ticker"], json.dumps(store_fields(r), separators=(",", ":")),
                            r.get("next_oi") if r.get("next_oi") is not None else old_noi.get(r["contract"]))
                           for r in rows])
            prev = c.execute("SELECT ts, tickers FROM opt_days WHERE day=?", (day,)).fetchone()
            n_t = max(tickers, prev[1] or 0) if prev else tickers
            c.execute("INSERT OR REPLACE INTO opt_days (day, ts, source, tickers) VALUES (?,?,?,?)",
                      (day, max(ts, prev[0] if prev else 0), source, n_t))
            c.commit()

    def set_next_oi(self, day: str, oi_by_contract: dict) -> int:
        with self.lock:
            n = 0
            for contract, oi in oi_by_contract.items():
                cur = self.conn.execute("UPDATE opt_hist SET next_oi=? WHERE day=? AND contract=?", (oi, day, contract))
                n += cur.rowcount
            self.conn.commit()
            return n

    def contracts_on(self, day: str, tickers: set | None = None) -> list[str]:
        with self.lock:
            rows = self.conn.execute("SELECT contract, ticker FROM opt_hist WHERE day=?", (day,)).fetchall()
        return [c for c, t in rows if tickers is None or t in tickers]

    def load_rows(self, start: str, end: str, tickers: set | None = None) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT day, data, next_oi, ticker FROM opt_hist WHERE day>=? AND day<=?",
                                     (start, end)).fetchall()
        out = []
        for day, data, noi, ticker in rows:
            if tickers is not None and ticker not in tickers:
                continue
            r = json.loads(data)
            r["day"] = day
            r["next_oi"] = noi
            out.append(expand_row(r))
        return out

    def prune(self, keep_days: int) -> None:
        cutoff = (dt.date.today() - dt.timedelta(days=keep_days)).isoformat()
        with self.lock:
            self.conn.execute("DELETE FROM opt_hist WHERE day<?", (cutoff,))
            self.conn.execute("DELETE FROM opt_days WHERE day<?", (cutoff,))
            self.conn.commit()

    # -- 13D/G parsed filings --
    def get_stake(self, acc: str) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT data FROM stakes WHERE acc=? AND ver=?", (acc, STORE_VERSION)).fetchone()
        return json.loads(row[0]) if row else None

    def put_stake(self, acc: str, rec: dict) -> None:
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO stakes (acc, ver, data) VALUES (?,?,?)",
                              (acc, STORE_VERSION, json.dumps(rec, separators=(",", ":"))))
            self.conn.commit()

    def clear_downloads(self) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM blobs")
            self.conn.execute("DELETE FROM stakes")
            self.conn.commit()
            self.conn.execute("VACUUM")

    def close(self) -> None:
        try:
            with self.lock:
                self.conn.commit()
                self.conn.close()
        except Exception:
            pass


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------
def parse_tickers(text: str) -> list[str]:
    out = []
    for tok in re.split(r"[,\s;]+", text or ""):
        tok = tok.strip().lstrip("$").upper()
        if tok and re.fullmatch(r"[A-Z0-9.\-^_]{1,10}", tok) and tok not in out:
            out.append(tok)
    return out


def cboe_symbol(ticker: str) -> str:
    t = ticker.upper().lstrip("^_").replace("-", ".")
    return "_" + t if t in CBOE_INDEXES else t


def yahoo_symbol(ticker: str) -> str | None:
    sym = (ticker or "").strip().upper().replace(".", "-").replace("/", "-").lstrip("_")
    if sym in CBOE_INDEXES:
        sym = "^" + sym
    if not sym or not re.fullmatch(r"\^?[A-Z0-9\-]{1,10}", sym):
        return None
    return sym


def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _i(v) -> int:
    x = _f(v)
    return int(x) if x is not None else 0


def iso(d: dt.date) -> str:
    return d.isoformat()


def now_eastern(now_utc: dt.datetime | None = None) -> dt.datetime:
    """US Eastern time without needing a time-zone database (Windows Python has none built in)."""
    now_utc = now_utc or dt.datetime.now(dt.timezone.utc)
    y = now_utc.year

    def nth_sunday(month: int, n: int) -> dt.date:
        d = dt.date(y, month, 1)
        d += dt.timedelta(days=(6 - d.weekday()) % 7)
        return d + dt.timedelta(weeks=n - 1)

    dst_start = dt.datetime.combine(nth_sunday(3, 2), dt.time(7), dt.timezone.utc)    # 2 AM EST
    dst_end = dt.datetime.combine(nth_sunday(11, 1), dt.time(6), dt.timezone.utc)     # 2 AM EDT
    off = -4 if dst_start <= now_utc < dst_end else -5
    return (now_utc + dt.timedelta(hours=off)).replace(tzinfo=None)


def market_open_now(now_utc: dt.datetime | None = None) -> bool:
    et = now_eastern(now_utc)
    return et.weekday() < 5 and dt.time(9, 30) <= et.time() <= dt.time(16, 0)


def prev_weekday(d: dt.date) -> dt.date:
    d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def weekdays_back(end: dt.date, n: int) -> dt.date:
    """The date n weekdays before `end` (n=1 -> end itself)."""
    d = end
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    for _ in range(max(0, n - 1)):
        d = prev_weekday(d)
    return d


def fmt_money(v: float | None, decimals: int = 0) -> str:
    return "" if v is None else f"${v:,.{decimals}f}"


def fmt_compact(v: float | None) -> str:
    if v is None:
        return ""
    a = abs(v)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            x = v / div
            return f"${x:,.1f}{suf}" if abs(x) < 100 else f"${x:,.0f}{suf}"
    return f"${v:,.0f}"


def fmt_count(v: float | None) -> str:
    if v is None:
        return ""
    a = abs(v)
    if a >= 1e9:
        return f"{v / 1e9:.1f}B"
    if a >= 1e6:
        return f"{v / 1e6:.1f}M"
    if a >= 1e4:
        return f"{v / 1e3:.0f}K"
    return f"{v:,.0f}"


def fmt_pct(v: float | None, plus: bool = True, digits: int = 1) -> str:
    if v is None:
        return ""
    return f"{v:+.{digits}f}%" if plus else f"{v:.{digits}f}%"


def fmt_ratio(r: dict) -> str:
    if not r.get("oi"):
        return "New"
    return f"{r['volume'] / r['oi']:.1f}×"


def short_date(isod: str) -> str:
    try:
        d = dt.date.fromisoformat(isod)
    except (TypeError, ValueError):
        return isod or ""
    return f"{d:%b} {d.day}" + ("" if d.year == dt.date.today().year else f", {d.year}")


# ----------------------------------------------------------------------------
# OPTIONS: CBOE delayed chains
# ----------------------------------------------------------------------------
def parse_occ(sym: str) -> tuple | None:
    """'AAPL261218C00150000' -> ('AAPL', date(2026,12,18), 'C', 150.0)."""
    sym = (sym or "").strip().upper()
    if len(sym) < 16:
        return None
    root, tail = sym[:-15], sym[-15:]
    m = re.fullmatch(r"(\d{2})(\d{2})(\d{2})([CP])(\d{8})", tail)
    if not m or not re.fullmatch(r"[A-Z][A-Z0-9.]*", root):
        return None
    try:
        exp = dt.date(2000 + int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return root, exp, m.group(4), int(m.group(5)) / 1000.0


def parse_cboe_chain(raw: bytes) -> dict | None:
    """CBOE delayed-quotes JSON -> {'under', 'ts', 'session', 'options': [...]}."""
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(data, dict):
        return None
    opts = data.get("options") or []
    under = _f(data.get("current_price")) or _f(data.get("close")) or _f(data.get("prev_day_close"))
    ts = str(doc.get("timestamp") or "")
    # Session = the day the volume belongs to: the latest trade time among contracts that traded.
    session = ""
    for o in opts:
        if _i(o.get("volume")) > 0:
            t = str(o.get("last_trade_time") or "")[:10]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t) and t > session:
                session = t
    if not session:
        t = str(data.get("last_trade_time") or ts)[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
            d = dt.date.fromisoformat(t)
            while d.weekday() >= 5:
                d -= dt.timedelta(days=1)
            session = d.isoformat()
    return {"under": under, "ts": ts, "session": session, "options": opts,
            "iv30": _f(data.get("iv30")), "stock_volume": _f(data.get("volume"))}


def contract_rows(chain: dict, ticker: str) -> tuple[list, dict]:
    """Every traded contract in a chain as a row, plus {contract: open interest} for the whole chain."""
    session = chain["session"]
    under = chain["under"]
    sday = dt.date.fromisoformat(session) if session else dt.date.today()
    rows, oi_map, total = [], {}, 0
    for o in chain["options"]:
        p = parse_occ(o.get("option"))
        if not p:
            continue
        root, exp, cp, strike = p
        oi = _i(o.get("open_interest"))
        oi_map[o["option"]] = oi
        vol = _i(o.get("volume"))
        total += vol
        if vol <= 0:
            continue
        bid, ask, last = _f(o.get("bid")), _f(o.get("ask")), _f(o.get("last_trade_price"))
        mid = (bid + ask) / 2 if bid is not None and ask is not None and ask > 0 else None
        price = last if last and last > 0 else mid
        if not price:
            continue
        lean = ""
        if bid is not None and ask is not None and ask > bid >= 0 and last:
            pos = (last - bid) / (ask - bid)
            lean = "Ask" if pos >= 0.75 else ("Bid" if pos <= 0.25 else "Mid")
        otm = None
        if under:
            otm = (strike - under) / under * 100 if cp == "C" else (under - strike) / under * 100
        rows.append({
            "ticker": ticker, "contract": o["option"], "root": root, "cp": cp, "expiry": exp.isoformat(),
            "strike": strike, "dte": (exp - sday).days, "volume": vol, "oi": oi, "price": round(price, 4),
            "bid": bid, "ask": ask, "iv": _f(o.get("iv")), "delta": _f(o.get("delta")), "under": under,
            "otm": round(otm, 2) if otm is not None else None, "premium": round(vol * price * 100),
            "lean": lean, "day": session,
        })
    for r in rows:
        r["total_vol"] = total
    return rows, oi_map


# Loose thresholds for what gets saved to history. The app's filters then narrow it down instantly.
CAND_MIN_VOL = 100
CAND_MIN_PREMIUM = 50_000


def is_candidate(r: dict) -> bool:
    if r["volume"] < CAND_MIN_VOL or r["premium"] < CAND_MIN_PREMIUM:
        return False
    return r["oi"] == 0 or r["volume"] >= r["oi"] or r["premium"] >= 500_000


STORE_KEYS = ("ticker", "contract", "cp", "expiry", "strike", "dte", "volume", "oi", "price", "bid", "ask", "iv",
              "delta", "under", "otm", "premium", "lean", "total_vol")


def store_fields(r: dict) -> dict:
    return {k: r.get(k) for k in STORE_KEYS}


def sentiment(cp: str, lean: str) -> str:
    if lean == "Ask":
        return "Bullish" if cp == "C" else "Bearish"
    if lean == "Bid":
        return "Bearish" if cp == "C" else "Bullish"
    return "Unclear"


def expand_row(r: dict) -> dict:
    """Derived fields for a stored or freshly parsed row."""
    r["sentiment"] = sentiment(r["cp"], r.get("lean") or "")
    r["ratio"] = (r["volume"] / r["oi"]) if r.get("oi") else None
    r["id"] = f'{r["day"]}:{r["contract"]}'
    r["kind"] = "opt"
    r.setdefault("next_oi", None)
    return r


def option_factors(r: dict) -> list[tuple[int, str]]:
    f: list[tuple[int, str]] = []
    vol, oi = r["volume"], r["oi"]
    if not oi:
        f.append((16, "No open interest before today: every contract is new"))
    else:
        ratio = vol / oi
        txt = f"Volume {ratio:.1f}× open interest"
        if ratio >= 10:
            f.append((20, txt))
        elif ratio >= 5:
            f.append((15, txt))
        elif ratio >= 3:
            f.append((10, txt))
        elif ratio >= 2:
            f.append((6, txt))
        elif ratio >= 1:
            f.append((2, txt))
        else:
            f.append((-6, f"Volume only {ratio:.1f}× open interest"))
    p = r["premium"]
    txt = f"About {fmt_compact(p)} of premium"
    for floor, pts in ((10e6, 16), (5e6, 13), (1e6, 9), (5e5, 6), (2.5e5, 3)):
        if p >= floor:
            f.append((pts, txt))
            break
    else:
        if p < 1e5:
            f.append((-4, txt))
    d = r.get("dte")
    if d is not None:
        if d <= 1:
            f.append((-2, "Expires within a day (often day trading)"))
        elif d <= 7:
            f.append((3, f"Expires in {d} days"))
        elif d <= 30:
            f.append((6, f"Expires in {d} days"))
        elif d <= 60:
            f.append((3, f"Expires in {d} days"))
        elif d > 180:
            f.append((-4, f"Long-dated ({d} days): often hedging or stock replacement"))
    otm = r.get("otm")
    if otm is not None:
        if 2 <= otm < 15:
            f.append((6, f"{otm:.0f}% out of the money"))
        elif 15 <= otm < 40:
            f.append((4, f"{otm:.0f}% out of the money"))
        elif otm >= 40:
            f.append((-2, f"{otm:.0f}% out of the money (lottery ticket)"))
        elif otm <= -10:
            f.append((-6, f"{-otm:.0f}% in the money: often stock replacement or part of a spread"))
    if r.get("lean") == "Ask":
        f.append((6, "Last trade at the ask (buyer paying up)"))
    elif r.get("lean") == "Bid":
        f.append((-4, "Last trade at the bid (likely sold, intent unclear)"))
    tv = r.get("total_vol") or 0
    if tv >= 1000 and vol / tv >= 0.25:
        f.append((5, f"{vol / tv * 100:.0f}% of all {r['ticker']} options volume that day"))
    if r["ticker"] in INDEX_PRODUCTS:
        f.append((-10, "Index product: heavy hedging flow"))
    n = r.get("cluster") or 1
    if n >= 3:
        f.append((6 if n < 6 else 9, f"{n} unusual {r['ticker']} contracts, same direction, same day"))
    rep = r.get("repeat_days") or 1
    if rep >= 2:
        f.append((5 if rep < 4 else 8, f"{r['ticker']} flagged {r['sentiment'].lower()} on {rep} different days"))
    noi = r.get("next_oi")
    if noi is not None:
        delta = noi - oi
        if delta >= 0.5 * vol:
            f.append((10, f"Open interest rose {delta:+,} the next day: new positions"))
        elif delta <= 0:
            f.append((-10, f"Open interest didn't rise next day ({delta:+,}): likely closing or day trades"))
        else:
            f.append((3, f"Open interest rose {delta:+,} next day (part of the volume)"))
    return f


def option_score(r: dict) -> tuple[int, list[str]]:
    facts = option_factors(r)
    score = 35 + sum(p for p, _ in facts)
    return max(0, min(100, score)), [f"{p:+d} {t}" for p, t in facts]


def finalize_options(rows: list[dict]) -> list[dict]:
    """Same-day clusters, repeat days, then the score. Call after any change to the row set."""
    by_day: dict = {}
    days_by: dict = {}
    for r in rows:
        if r["sentiment"] == "Unclear":
            continue
        key = (r["ticker"], r["sentiment"])
        by_day[(r["day"],) + key] = by_day.get((r["day"],) + key, 0) + (1 if _loose_unusual(r) else 0)
        if _loose_unusual(r):
            days_by.setdefault(key, set()).add(r["day"])
    for r in rows:
        key = (r["ticker"], r["sentiment"])
        r["cluster"] = max(1, by_day.get((r["day"],) + key, 1)) if r["sentiment"] != "Unclear" else 1
        r["repeat_days"] = len(days_by.get(key, ())) if r["sentiment"] != "Unclear" else 1
        r["score"], r["why"] = option_score(r)
    return rows


def _loose_unusual(r: dict) -> bool:
    return r["premium"] >= 100_000 and (not r["oi"] or r["volume"] >= 2 * r["oi"])


def option_label(r: dict) -> str:
    exp = dt.date.fromisoformat(r["expiry"])
    strike = f"{r['strike']:g}"
    yr = "" if exp.year == dt.date.today().year else f" '{exp:%y}"
    return f"{exp:%b} {exp.day}{yr} ${strike} {'Call' if r['cp'] == 'C' else 'Put'}"


def option_summary(r: dict) -> str:
    parts = [f"{r['volume']:,} × {option_label(r)} at ${r['price']:.2f}", f"≈{fmt_compact(r['premium'])}"]
    parts.append("no prior open interest" if not r["oi"] else f"{r['volume'] / r['oi']:.1f}× open interest")
    if r.get("otm") is not None:
        parts.append(f"{abs(r['otm']):.0f}% {'OTM' if r['otm'] >= 0 else 'ITM'}")
    parts.append(f"{r['dte']}d")
    if r.get("lean"):
        parts.append(f"at the {r['lean'].lower()}" if r["lean"] != "Mid" else "mid-market")
    return ", ".join(parts)


def default_option_filter(r: dict, min_premium: float = 250_000, min_volume: int = 500, min_ratio: float = 2.0,
                          max_dte: int = 0, sides: str = "both", hide_index: bool = True, min_score: int = 0,
                          ask_only: bool = False) -> bool:
    if r["premium"] < min_premium or r["volume"] < min_volume:
        return False
    if r["oi"] and r["volume"] / r["oi"] < min_ratio:
        return False
    if max_dte and r["dte"] > max_dte:
        return False
    if sides == "calls" and r["cp"] != "C" or sides == "puts" and r["cp"] != "P":
        return False
    if sides == "bullish" and r["sentiment"] != "Bullish" or sides == "bearish" and r["sentiment"] != "Bearish":
        return False
    if hide_index and r["ticker"] in INDEX_PRODUCTS:
        return False
    if ask_only and r.get("lean") != "Ask":
        return False
    return (r.get("score") or 0) >= min_score


# --- day files (cloud history on the data branch, and GitHub sync) ---------
def encode_day(day: str, rows: list, ts: float, tickers: int) -> bytes:
    doc = {"v": 1, "day": day, "ts": ts, "tickers": tickers,
           "rows": [dict(store_fields(r), next_oi=r.get("next_oi")) for r in rows]}
    return gzip.compress(json.dumps(doc, separators=(",", ":")).encode(), mtime=0)


def decode_day(raw: bytes) -> dict:
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    doc = json.loads(raw)
    for r in doc["rows"]:
        r["day"] = doc["day"]
    return doc


def raw_url(repo: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{repo}/{DATA_BRANCH}/{path}"


def sync_history(http: Http, store: Store, repo: str, start: str, end: str, log=print) -> int:
    """Download the cloud job's daily snapshots for start..end that are missing or newer than ours."""
    try:
        idx = json.loads(http.get(raw_url(repo, "options/index.json") + f"?t={int(time.time() // 300)}", retries=1))
    except NotFound:
        log("No cloud history yet (the data branch has no snapshots).")
        return 0
    got = 0
    for item in idx.get("days", []):
        day, ts = item["day"], float(item.get("ts") or 0)
        if not (start <= day <= end):
            continue
        mine = store.day_info(day)
        if mine and mine[0] >= ts:
            continue
        try:
            doc = decode_day(http.get(raw_url(repo, f"options/{day}.json.gz") + f"?t={int(ts)}", retries=2))
        except NotFound:
            continue
        rows = [expand_row(r) for r in doc["rows"]]
        store.save_day(day, rows, ts, "cloud", int(doc.get("tickers") or 0), replace_tickers={r["ticker"] for r in rows})
        got += 1
    if got:
        log(f"Downloaded {got} day(s) of option history from GitHub.")
    return got


# --- live scan ---------------------------------------------------------------
def fetch_chain(http: Http, ticker: str) -> dict | None:
    try:
        raw = http.get(CBOE_URL.format(sym=urllib.parse.quote(cboe_symbol(ticker))), retries=2)
    except (NotFound, AccessDenied):
        return None
    return parse_cboe_chain(raw)


def probe_options_source(http: Http, tickers: list[str]) -> None:
    """One quick request before a full scan: raises SourceUnavailable if CBOE refuses programs outright."""
    probe = next((t for t in ("SPY", "AAPL", "QQQ") if t in tickers), tickers[0] if tickers else "SPY")
    try:
        raw = http.get(CBOE_URL.format(sym=urllib.parse.quote(cboe_symbol(probe))), retries=1)
    except NotFound:
        return
    except AccessDenied:
        raise SourceUnavailable(OPTIONS_PAUSED_NOTE) from None
    if parse_cboe_chain(raw) is None:
        raise SourceUnavailable(OPTIONS_PAUSED_NOTE)


def live_option_scan(tickers: list[str], store: Store | None, cancel: threading.Event | None = None,
                     log=print, progress=None, http: Http | None = None) -> tuple[list, dict]:
    """Fetch today's chains, return candidate rows; save them and fill yesterday's next-day open interest.
    Returns (rows, stats). Raises SourceUnavailable if the source refuses automated requests."""
    http = http or Http(BROWSER_UA, cancel, rps=CBOE_RPS)
    probe_options_source(http, tickers)
    stats = {"tickers": len(tickers), "ok": 0, "missing": [], "session": "", "contracts": 0}
    out: list = []
    oi_by_ticker: dict = {}
    sessions: dict = {}
    done = 0
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = {ex.submit(fetch_chain, http, t): t for t in tickers}
        try:
            for fut in as_completed(futs):
                t = futs[fut]
                done += 1
                try:
                    chain = fut.result()
                except Cancelled:
                    raise
                except Exception as exc:          # one bad ticker shouldn't stop the scan
                    log(f"{t}: {exc.__class__.__name__}")
                    chain = None
                if progress:
                    progress(done, len(tickers), t)
                if not chain or not chain["session"]:
                    stats["missing"].append(t)
                    continue
                stats["ok"] += 1
                rows, oi_map = contract_rows(chain, t)
                stats["contracts"] += len(rows)
                sessions[chain["session"]] = sessions.get(chain["session"], 0) + 1
                oi_by_ticker[t] = (chain["session"], oi_map)
                out.extend(expand_row(r) for r in rows if is_candidate(r))
        except Cancelled:
            for f in futs:
                f.cancel()
            raise
    if not sessions:
        return [], stats
    session = max(sessions, key=lambda s: (sessions[s], s))
    stats["session"] = session
    out = [r for r in out if r["day"] == session]
    # A chain fetched on a later date than its session (evening after midnight, weekend, next morning) may
    # already show the next day's open interest, which would hide how new the volume was. Such a snapshot
    # never replaces a saved one and isn't used for next-day open interest.
    fresh = now_eastern().date().isoformat() == session
    stats["fresh"] = fresh
    if store is not None and not fresh:
        if store.day_info(session):
            log(f"Market closed: using the snapshot saved on {short_date(session)}.")
        else:
            scanned = {t for t, (s, _) in oi_by_ticker.items() if s == session}
            store.save_day(session, out, 0.0, "late", len(scanned), replace_tickers=scanned)
            log(f"Saved {short_date(session)} from a later fetch; open interest may already include that day.")
        return out, stats
    if store is not None:
        scanned = {t for t, (s, _) in oi_by_ticker.items() if s == session}
        store.save_day(session, out, time.time(), "local", len(scanned), replace_tickers=scanned)
        prev = prev_weekday(dt.date.fromisoformat(session)).isoformat()
        info_days = [d for d in store.days() if d < session]
        if info_days and info_days[-1] >= (dt.date.fromisoformat(session) - dt.timedelta(days=4)).isoformat():
            prev = info_days[-1]
            want = set(store.contracts_on(prev, scanned))
            noi = {}
            for t in scanned:
                for c, oi in oi_by_ticker[t][1].items():
                    if c in want:
                        noi[c] = oi
            n = store.set_next_oi(prev, noi)
            if n:
                log(f"Filled next-day open interest for {n} contracts from {short_date(prev)}.")
    return out, stats


def option_history(store: Store, days: int, end: str | None = None, tickers: set | None = None) -> list[dict]:
    """Stored rows for the last `days` trading days that have snapshots, up to `end`."""
    have = [d for d in store.days() if end is None or d <= end]
    pick = have[-days:] if days > 0 else have
    if not pick:
        return []
    return store.load_rows(pick[0], pick[-1], tickers)


# ----------------------------------------------------------------------------
# STOCKS: unusual volume from Yahoo daily bars
# ----------------------------------------------------------------------------
def parse_yahoo_ohlcv(raw: bytes) -> list | None:
    """Yahoo v8 chart JSON -> [(iso, open, high, low, close, volume), ...] oldest first."""
    try:
        res = json.loads(raw)["chart"]["result"]
    except (ValueError, KeyError, TypeError):
        return None
    if not res:
        return None
    r = res[0]
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    ts = r.get("timestamp") or []
    meta = r.get("meta") or {}
    off = meta.get("gmtoffset") or 0
    bars = []
    for i, t in enumerate(ts):
        try:
            o, h, lo, c, v = (q.get(k)[i] for k in ("open", "high", "low", "close", "volume"))
        except (TypeError, IndexError):
            continue
        if c is None and i == len(ts) - 1 and t is not None:
            # Yahoo leaves today's close empty until the day is finalized: use the latest regular-market price
            mt = meta.get("regularMarketTime")
            if mt and dt.datetime.fromtimestamp(mt + off, dt.timezone.utc).date() == \
                    dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date():
                c = _f(meta.get("regularMarketPrice"))
                if v is None:
                    v = _f(meta.get("regularMarketVolume"))
        if None in (t, c, v) or not c:
            continue
        o, h, lo = o or c, h or c, lo or c
        d = dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date().isoformat()
        if bars and bars[-1][0] == d:
            bars[-1] = (d, float(o), float(h), float(lo), float(c), float(v))
        else:
            bars.append((d, float(o), float(h), float(lo), float(c), float(v)))
    return bars or None


def yahoo_bars(http: Http, store: Store | None, ticker: str, rng: str = "6mo") -> list | None:
    sym = yahoo_symbol(ticker)
    if not sym:
        return None
    key = f"yahoo:{sym}:{rng}"
    if store is not None:
        cached = store.get_blob(key, max_age=3 * 3600)
        if cached:
            return json.loads(cached)
    for host in ("query1", "query2"):
        try:
            raw = http.get(YAHOO_URL.format(host=host, sym=urllib.parse.quote(sym), rng=rng), retries=2)
        except NotFound:
            return None
        except Cancelled:
            raise
        except Exception:
            continue
        bars = parse_yahoo_ohlcv(raw)
        if bars:
            if store is not None:
                store.put_blob(key, json.dumps(bars).encode())
            return bars
    return None


def stock_events(ticker: str, bars: list, start: str, end: str, min_rel: float = 3.0,
                 min_dollar: float = 20e6, min_price: float = 1.0) -> list[dict]:
    out = []
    if not bars:
        return out
    last_close = bars[-1][4]
    for i in range(20, len(bars)):
        d, o, h, lo, c, v = bars[i]
        if not (start <= d <= end) or c < min_price:
            continue
        base = [b[5] for b in bars[i - 20:i] if b[5] > 0]
        if len(base) < 15:
            continue
        avg = sum(base) / len(base)
        if avg <= 0:
            continue
        rel = v / avg
        dollar = v * c
        if rel < min_rel or dollar < min_dollar:
            continue
        pc = bars[i - 1][4]
        rngw = h - lo
        clv = (c - lo) / rngw if rngw > 0 else 0.5
        chg = (c / pc - 1) * 100 if pc else None
        gap = (o / pc - 1) * 100 if pc else None
        hi52 = max(b[2] for b in bars[max(0, i - 251):i + 1])
        out.append({
            "kind": "stk", "id": f"{d}:{ticker}", "ticker": ticker, "day": d, "close": c, "volume": v, "avg_vol": avg,
            "rel": rel, "dollar": dollar, "avg_dollar": avg * c, "chg": chg, "gap": gap, "clv": clv,
            "since": (last_close / c - 1) * 100 if c else None, "off_high": (c / hi52 - 1) * 100 if hi52 else None,
            "direction": ("Buying" if (chg or 0) > 0 and clv >= 0.6 else
                          "Selling" if (chg or 0) < 0 and clv <= 0.4 else "Mixed"),
        })
    return out


def stock_factors(r: dict) -> list[tuple[int, str]]:
    f = []
    rel = r["rel"]
    txt = f"Volume {rel:.1f}× its 20-day average"
    for floor, pts in ((10, 25), (5, 18), (3, 10), (2, 4)):
        if rel >= floor:
            f.append((pts, txt))
            break
    chg, clv = r.get("chg") or 0, r.get("clv", 0.5)
    if chg > 0 and clv >= 0.7:
        f.append((10, "Closed up, near the day's high: buying pressure"))
    elif chg < 0 and clv <= 0.3:
        f.append((-10, "Closed down, near the day's low: selling pressure"))
    if abs(chg) < 2 and rel >= 3:
        f.append((6, f"Heavy volume with little price change ({chg:+.1f}%): quiet accumulation or distribution"))
    elif chg >= 5:
        f.append((4, f"Price up {chg:.1f}%"))
    if (r.get("gap") or 0) >= 5:
        f.append((-4, f"Opened {r['gap']:.0f}% higher: likely news or earnings, not quiet buying"))
    d = r["dollar"]
    for floor, pts in ((1e9, 6), (1e8, 4), (2e7, 2)):
        if d >= floor:
            f.append((pts, f"{fmt_compact(d)} traded"))
            break
    if (r.get("repeat_days") or 1) >= 2:
        f.append((6, f"{r['repeat_days']} heavy-volume days in the period"))
    if r["ticker"] in INDEX_PRODUCTS:
        f.append((-10, "Index fund: volume is mostly hedging and trading"))
    return f


def finalize_stocks(rows: list[dict]) -> list[dict]:
    cnt: dict = {}
    for r in rows:
        cnt[r["ticker"]] = cnt.get(r["ticker"], 0) + 1
    for r in rows:
        r["repeat_days"] = cnt[r["ticker"]]
        facts = stock_factors(r)
        r["score"] = max(0, min(100, 30 + sum(p for p, _ in facts)))
        r["why"] = [f"{p:+d} {t}" for p, t in facts]
    return rows


def all_us_tickers(http_sec: Http, store: Store) -> list[str]:
    raw = store.get_blob("sec:tickers_exchange", max_age=3 * 86400)
    if raw is None:
        raw = http_sec.get(f"{SEC_WWW}/files/company_tickers_exchange.json")
        store.put_blob("sec:tickers_exchange", raw)
    doc = json.loads(raw)
    fields = doc.get("fields") or []
    ti, ei = fields.index("ticker"), fields.index("exchange")
    out = []
    for row in doc.get("data") or []:
        t, ex = str(row[ti] or "").upper(), str(row[ei] or "")
        if ex in ("NYSE", "Nasdaq", "CBOE") and re.fullmatch(r"[A-Z]{1,5}(?:-[A-Z])?", t) and t not in out:
            out.append(t)
    return out


def stock_scan(tickers: list[str], start: str, end: str, store: Store | None, cancel: threading.Event | None = None,
               min_rel: float = 3.0, min_dollar: float = 20e6, min_price: float = 1.0, log=print, progress=None,
               http: Http | None = None) -> tuple[list, dict]:
    http = http or Http(BROWSER_UA, cancel, rps=YAHOO_RPS)
    days_back = (dt.date.today() - dt.date.fromisoformat(start)).days
    rng = "6mo" if days_back <= 120 else ("1y" if days_back <= 300 else "2y")
    rows, stats, done = [], {"tickers": len(tickers), "ok": 0, "missing": [], "last_day": ""}, 0
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = {ex.submit(yahoo_bars, http, store, t, rng): t for t in tickers}
        try:
            for fut in as_completed(futs):
                t = futs[fut]
                done += 1
                try:
                    bars = fut.result()
                except Cancelled:
                    raise
                except Exception as exc:
                    log(f"{t}: {exc.__class__.__name__}")
                    bars = None
                if progress:
                    progress(done, len(tickers), t)
                if not bars:
                    stats["missing"].append(t)
                    continue
                stats["ok"] += 1
                if bars[-1][0] <= end:
                    stats["last_day"] = max(stats["last_day"], bars[-1][0])
                rows.extend(stock_events(t, bars, start, end, min_rel, min_dollar, min_price))
        except Cancelled:
            for f in futs:
                f.cancel()
            raise
    return finalize_stocks(rows), stats


# ----------------------------------------------------------------------------
# STAKES: SEC Schedule 13D / 13G (5%+ owners)
# ----------------------------------------------------------------------------
STAKE_FORMS = {"SC 13D": "13D", "SC 13D/A": "13D/A", "SC 13G": "13G", "SC 13G/A": "13G/A",
               "SCHEDULE 13D": "13D", "SCHEDULE 13D/A": "13D/A", "SCHEDULE 13G": "13G", "SCHEDULE 13G/A": "13G/A"}


def daily_stake_index(http: Http, store: Store, day: dt.date) -> list | None:
    """[(form, fname, filed iso)] of 13D/13G filings in EDGAR's daily index. None = no index that day."""
    key = f"stakeidx:{day:%Y%m%d}"
    cached = store.get_blob(key)
    if cached is not None:
        return json.loads(cached)
    qtr = (day.month - 1) // 3 + 1
    try:
        raw = http.get(f"{SEC_WWW}/Archives/edgar/daily-index/{day.year}/QTR{qtr}/master.{day:%Y%m%d}.idx")
    except NotFound:
        return None
    seen, out = set(), []
    for line in raw.decode("latin-1").splitlines():
        parts = line.split("|")
        if len(parts) != 5:
            continue
        _cik, _name, form, filed, fname = (p.strip() for p in parts)
        if form.upper() not in STAKE_FORMS or not fname.startswith("edgar/") or fname in seen:
            continue
        seen.add(fname)
        if re.fullmatch(r"\d{8}", filed):
            filed = f"{filed[:4]}-{filed[4:6]}-{filed[6:]}"
        out.append([STAKE_FORMS[form.upper()], fname, filed])
    if day < dt.date.today():
        store.put_blob(key, json.dumps(out).encode())
    return out


def _section(text: str, name: str) -> str:
    m = re.search(name + r":\s*\n(.*?)(?=\n[A-Z][A-Z \-]+:\s*\n|\n</SEC-HEADER>|\Z)", text, re.S)
    return m.group(1) if m else ""


def _strip_html(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = s.replace("&nbsp;", " ").replace("&#160;", " ").replace("&amp;", "&").replace("&#37;", "%")
    return re.sub(r"\s+", " ", s)


def parse_stake_submission(raw: bytes) -> dict:
    """SEC full-submission .txt of a 13D/13G -> subject, filer, percent of class and shares (best effort)."""
    text = raw.decode("utf-8", "replace")
    head = text.split("</SEC-HEADER>", 1)[0]
    rec: dict = {}
    m = re.search(r"CONFORMED SUBMISSION TYPE:\s*(.+)", head)
    rec["form"] = STAKE_FORMS.get(m.group(1).strip().upper(), m.group(1).strip()) if m else ""
    m = re.search(r"FILED AS OF DATE:\s*(\d{8})", head)
    rec["filed"] = f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]}" if m else ""
    for key, sec in (("subject", "SUBJECT COMPANY"), ("filer", "FILED BY")):
        s = _section(head, sec)
        nm = re.search(r"CONFORMED NAME:\s*(.+)", s)
        ck = re.search(r"CENTRAL INDEX KEY:\s*(\d+)", s)
        rec[key] = nm.group(1).strip() if nm else ""
        rec[key + "_cik"] = int(ck.group(1)) if ck else None
    body = text.split("</SEC-HEADER>", 1)[-1]
    pcts = []
    for tag, val in re.findall(r"<((?:\w+:)?\w*[Pp]ercent\w*)>\s*([0-9]+(?:\.[0-9]+)?)\s*%?\s*</", body):
        x = _f(val)
        if x is not None and 0 < x <= 100:
            pcts.append(x)
    shares = []
    for tag, val in re.findall(r"<((?:\w+:)?\w*[Aa]ggregateAmount\w*)>\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*</", body):
        x = _f(val.replace(",", ""))
        if x:
            shares.append(x)
    if not pcts or not shares:
        plain = _strip_html(body[:400_000])
        if not pcts:
            for m in re.finditer(r"percent\s+of\s+class\s+represented\s+by\s+amount\s+in\s+row\s*\(?\s*\d{1,2}\s*\)?"
                                 r"[^0-9%]{0,80}?([0-9]{1,3}(?:\.[0-9]+)?)\s*%", plain, re.I):
                x = _f(m.group(1))
                if x is not None and 0 < x <= 100:
                    pcts.append(x)
        if not shares:
            for m in re.finditer(r"aggregate\s+amount\s+beneficially\s+owned\s+by\s+each\s+reporting\s+person"
                                 r"[^0-9]{0,80}([0-9][0-9,]{2,})", plain, re.I):
                x = _f(m.group(1).replace(",", ""))
                if x:
                    shares.append(x)
    rec["pct"] = max(pcts) if pcts else None
    rec["shares"] = max(shares) if shares else None
    return rec


def load_ticker_map(http_sec: Http, store: Store) -> dict:
    raw = store.get_blob("sec:company_tickers", max_age=3 * 86400)
    if raw is None:
        raw = http_sec.get(f"{SEC_WWW}/files/company_tickers.json")
        store.put_blob("sec:company_tickers", raw)
    out = {}
    for v in json.loads(raw).values():
        out.setdefault(int(v["cik_str"]), str(v["ticker"]).upper())
    return out


def stake_link(fname: str) -> tuple[str, str]:
    m = re.match(r"edgar/data/(\d+)/([\d-]+)\.txt$", fname)
    if not m:
        return "", ""
    cik, acc = m.group(1), m.group(2)
    return acc, f"{SEC_WWW}/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{acc}-index.htm"


def stake_factors(r: dict) -> list[tuple[int, str]]:
    f = []
    form = r["form"]
    base = {"13D": (25, "New 13D: a 5%+ owner who may push for changes"),
            "13D/A": (5, "13D amendment: an activist's stake changed"),
            "13G": (5, "New 13G: a passive 5%+ stake"),
            "13G/A": (-10, "13G amendment (passive holder update)")}[form] if form in (
        "13D", "13D/A", "13G", "13G/A") else (0, form)
    f.append(base)
    pct = r.get("pct")
    if pct is not None:
        if pct >= 20:
            f.append((12, f"Owns {pct:g}% of the company"))
        elif pct >= 10:
            f.append((8, f"Owns {pct:g}% of the company"))
        elif pct < 5 and form.endswith("/A"):
            f.append((-8, f"Down to {pct:g}% (below 5%: exiting)"))
    filer = r.get("filer") or ""
    if PASSIVE_FILERS.search(filer):
        f.append((-15, "Large index or passive manager"))
    elif filer and not ENTITY_RE.search(filer):
        f.append((5, "Filed by an individual"))
    return f


def finalize_stakes(rows: list[dict]) -> list[dict]:
    for r in rows:
        facts = stake_factors(r)
        r["score"] = max(0, min(100, 40 + sum(p for p, _ in facts)))
        r["why"] = [f"{p:+d} {t}" for p, t in facts]
    return rows


def stake_scan(start: dt.date, end: dt.date, user_agent: str, store: Store, forms: set | None = None,
               listed_only: bool = True, cancel: threading.Event | None = None, log=print, progress=None,
               http: Http | None = None) -> tuple[list, dict]:
    forms = forms or {"13D", "13D/A", "13G"}
    http = http or Http(user_agent, cancel, rps=SEC_RPS)
    tmap = load_ticker_map(http, store)
    entries = []
    d = start
    while d <= end:
        if d.weekday() < 5:
            idx = daily_stake_index(http, store, d)
            if idx:
                entries += [e for e in idx if e[0] in forms]
        d += dt.timedelta(days=1)
    log(f"{len(entries)} Schedule 13D/13G filings to read.")
    stats = {"filings": len(entries), "read": 0}
    rows, todo = [], []
    for form, fname, filed in entries:
        acc, link = stake_link(fname)
        rec = store.get_stake(acc) if acc else None
        if rec is None:
            todo.append((form, fname, filed, acc, link))
        else:
            rows.append(rec)

    def fetch(item):
        form, fname, filed, acc, link = item
        try:
            rec = parse_stake_submission(http.get(f"{SEC_WWW}/Archives/{fname}"))
        except NotFound:
            return None
        rec.update({"form": rec.get("form") or form, "filed": rec.get("filed") or filed, "acc": acc, "link": link})
        return rec

    done = len(rows)
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = [ex.submit(fetch, it) for it in todo]
        try:
            for fut in as_completed(futs):
                done += 1
                rec = fut.result()
                if progress:
                    progress(done, len(entries), "")
                if rec:
                    store.put_stake(rec["acc"], rec)
                    rows.append(rec)
        except Cancelled:
            for f in futs:
                f.cancel()
            raise
    out = []
    for rec in rows:
        r = dict(rec)
        r["kind"] = "stake"
        r["id"] = r.get("acc", "")
        r["day"] = r.get("filed", "")
        r["ticker"] = tmap.get(r.get("subject_cik") or -1, "")
        if listed_only and not r["ticker"]:
            continue
        out.append(r)
    stats["read"] = len(out)
    return finalize_stakes(out), stats


# ----------------------------------------------------------------------------
# Push notifications (ntfy.sh: free app for iPhone and Android, no account)
# ----------------------------------------------------------------------------
def send_ntfy(topic: str, title: str, message: str, click: str = "", priority: int = 3, tags: str = "",
              server: str = "https://ntfy.sh", timeout: float = 20) -> bool:
    if not topic:
        return False

    def hdr(v: str) -> str:              # HTTP headers must be latin-1
        return v.encode("latin-1", "replace").decode("latin-1")

    headers = {"Title": hdr(title), "Priority": str(priority), "User-Agent": f"FlowScanner/{APP_VERSION}"}
    if tags:
        headers["Tags"] = tags
    if click:
        headers["Click"] = click
    req = urllib.request.Request(f"{server.rstrip('/')}/{urllib.parse.quote(topic)}",
                                 data=message.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


# ----------------------------------------------------------------------------
# CSV
# ----------------------------------------------------------------------------
OPTION_CSV = ["day", "ticker", "score", "sentiment", "cp", "expiry", "strike", "dte", "volume", "oi", "ratio",
              "next_oi", "price", "bid", "ask", "lean", "premium", "under", "otm", "iv", "delta", "contract", "why"]
STOCK_CSV = ["day", "ticker", "score", "direction", "close", "chg", "volume", "avg_vol", "rel", "dollar", "clv",
             "gap", "since", "off_high", "why"]
STAKE_CSV = ["filed", "ticker", "score", "form", "subject", "filer", "pct", "shares", "link", "why"]


def write_csv(path: str, rows: list, cols: list) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            out = []
            for c in cols:
                v = r.get(c)
                if c == "why":
                    v = "; ".join(v or [])
                elif isinstance(v, float):
                    v = round(v, 4)
                out.append("" if v is None else v)
            w.writerow(out)


# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------
def run_cli(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="flow_engine.py", description=APP_NAME + " (command line)")
    sub = ap.add_subparsers(dest="what", required=True)
    o = sub.add_parser("options", help="unusual option volume (CBOE chains + saved history)")
    o.add_argument("--days", type=int, default=1, help="trading days to show (history + today)")
    o.add_argument("--tickers", default="", help="extra tickers (comma/space separated)")
    o.add_argument("--only", action="store_true", help="scan only --tickers, not the default list")
    o.add_argument("--no-live", action="store_true", help="don't fetch today's chains; history only")
    o.add_argument("--no-sync", action="store_true", help="don't download cloud history from GitHub")
    o.add_argument("--repo", default=DATA_REPO)
    o.add_argument("--min-premium", type=float, default=250_000)
    o.add_argument("--min-volume", type=int, default=500)
    o.add_argument("--min-ratio", type=float, default=2.0)
    o.add_argument("--max-dte", type=int, default=0)
    o.add_argument("--min-score", type=int, default=60)
    o.add_argument("--csv")
    s = sub.add_parser("stocks", help="unusual stock volume (Yahoo daily bars)")
    s.add_argument("--days", type=int, default=5)
    s.add_argument("--tickers", default="")
    s.add_argument("--only", action="store_true")
    s.add_argument("--min-rel", type=float, default=3.0)
    s.add_argument("--min-dollar", type=float, default=20e6)
    s.add_argument("--csv")
    k = sub.add_parser("stakes", help="SEC Schedule 13D/13G filings")
    k.add_argument("--days", type=int, default=14, help="calendar days back")
    k.add_argument("--ua", required=True, help='your name and email for SEC, e.g. "Pat Smith pat@gmail.com"')
    k.add_argument("--with-13g-amendments", action="store_true")
    k.add_argument("--csv")
    a = ap.parse_args(argv)
    store = Store()
    log = lambda m: print(m, flush=True)   # noqa: E731
    try:
        if a.what == "options":
            tickers = parse_tickers(a.tickers) if a.only else DEFAULT_TICKERS + [
                t for t in parse_tickers(a.tickers) if t not in DEFAULT_TICKERS]
            http = Http(BROWSER_UA, rps=CBOE_RPS)
            today = dt.date.today().isoformat()
            if not a.no_sync:
                try:
                    sync_history(Http(BROWSER_UA, rps=4), store, a.repo, "2000-01-01", today, log)
                except Exception as exc:
                    log(f"Cloud history unavailable: {exc}")
            end = None
            if not a.no_live:
                log(f"Fetching {len(tickers)} option chains from CBOE...")
                try:
                    _, st = live_option_scan(tickers, store, log=log, http=http)
                    log(f"Session {st['session']}: {st['ok']} chains, {st['contracts']:,} traded contracts.")
                    end = st["session"] or None
                except SourceUnavailable as exc:
                    log(str(exc))
            rows = finalize_options(option_history(store, a.days, end, set(tickers)))
            rows = [r for r in rows if default_option_filter(r, a.min_premium, a.min_volume, a.min_ratio, a.max_dte,
                                                             min_score=a.min_score)]
            rows.sort(key=lambda r: (-r["score"], -r["premium"]))
            for r in rows[:40]:
                print(f"{r['day']}  {r['score']:>3}  {r['ticker']:<6} {r['sentiment']:<8} {option_summary(r)}")
            print(f"{len(rows)} unusual contracts.")
            if a.csv:
                write_csv(a.csv, rows, OPTION_CSV)
        elif a.what == "stocks":
            tickers = parse_tickers(a.tickers) if a.only else DEFAULT_TICKERS + [
                t for t in parse_tickers(a.tickers) if t not in DEFAULT_TICKERS]
            end = dt.date.today()
            start = weekdays_back(end, a.days)
            rows, st = stock_scan(tickers, start.isoformat(), end.isoformat(), store, min_rel=a.min_rel,
                                  min_dollar=a.min_dollar, log=log)
            rows.sort(key=lambda r: (-r["score"], -r["rel"]))
            for r in rows[:40]:
                print(f"{r['day']}  {r['score']:>3}  {r['ticker']:<6} {r['direction']:<7} {r['rel']:.1f}x avg, "
                      f"{fmt_compact(r['dollar'])}, {fmt_pct(r['chg'])}")
            print(f"{len(rows)} heavy-volume days ({st['ok']} of {st['tickers']} tickers had data).")
            if a.csv:
                write_csv(a.csv, rows, STOCK_CSV)
        else:
            end = dt.date.today()
            forms = {"13D", "13D/A", "13G"} | ({"13G/A"} if a.with_13g_amendments else set())
            rows, st = stake_scan(end - dt.timedelta(days=a.days), end, a.ua, store, forms, log=log)
            rows.sort(key=lambda r: (-r["score"], r["day"]))
            for r in rows[:40]:
                pct = f"{r['pct']:g}%" if r.get("pct") is not None else "?"
                print(f"{r['day']}  {r['score']:>3}  {r['ticker']:<6} {r['form']:<6} {pct:>6}  {r['filer'][:40]}")
            print(f"{len(rows)} filings.")
            if a.csv:
                write_csv(a.csv, rows, STAKE_CSV)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:]))
