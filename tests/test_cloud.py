"""Offline test of the cloud collector: python tests/test_cloud.py [SITE_OUT]"""
import datetime as dt
import json
import os
import runpy
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
g = runpy.run_path(os.path.join(HERE, "test_engine.py"))
E, check = g["E"], g["check"]
fake = g["FakeHttp"]()
E.Http.get = lambda self, url, retries=3, headers=None: fake.get(url)
PUSHED = []
E.send_ntfy = lambda topic, title, message, click="", priority=3, tags="", server="": PUSHED.append(
    (topic, title, message, click, priority)) or True
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "cloud"))
import collect as C  # noqa: E402

C.E.send_ntfy = E.send_ntfy
work = tempfile.mkdtemp(prefix="cloud_")
data, site = os.path.join(work, "data"), (sys.argv[1] if len(sys.argv) > 1 else os.path.join(work, "site"))
os.environ.update({"NTFY_TOPIC": "test-topic", "SEC_CONTACT": "Test User tester@gmail.com", "EXTRA_TICKERS": "ACME",
                   "GITHUB_REPOSITORY": "someone/unusual-flow-scanner", "ALERT_MIN_SCORE": "80"})
os.environ.pop("GITHUB_OUTPUT", None)

# Yesterday's file already on the data branch: ACME 115C, which today's chain shows with OI 400
yday = E.prev_weekday(g["TODAY"]).isoformat()
old = E.expand_row(dict(store_row := {"ticker": "ACME", "contract": g["ACME_C2"], "cp": "C",
                                      "expiry": g["EXP1"].isoformat(), "strike": 115.0, "dte": 18, "volume": 3000,
                                      "oi": 100, "price": 1.2, "bid": 1.1, "ask": 1.2, "iv": 0.4, "delta": 0.3,
                                      "under": 98.0, "otm": 17.3, "premium": 360000, "lean": "Ask",
                                      "total_vol": 9000}, day=yday))
os.makedirs(os.path.join(data, "options"))
with open(os.path.join(data, "options", f"{yday}.json.gz"), "wb") as fh:
    fh.write(E.encode_day(yday, [old], 1000.0, 230))
with open(os.path.join(data, "options", "index.json"), "w") as fh:
    json.dump({"days": [{"day": yday, "ts": 1000.0}]}, fh)

# market hours check: intraday outside hours does nothing
real_now = E.now_eastern
E.now_eastern = lambda now=None: dt.datetime.combine(g["TODAY"], dt.time(20, 0))
check(C.main(["--mode", "intraday", "--data", data, "--site", site]) == 0 and not os.path.exists(site),
      "intraday run after hours does nothing")
E.now_eastern = lambda now=None: dt.datetime.combine(g["TODAY"], dt.time(11, 0))
C.E.now_eastern = E.now_eastern

check(C.main(["--mode", "intraday", "--data", data, "--site", site]) == 0, "intraday run succeeds")
idx = json.load(open(os.path.join(data, "options", "index.json")))
check([d["day"] for d in idx["days"]] == [yday, g["SESSION"]], "index lists yesterday and today")
ydoc = E.decode_day(open(os.path.join(data, "options", f"{yday}.json.gz"), "rb").read())
check(ydoc["rows"][0]["next_oi"] == 400, "yesterday's file gets next-day open interest")
check(next(d["ts"] for d in idx["days"] if d["day"] == yday) > 1000, "yesterday's timestamp bumped so apps re-download")
n1 = len(PUSHED)
check(n1 >= 1 and PUSHED[0][0] == "test-topic" and "ACME" in PUSHED[0][1], f"push alert sent ({PUSHED[:1]})")
check(PUSHED[0][3] == "https://someone.github.io/unusual-flow-scanner/", "tapping opens the phone page")
page = json.load(open(os.path.join(site, "data.json")))
check(page["session"] == g["SESSION"] and page["today"] and page["today"][0]["t"] == "ACME", "page lists today's ACME")
check(any(r["t"] == "ACME" for grp in page["repeat"] for r in grp["rows"]), "ACME shows as a repeat ticker")
check(os.path.exists(os.path.join(site, "index.html")) and os.path.exists(os.path.join(site, "icon-192.png")),
      "page files copied")

check(C.main(["--mode", "intraday", "--data", data, "--site", site]) == 0 and len(PUSHED) == n1,
      "the same contracts aren't pushed twice")

E.now_eastern = lambda now=None: dt.datetime.combine(g["TODAY"], dt.time(17, 20))
C.E.now_eastern = E.now_eastern
check(C.main(["--mode", "eod", "--data", data, "--site", site]) == 0, "after-close run succeeds")
check(any(p[1].startswith("Close ") for p in PUSHED[n1:]), "after-close digest pushed")
page = json.load(open(os.path.join(site, "data.json")))
check(page["stakes"] and page["stakes"][0]["t"] == "ACME", "13D on the page")
extra = json.load(open(os.path.join(data, "extra.json")))
check("stocks" in extra and os.path.exists(os.path.join(data, "state", "stakes.json")), "after-close extras saved")

# CBOE blocked: intraday does nothing; after-close still does stocks + 13D and explains the pause on the page
g["BLOCK"]["cboe"] = True
site2 = os.path.join(work, "site2")
E.now_eastern = lambda now=None: dt.datetime.combine(g["TODAY"], dt.time(11, 0))
C.E.now_eastern = E.now_eastern
check(C.main(["--mode", "intraday", "--data", data, "--site", site2]) == 0 and not os.path.exists(site2),
      "blocked options: intraday run changes nothing")
E.now_eastern = lambda now=None: dt.datetime.combine(g["TODAY"], dt.time(17, 20))
C.E.now_eastern = E.now_eastern
check(C.main(["--mode", "eod", "--data", data, "--site", site2]) == 0, "blocked options: after-close run succeeds")
page2 = json.load(open(os.path.join(site2, "data.json")))
check(page2["options_note"].startswith("CBOE") and page2["stakes"], "page explains the pause and keeps 13D")
check(page2["today"], "saved option history still shows on the page")
g["BLOCK"]["cboe"] = False

# desktop sync reads what the cloud wrote
store3 = E.Store(os.path.join(work, "desk.sqlite3"))
GITHUB = g["GITHUB"]
GITHUB.clear()
for name in os.listdir(os.path.join(data, "options")):
    GITHUB[f"options/{name}"] = open(os.path.join(data, "options", name), "rb").read()
check(E.sync_history(fake, store3, "x/y", "2000-01-01", "2100-01-01", log=lambda m: None) == 2,
      "desktop downloads both cloud days")
check(any(r["next_oi"] == 400 for r in store3.load_rows(yday, yday)), "next-day open interest reaches the desktop")
E.now_eastern = real_now
print(f"OK - cloud checks passed; page at {site}")
