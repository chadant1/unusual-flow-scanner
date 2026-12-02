"""Offline tests: mocked CBOE, Yahoo and SEC responses.  python tests/test_engine.py"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ["FLOWSCANNER_HOME"] = tempfile.mkdtemp(prefix="flowtest_")
import flow_engine as E  # noqa: E402

PASSED = []


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    PASSED.append(msg)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
TODAY = E.now_eastern().date()
SESSION = TODAY.isoformat()
EXP1 = TODAY + dt.timedelta(days=17)
EXP2 = TODAY + dt.timedelta(days=400)


def occ(root, exp, cp, strike):
    return f"{root}{exp:%y%m%d}{cp}{int(round(strike * 1000)):08d}"


def contract(sym, vol, oi, bid, ask, last, when=SESSION):
    return {"option": sym, "bid": bid, "bid_size": 10, "ask": ask, "ask_size": 10, "iv": 0.45, "open_interest": oi,
            "volume": vol, "delta": 0.3, "gamma": 0.01, "theta": -0.05, "rho": 0.01, "vega": 0.1, "theo": last,
            "change": 0.1, "open": last, "high": last, "low": last, "tick": "up", "last_trade_price": last,
            "last_trade_time": f"{when}T15:59:00", "percent_change": 5.0, "prev_day_close": last}


def chain(symbol, price, options):
    return json.dumps({"timestamp": f"{SESSION} 16:15:00", "data": {
        "symbol": symbol, "current_price": price, "close": price, "prev_day_close": price, "iv30": 40,
        "volume": 1_000_000, "options": options}}).encode()


ACME_C = occ("ACME", EXP1, "C", 110)          # 5,000 new contracts at the ask: textbook unusual
ACME_C2 = occ("ACME", EXP1, "C", 115)
ACME_C3 = occ("ACME", EXP1, "C", 120)
ACME_P = occ("ACME", EXP1, "P", 90)           # sold at the bid, under open interest
ACME_LEAP = occ("ACME", EXP2, "C", 60)        # deep ITM leap
ACME_SMALL = occ("ACME", EXP1, "C", 105)      # too small to keep
CHAINS = {
    "ACME": chain("ACME", 100.0, [
        contract(ACME_C, 5000, 0, 2.00, 2.10, 2.10),
        contract(ACME_C2, 3000, 400, 1.20, 1.30, 1.30),
        contract(ACME_C3, 2500, 300, 0.80, 0.90, 0.90),
        contract(ACME_P, 800, 5000, 1.00, 1.20, 1.00),
        contract(ACME_LEAP, 300, 50, 45.0, 46.0, 45.5),
        contract(ACME_SMALL, 50, 10, 3.0, 3.1, 3.1),
        contract(occ("ACME", EXP1, "C", 130), 0, 900, 0.1, 0.2, 0.15),
    ]),
    "SPY": chain("SPY", 600.0, [contract(occ("SPY", EXP1, "P", 570), 40000, 10000, 2.0, 2.05, 2.05)]),
}

FETCHED = []
BLOCK = {"cboe": False}


class FakeHttp:
    def __init__(self, *a, **k):
        self.cancel = k.get("cancel")
        self.requests = 0

    def get(self, url, retries=3, headers=None):
        FETCHED.append(url)
        if "cdn.cboe.com" in url:
            if BLOCK["cboe"]:
                raise E.AccessDenied("403 Forbidden: " + url)
            sym = url.rsplit("/", 1)[1].split(".json")[0]
            if sym in CHAINS:
                return CHAINS[sym]
            raise E.NotFound(url)
        if "finance.yahoo.com" in url:
            sym = url.split("/chart/")[1].split("?")[0]
            if sym in YAHOO:
                return YAHOO[sym]
            raise E.NotFound(url)
        if "raw.githubusercontent.com" in url:
            path = url.split(f"/{E.DATA_BRANCH}/", 1)[1].split("?")[0]
            if path in GITHUB:
                return GITHUB[path]
            raise E.NotFound(url)
        if "sec.gov" in url:
            for k, v in SEC.items():
                if url.endswith(k):
                    return v
            raise E.NotFound(url)
        raise AssertionError("unexpected url " + url)


# Yahoo: 60 quiet sessions then one 8x-volume up day closing near the high
def yahoo_doc(days):
    ts, o, h, lo, c, v = [], [], [], [], [], []
    d = TODAY - dt.timedelta(days=100)
    price = 50.0
    while len(ts) < days:
        if d.weekday() < 5:
            ts.append(int(dt.datetime(d.year, d.month, d.day, 14, 30, tzinfo=dt.timezone.utc).timestamp()))
            o.append(price), h.append(price * 1.01), lo.append(price * 0.99), c.append(price), v.append(1_000_000)
        d += dt.timedelta(days=1)
    i = len(ts) - 3
    o[i], h[i], lo[i], c[i], v[i] = 50.0, 54.2, 49.8, 54.0, 8_000_000
    return json.dumps({"chart": {"result": [{"meta": {"gmtoffset": -18000}, "timestamp": ts,
                                             "indicators": {"quote": [{"open": o, "high": h, "low": lo,
                                                                       "close": c, "volume": v}]}}]}}).encode()


YAHOO = {"ACME": yahoo_doc(70)}
GITHUB: dict = {}

SEC_HEADER = """<SEC-DOCUMENT>0000950170-26-000111.txt : {filed}
<SEC-HEADER>0000950170-26-000111.hdr.sgml : {filed}
ACCESSION NUMBER:\t\t0000950170-26-000111
CONFORMED SUBMISSION TYPE:\t{form}
PUBLIC DOCUMENT COUNT:\t\t1
FILED AS OF DATE:\t\t{filed}

