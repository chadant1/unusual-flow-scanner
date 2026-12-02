"""Cloud scan: saves daily option snapshots, sends phone alerts and builds the phone page.

Run by .github/workflows/scan.yml every 30 minutes while the market is open, and once after the close.

    python cloud/collect.py --mode intraday --data data --site _site
    python cloud/collect.py --mode eod --data data --site _site

--data is a checkout of the repository's `data` branch (the desktop app downloads it):
    options/index.json          days available and when each was last written
    options/YYYY-MM-DD.json.gz  that day's unusual-contract candidates (+ next-day open interest)
    state/alerted.json          contracts already pushed to the phone, so each is sent once
    extra.json                  the last after-close stock-volume and 13D/13G results (for the page)

Settings come from environment variables (repository secrets and variables):
    NTFY_TOPIC          your secret ntfy topic; no topic = no push alerts
    NTFY_SERVER         default https://ntfy.sh
    SEC_CONTACT         "Name email" for SEC (13D/13G on the page); optional
    EXTRA_TICKERS       tickers to add to the default list, e.g. "RKLB HIMS"
    ALERT_MIN_SCORE     default 80
    ALERT_MIN_PREMIUM   default 1000000
    PAGE_URL            link opened when you tap a notification
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import flow_engine as E  # noqa: E402

KEEP_DAYS = 400                # snapshots kept on the data branch (~1.5 MB/day compressed at most)
PAGE_DAYS = 10                 # days of history on the phone page
STAKE_DAYS = 14
ALERTS_PER_RUN = 6
PAGE_FILTER = dict(min_premium=250_000, min_volume=500, min_ratio=2.0, hide_index=True, min_score=60)


def env_int(name: str, default: int) -> int:
    try:
        return int(float(os.environ.get(name, "") or default))
    except ValueError:
        return default


def read_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"))


def page_url() -> str:
    url = os.environ.get("PAGE_URL", "").strip()
    if url:
        return url
    repo = os.environ.get("GITHUB_REPOSITORY", E.DATA_REPO)
    owner, name = repo.split("/", 1)
    return f"https://{owner.lower()}.github.io/{name}/"


# ---------------------------------------------------------------------------
# History on the data branch
# ---------------------------------------------------------------------------
def load_history(data_dir: str, store: E.Store, since: str) -> dict:
    """Copy saved day files (from `since`) into the scratch store. Returns {day: ts} for every saved day."""
    idx = read_json(os.path.join(data_dir, "options", "index.json"), {"days": []})
    days = {d["day"]: float(d.get("ts") or 0) for d in idx.get("days", [])}
    for day, ts in days.items():
        if day < since:
            continue
        path = os.path.join(data_dir, "options", f"{day}.json.gz")
        if not os.path.exists(path):
            continue
        with open(path, "rb") as fh:
            doc = E.decode_day(fh.read())
        rows = [E.expand_row(r) for r in doc["rows"]]
        store.save_day(day, rows, ts, "cloud", int(doc.get("tickers") or 0), replace_tickers={r["ticker"] for r in rows})
    return days


def save_days(data_dir: str, store: E.Store, days: dict, touched: list, now: float) -> None:
    os.makedirs(os.path.join(data_dir, "options"), exist_ok=True)
    for day in touched:
        info = store.day_info(day)
        rows = store.load_rows(day, day)
        with open(os.path.join(data_dir, "options", f"{day}.json.gz"), "wb") as fh:
            fh.write(E.encode_day(day, rows, now, info[2] if info else 0))
        days[day] = now
    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    for day in [d for d in days if d < cutoff]:
        days.pop(day)
        try:
            os.remove(os.path.join(data_dir, "options", f"{day}.json.gz"))
        except OSError:
            pass
    write_json(os.path.join(data_dir, "options", "index.json"),
               {"v": 1, "updated": now, "days": [{"day": d, "ts": days[d]} for d in sorted(days)]})


# ---------------------------------------------------------------------------
# Phone alerts
# ---------------------------------------------------------------------------
def alert_worthy(r: dict, min_score: int, min_premium: float) -> bool:
    return (r["day"] and r["score"] >= min_score and r["premium"] >= min_premium and r["volume"] >= 500
            and (not r["oi"] or r["volume"] >= 2 * r["oi"]) and r["ticker"] not in E.INDEX_PRODUCTS
            and r["sentiment"] != "Unclear")


def send_alerts(rows: list, session: str, data_dir: str, eod: bool, log=print) -> int:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        log("NTFY_TOPIC not set: no push alerts.")
        return 0
    server = os.environ.get("NTFY_SERVER", "").strip() or "https://ntfy.sh"
    min_score = env_int("ALERT_MIN_SCORE", 80)
    min_prem = env_int("ALERT_MIN_PREMIUM", 1_000_000)
    state_path = os.path.join(data_dir, "state", "alerted.json")
    state = read_json(state_path, {})
    state = {d: v for d, v in state.items() if d >= (dt.date.today() - dt.timedelta(days=10)).isoformat()}
    sent_today = set(state.get(session, []))
    hits = sorted((r for r in rows if r["day"] == session and alert_worthy(r, min_score, min_prem)
                   and r["contract"] not in sent_today), key=lambda r: (-r["score"], -r["premium"]))
    click = page_url()
    sent = 0
    for r in hits[:ALERTS_PER_RUN]:
        arrow = "▲" if r["sentiment"] == "Bullish" else "▼"
        title = f"{arrow} {r['ticker']} {E.fmt_compact(r['premium'])} {r['sentiment'].lower()} · score {r['score']}"
        body = E.option_summary(r)
        if r.get("repeat_days", 1) >= 2:
            body += f". {r['ticker']} flagged {r['sentiment'].lower()} on {r['repeat_days']} days."
        tags = "chart_with_upwards_trend" if r["sentiment"] == "Bullish" else "chart_with_downwards_trend"
        if E.send_ntfy(topic, title, body, click, priority=4 if r["score"] >= 90 else 3, tags=tags, server=server):
            sent += 1
            sent_today.add(r["contract"])
    extra = len(hits) - ALERTS_PER_RUN
    if extra > 0:
        names = sorted({r["ticker"] for r in hits[ALERTS_PER_RUN:]})
        if E.send_ntfy(topic, f"+{extra} more unusual contracts", "Also: " + ", ".join(names[:15]), click,
                       priority=2, server=server):
            sent_today.update(r["contract"] for r in hits[ALERTS_PER_RUN:])
    if eod and os.environ.get("NTFY_DIGEST", "1") != "0":
        top = sorted((r for r in rows if r["day"] == session and E.default_option_filter(r, **PAGE_FILTER)),
                     key=lambda r: (-r["score"], -r["premium"]))[:5]
        if top:
            bull = sum(r["premium"] for r in rows if r["day"] == session and r["sentiment"] == "Bullish"
                       and E.default_option_filter(r, **PAGE_FILTER))
            bear = sum(r["premium"] for r in rows if r["day"] == session and r["sentiment"] == "Bearish"
                       and E.default_option_filter(r, **PAGE_FILTER))
            lines = [f"{r['score']} {r['ticker']} {E.option_label(r)} {E.fmt_compact(r['premium'])}" for r in top]
            E.send_ntfy(topic, f"Close {E.short_date(session)}: ▲{E.fmt_compact(bull)} ▼{E.fmt_compact(bear)}",
                        "\n".join(lines), click, priority=2, tags="bell", server=server)
    state[session] = sorted(sent_today)
    write_json(state_path, state)
    log(f"Push alerts: {sent} sent ({len(hits)} new hits over the alert bar).")
    return sent


# ---------------------------------------------------------------------------
# Phone page data
# ---------------------------------------------------------------------------
def _r(v, n=2):
    return None if v is None else round(v, n)


def export_opt(r: dict) -> dict:
    return {"id": r["id"], "day": r["day"], "t": r["ticker"], "s": r["score"], "b": r["sentiment"][0],
            "cp": r["cp"], "label": E.option_label(r), "exp": r["expiry"], "k": r["strike"], "dte": r["dte"],
            "v": r["volume"], "oi": r["oi"], "noi": r.get("next_oi"), "p": _r(r["price"]), "lean": r.get("lean", ""),
            "prem": r["premium"], "u": _r(r.get("under")), "otm": _r(r.get("otm"), 1), "iv": _r(r.get("iv"), 3),
            "rep": r.get("repeat_days", 1), "cl": r.get("cluster", 1), "why": r["why"], "c": r["contract"],
            "sum": E.option_summary(r)}


def export_stk(r: dict) -> dict:
    return {"day": r["day"], "t": r["ticker"], "s": r["score"], "dir": r["direction"], "c": _r(r["close"]),
            "chg": _r(r["chg"], 1), "v": round(r["volume"]), "rel": _r(r["rel"], 1), "dol": round(r["dollar"]),
            "clv": _r(r["clv"]), "gap": _r(r["gap"], 1), "why": r["why"]}


def export_stake(r: dict) -> dict:
    return {"day": r["day"], "t": r["ticker"], "s": r["score"], "form": r["form"], "co": r.get("subject", ""),
            "by": r.get("filer", ""), "pct": r.get("pct"), "sh": r.get("shares"), "link": r.get("link", ""),
            "why": r["why"]}


def build_page_data(opt_rows: list, session: str, extra: dict, stats: dict, now: dt.datetime) -> dict:
    keep = [r for r in opt_rows if E.default_option_filter(r, **PAGE_FILTER)]
    keep.sort(key=lambda r: (-r["score"], -r["premium"]))
    days = sorted({r["day"] for r in opt_rows}, reverse=True)
    today = [r for r in keep if r["day"] == session][:150]
    recent = {d: [export_opt(r) for r in keep if r["day"] == d][:40] for d in days[1:PAGE_DAYS]}
    groups: dict = {}
    for r in keep:
        if r["sentiment"] != "Unclear":
            groups.setdefault((r["ticker"], r["sentiment"]), []).append(r)
    repeat = []
    for (t, sent), rs in groups.items():
        dset = sorted({r["day"] for r in rs}, reverse=True)
        if len(dset) < 2:
            continue
        rs.sort(key=lambda r: (-r["score"], -r["premium"]))
        repeat.append({"t": t, "b": sent[0], "days": dset, "prem": sum(r["premium"] for r in rs),
                       "top": rs[0]["score"], "rows": [export_opt(r) for r in rs[:12]]})
    repeat.sort(key=lambda g: (-len(g["days"]), -g["prem"]))
    et = E.now_eastern(now)
    return {
        "v": 1, "app_version": E.APP_VERSION, "generated_utc": now.isoformat(timespec="seconds"),
        "generated_et": f"{et:%a %b} {et.day}, {et.hour % 12 or 12}:{et:%M} {'AM' if et.hour < 12 else 'PM'} ET",
        "session": session, "market_open": E.market_open_now(now), "tickers": stats.get("ok", 0),
        "days": days[:PAGE_DAYS], "today": [export_opt(r) for r in today], "recent": recent, "repeat": repeat[:40],
        "bull": sum(r["premium"] for r in keep if r["day"] == session and r["sentiment"] == "Bullish"),
        "bear": sum(r["premium"] for r in keep if r["day"] == session and r["sentiment"] == "Bearish"),
        "stocks": extra.get("stocks", []), "stocks_day": extra.get("stocks_day", ""),
        "stakes": extra.get("stakes", []), "repo": os.environ.get("GITHUB_REPOSITORY", E.DATA_REPO),
    }


def after_close_extras(tickers: list, session: str, data_dir: str, store: E.Store, log=print) -> dict:
    """Stock volume for the session and 13D/13G filings for the last two weeks."""
    extra = read_json(os.path.join(data_dir, "extra.json"), {})
    try:
        start = E.weekdays_back(dt.date.fromisoformat(session), 3).isoformat()
        rows, st = E.stock_scan(tickers, start, session, store, min_rel=3.0, min_dollar=20e6, log=log)
        last = st.get("last_day") or session             # latest trading day with prices (holidays fall back)
        rows = sorted((r for r in rows if r["day"] == last), key=lambda r: (-r["score"], -r["rel"]))
        extra["stocks"] = [export_stk(r) for r in rows[:60]]
        extra["stocks_day"] = last
        log(f"Stocks: {len(rows)} heavy-volume names ({st['ok']} of {st['tickers']} had prices).")
    except Exception as exc:
        log(f"Stock scan failed: {exc}")
    ua = os.environ.get("SEC_CONTACT", "").strip()
    if ua and "@" in ua:
        cache_path = os.path.join(data_dir, "state", "stakes.json")
        cache = read_json(cache_path, {})
        for acc, rec in cache.items():
            store.put_stake(acc, rec)
        try:
            end = dt.date.fromisoformat(session)
            rows, st = E.stake_scan(end - dt.timedelta(days=STAKE_DAYS), end, ua, store, {"13D", "13D/A", "13G"},
                                    log=log)
            rows.sort(key=lambda r: (r["day"], r["score"]), reverse=True)
            extra["stakes"] = [export_stake(r) for r in rows if r["form"] != "13G" or r["score"] >= 40][:80]
            keep_from = (end - dt.timedelta(days=STAKE_DAYS + 7)).isoformat()
            cache = {r["acc"]: {k: v for k, v in r.items() if k not in ("score", "why", "kind", "id", "day", "ticker")}
                     for r in rows if r.get("acc") and r["day"] >= keep_from}
            write_json(cache_path, cache)
            log(f"SEC: {len(rows)} 13D/13G filings in the last {STAKE_DAYS} days.")
        except Exception as exc:
            log(f"13D/13G scan failed: {exc}")
    else:
        log("SEC_CONTACT not set: skipping 13D/13G.")
    write_json(os.path.join(data_dir, "extra.json"), extra)
    return extra


def write_site(site_dir: str, data: dict) -> None:
    os.makedirs(site_dir, exist_ok=True)
    for name in os.listdir(os.path.join(HERE, "site")):
        shutil.copy2(os.path.join(HERE, "site", name), os.path.join(site_dir, name))
    write_json(os.path.join(site_dir, "data.json"), data)


def set_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{name}={value}\n")


# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mode", choices=("intraday", "eod"), default="eod")
    ap.add_argument("--data", default="data", help="checkout of the data branch")
    ap.add_argument("--site", default="_site", help="folder to write the phone page into")
    ap.add_argument("--force", action="store_true", help="scan even if the market is closed")
    a = ap.parse_args(argv)
    log = lambda m: print(m, flush=True)   # noqa: E731
    now = dt.datetime.now(dt.timezone.utc)
    et = E.now_eastern(now)
    if a.mode == "intraday" and not a.force and not (et.weekday() < 5 and dt.time(9, 40) <= et.time() <= dt.time(16, 20)):
        log(f"Market closed ({et:%a %H:%M} ET): nothing to do.")
        set_output("changed", "false")
        return 0
    tickers = E.DEFAULT_TICKERS + [t for t in E.parse_tickers(os.environ.get("EXTRA_TICKERS", ""))
                                   if t not in E.DEFAULT_TICKERS]
    os.makedirs(a.data, exist_ok=True)
    scratch = tempfile.mkdtemp(prefix="flow_")
    store = E.Store(os.path.join(scratch, "flow.sqlite3"))
    since = (et.date() - dt.timedelta(days=45)).isoformat()
    days = load_history(a.data, store, since)
    log(f"{len(days)} saved days on the data branch.")
    t0 = time.time()
    options_note = ""
    try:
        _, stats = E.live_option_scan(tickers, store, log=log)
    except E.SourceUnavailable as exc:
        options_note = str(exc)
        log("Options: " + options_note)
        if a.mode == "intraday":
            set_output("changed", "false")
            return 0
        d = et.date() if et.time() >= dt.time(16, 0) else E.prev_weekday(et.date())
        while d.weekday() >= 5:
            d -= dt.timedelta(days=1)
        stats = {"tickers": len(tickers), "ok": 0, "session": d.isoformat(), "fresh": False}
    session = stats["session"]
    log(f"Scanned {stats['ok']} of {stats['tickers']} chains in {time.time() - t0:.0f}s; session {session}, "
        f"fresh={stats.get('fresh')}.")
    if not session:
        log("CBOE returned no data; stopping without changes.")
        set_output("changed", "false")
        return 1 if stats["ok"] == 0 else 0
    if not stats.get("fresh"):
        if a.mode == "intraday":
            log("No trading today (holiday?): nothing to do.")
            set_output("changed", "false")
            return 0
        log("No fresh option data: keeping saved snapshots and rebuilding the page.")
    else:
        touched = [session] + [d for d in store.days() if d < session][-1:]
        save_days(a.data, store, days, touched, time.time())
    hist = E.finalize_options(E.option_history(store, PAGE_DAYS, session))
    if stats.get("fresh"):
        send_alerts(hist, session, a.data, eod=a.mode == "eod", log=log)
    extra = (after_close_extras(tickers, session, a.data, store, log) if a.mode == "eod"
             else read_json(os.path.join(a.data, "extra.json"), {}))
    data = build_page_data(hist, session, extra, stats, now)
    data["options_note"] = options_note
    write_site(a.site, data)
    store.close()
    shutil.rmtree(scratch, ignore_errors=True)
    set_output("changed", "true")
    log(f"Page written to {a.site}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