SUBJECT COMPANY:\t

\tCOMPANY DATA:\t
\t\tCOMPANY CONFORMED NAME:\t\t\tACME CORP
\t\tCENTRAL INDEX KEY:\t\t\t0000111111
\t\tSTANDARD INDUSTRIAL CLASSIFICATION:\tSERVICES [7372]

FILED BY:\t\t

\tCOMPANY DATA:\t
\t\tCOMPANY CONFORMED NAME:\t\t\t{filer}
\t\tCENTRAL INDEX KEY:\t\t\t0000222222
</SEC-HEADER>
"""
D0 = TODAY - dt.timedelta(days=(TODAY.weekday() - 2) % 7 or 7)        # a recent Wednesday
SEC = {
    "/files/company_tickers.json": json.dumps({"0": {"cik_str": 111111, "ticker": "ACME", "title": "Acme"}}).encode(),
    f"master.{D0:%Y%m%d}.idx": (
        "Description: Daily Index\n\nCIK|Company Name|Form Type|Date Filed|File Name\n----\n"
        f"111111|ACME CORP|SCHEDULE 13D|{D0:%Y%m%d}|edgar/data/111111/0000950170-26-000111.txt\n"
        f"222222|PAT SMITH|SCHEDULE 13D|{D0:%Y%m%d}|edgar/data/111111/0000950170-26-000111.txt\n"
        f"111111|ACME CORP|SC 13G/A|{D0:%Y%m%d}|edgar/data/111111/0000950170-26-000222.txt\n"
        f"333333|OTHER CO|4|{D0:%Y%m%d}|edgar/data/333333/0000950170-26-000333.txt\n").encode(),
    "0000950170-26-000111.txt": (SEC_HEADER.format(filed=f"{D0:%Y%m%d}", form="SCHEDULE 13D", filer="SMITH PAT")
                                 + "<DOCUMENT><TYPE>SCHEDULE 13D<TEXT><XML><edgarSubmission><formData>"
                                 "<reportingPersons><reportingPersonInfo><aggregateAmountOwned>1,250,000"
                                 "</aggregateAmountOwned><percentOfClass>12.4</percentOfClass>"
                                 "</reportingPersonInfo></reportingPersons></formData></edgarSubmission>"
                                 "</XML></TEXT></DOCUMENT>").encode(),
    "0000950170-26-000222.txt": (SEC_HEADER.format(filed=f"{D0:%Y%m%d}", form="SC 13G/A",
                                                   filer="VANGUARD GROUP INC")
                                 + "<DOCUMENT><TEXT><html><p>11. Percent of Class Represented by Amount in Row (9)"
                                 "</p><p>&nbsp;6.1%</p><p>Aggregate Amount Beneficially Owned by Each Reporting "
                                 "Person</p><p>612,000</p></html></TEXT></DOCUMENT>").encode(),
}

# ---------------------------------------------------------------------------
# 1. Parsing
# ---------------------------------------------------------------------------
check(E.parse_occ("AAPL261218C00150000") == ("AAPL", dt.date(2026, 12, 18), "C", 150.0), "OCC symbol parses")
check(E.parse_occ("SPXW261218P05800500")[3] == 5800.5, "OCC fractional strike")
check(E.parse_occ("BRK.B261218C00450000")[0] == "BRK.B", "OCC root with a dot")
check(E.parse_occ("junk") is None, "bad OCC symbol rejected")
check(E.cboe_symbol("spx") == "_SPX" and E.cboe_symbol("AAPL") == "AAPL", "CBOE index symbols get an underscore")
check(E.yahoo_symbol("BRK.B") == "BRK-B" and E.yahoo_symbol("VIX") == "^VIX", "Yahoo symbols")
check(E.parse_tickers("$aapl, msft;nvda  aapl") == ["AAPL", "MSFT", "NVDA"], "ticker list parsing")

ch = E.parse_cboe_chain(CHAINS["ACME"])
check(ch["session"] == SESSION and ch["under"] == 100.0, "chain session and price")
rows, oi_map = E.contract_rows(ch, "ACME")
check(len(oi_map) == 7 and len(rows) == 6, "only traded contracts become rows")
r = next(x for x in rows if x["contract"] == ACME_C)
check(r["premium"] == 5000 * 2.10 * 100 and r["lean"] == "Ask" and r["otm"] == 10.0 and r["dte"] == 17,
      "premium, lean, moneyness and days to expiry")
cands = [x for x in rows if E.is_candidate(x)]
check(ACME_SMALL not in {x["contract"] for x in cands}, "tiny trades are not saved")
check(ACME_P not in {x["contract"] for x in cands}, "put sold under open interest is not saved")

# ---------------------------------------------------------------------------
# 2. Scoring
# ---------------------------------------------------------------------------
rows = E.finalize_options([E.expand_row(x) for x in cands])
by = {x["contract"]: x for x in rows}
big = by[ACME_C]
check(big["sentiment"] == "Bullish" and big["cluster"] == 3, "three bullish ACME contracts form a cluster")
check(big["score"] >= 85, f"new, at-the-ask, OTM, near-dated $1M call scores high ({big['score']})")
check(any("No open interest" in w for w in big["why"]), "why-list explains the score")
leap = by.get(ACME_LEAP)
check(leap is None or leap["score"] < big["score"] - 30, "deep ITM leap scores much lower")
check(not E.default_option_filter(E.finalize_options([E.expand_row(dict(x)) for x in E.contract_rows(ch, "ACME")[0] if x["contract"] == ACME_P])[0]),
      "put sold under open interest fails the default filter")
check(E.default_option_filter(big, min_score=80), "big call passes the default filter")
nxt = dict(big, next_oi=4800)
check(E.option_score(nxt)[0] >= big["score"], "open interest rising next day adds points")
closing = dict(big, oi=6000, next_oi=5000)
check(any("didn't rise" in w for w in E.option_score(closing)[1]), "open interest falling next day is flagged")
check(E.option_summary(big).startswith("5,000 × "), "summary line")

# ---------------------------------------------------------------------------
# 3. Live scan + history store + next-day open interest
# ---------------------------------------------------------------------------
store = E.Store()
yday = E.prev_weekday(TODAY).isoformat()
old = E.expand_row(dict(by[ACME_C2], day=yday, oi=100))
store.save_day(yday, [old], 1.0, "cloud", 1)
http = FakeHttp()
live, st = E.live_option_scan(["ACME", "SPY", "NOPE"], store, log=lambda m: None, http=http)
check(st["ok"] == 2 and st["missing"] == ["NOPE"] and st["session"] == SESSION, "live scan stats")
check(st["fresh"], "a same-day scan counts as fresh")
hist = store.load_rows(yday, SESSION)
check({x["day"] for x in hist} == {yday, SESSION}, "history holds yesterday and today")
y = next(x for x in hist if x["day"] == yday)
check(y["next_oi"] == 400, "yesterday's contract got today's open interest as next-day OI")
# a later, larger snapshot of the same day replaces the earlier one for that ticker
CHAINS["ACME"] = CHAINS["ACME"].replace(b'"volume": 5000', b'"volume": 7000')
E.live_option_scan(["ACME"], store, log=lambda m: None, http=http)
today_rows = [x for x in store.load_rows(SESSION, SESSION) if x["contract"] == ACME_C]
check(len(today_rows) == 1 and today_rows[0]["volume"] == 7000, "later snapshot replaces the earlier one")
check(any(x["ticker"] == "SPY" for x in store.load_rows(SESSION, SESSION)), "other tickers kept on partial rescan")
two = E.finalize_options(E.option_history(store, 2, SESSION))
check(len({x["day"] for x in two}) == 2, "option_history returns the last 2 snapshot days")

BLOCK["cboe"] = True
n_before = len(FETCHED)
try:
    E.live_option_scan(["ACME", "SPY"], store, log=lambda m: None, http=http)
    check(False, "blocked CBOE should raise")
except E.SourceUnavailable as exc:
    check("paused" in str(exc) and len(FETCHED) - n_before == 1, "a blocked CBOE is detected with one request")
BLOCK["cboe"] = False

# ---------------------------------------------------------------------------
# 4. Cloud day files + GitHub sync
# ---------------------------------------------------------------------------
blob = E.encode_day(SESSION, today_rows, 5e9, 2)
doc = E.decode_day(blob)
check(doc["day"] == SESSION and doc["rows"][0]["contract"] == ACME_C, "day file round trip")
store2 = E.Store(os.path.join(os.environ["FLOWSCANNER_HOME"], "two.sqlite3"))
GITHUB["options/index.json"] = json.dumps({"days": [{"day": SESSION, "ts": 5e9}, {"day": "2001-01-02", "ts": 1}]}).encode()
GITHUB[f"options/{SESSION}.json.gz"] = blob
n = E.sync_history(FakeHttp(), store2, "x/y", "2020-01-01", SESSION, log=lambda m: None)
check(n == 1 and store2.load_rows(SESSION, SESSION)[0]["volume"] == 7000, "sync downloads days in range")
check(E.sync_history(FakeHttp(), store2, "x/y", "2020-01-01", SESSION, log=lambda m: None) == 0,
      "sync skips days it already has")

# ---------------------------------------------------------------------------
# 5. Stocks
# ---------------------------------------------------------------------------
bars = E.parse_yahoo_ohlcv(YAHOO["ACME"])
check(len(bars) == 70 and bars[-1][4] == 50.0, "Yahoo OHLCV parse")
live_doc = json.loads(YAHOO["ACME"])
res0 = live_doc["chart"]["result"][0]
res0["indicators"]["quote"][0]["close"][-1] = None              # today's close not final yet
res0["meta"].update(regularMarketPrice=51.25, regularMarketTime=res0["timestamp"][-1] + 23400)
lbars = E.parse_yahoo_ohlcv(json.dumps(live_doc).encode())
check(len(lbars) == 70 and lbars[-1][4] == 51.25, "today's unfinished bar uses the latest market price")
srows, sst = E.stock_scan(["ACME", "NOPE"], (TODAY - dt.timedelta(days=10)).isoformat(), SESSION, store,
                          min_rel=3, min_dollar=1e6, http=FakeHttp(), log=lambda m: None)
check(len(srows) == 1 and sst["missing"] == ["NOPE"], "one heavy-volume day found")
s = srows[0]
check(round(s["rel"], 1) == 8.0 and s["direction"] == "Buying", "relative volume and direction")
check(any("buying pressure" in w for w in s["why"]) and s["score"] >= 60, f"stock score ({s['score']})")

# ---------------------------------------------------------------------------
# 6. 13D / 13G
# ---------------------------------------------------------------------------
krows, kst = E.stake_scan(D0, D0, "Test User tester@gmail.com", store, {"13D", "13D/A", "13G", "13G/A"},
                          http=FakeHttp(), log=lambda m: None)
check(kst["filings"] == 2, "index lists each filing once and skips other forms")
k = {x["form"]: x for x in krows}
check(k["13D"]["ticker"] == "ACME" and k["13D"]["pct"] == 12.4 and k["13D"]["shares"] == 1_250_000,
      "13D XML: ticker, percent and shares")
check(k["13D"]["filer"] == "SMITH PAT" and any("individual" in w for w in k["13D"]["why"]), "13D filer is a person")
check(k["13G/A"]["pct"] == 6.1 and k["13G/A"]["shares"] == 612000, "13G text: percent and shares")
check(k["13G/A"]["score"] < 30 < k["13D"]["score"], "passive 13G/A scores below an individual's 13D")
check(k["13D"]["link"].endswith("0000950170-26-000111-index.htm"), "SEC filing link")
cnt = len(FETCHED)
E.stake_scan(D0, D0, "Test User tester@gmail.com", store, {"13D", "13G/A"}, http=FakeHttp(), log=lambda m: None)
check(not any(".txt" in u for u in FETCHED[cnt:]), "parsed filings are cached")

# ---------------------------------------------------------------------------
# 7. Misc
# ---------------------------------------------------------------------------
check(E.now_eastern(dt.datetime(2026, 7, 1, 16, 0, tzinfo=dt.timezone.utc)).hour == 12, "EDT offset")
check(E.now_eastern(dt.datetime(2026, 12, 1, 16, 0, tzinfo=dt.timezone.utc)).hour == 11, "EST offset")
check(E.market_open_now(dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.timezone.utc)), "market open Tue 10 AM ET")
check(not E.market_open_now(dt.datetime(2026, 12, 5, 15, 0, tzinfo=dt.timezone.utc)), "market closed Saturday")
check(E.weekdays_back(dt.date(2026, 12, 1), 3) == dt.date(2026, 11, 27), "weekdays_back")
check(E.fmt_compact(1_234_567) == "$1.2M" and E.fmt_compact(250_000) == "$250K", "compact money")
out_csv = os.path.join(os.environ["FLOWSCANNER_HOME"], "o.csv")
E.write_csv(out_csv, two, E.OPTION_CSV)
check(open(out_csv, encoding="utf-8-sig").readline().startswith("day,ticker,score"), "CSV export")

print(f"OK - {len([p for p in PASSED if p])} checks passed")
