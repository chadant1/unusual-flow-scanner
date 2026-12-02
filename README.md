# Unusual Flow Scanner

Finds **unusually large option and stock buying** using free data only, with three parts:

* a **Windows desktop app** for scans and looking back over days and weeks;
* a **scheduled scan on GitHub** that runs every 30 minutes while the market is open and saves each day's results;
* a **phone page** plus **push notifications** for the strongest new hits.

![icon](assets/app.png)

> **Status (Dec 2026): options flow is paused.** CBOE's free delayed-quote feed now refuses automated requests (it sits behind Cloudflare bot protection), so the scanner can't fetch option chains from it. The app and the cloud job detect this with one request and carry on with stock volume and 13D/13G. Options flow comes back once an options source with a free API key (such as Alpaca or Tradier) is plugged in; the scoring, history, alerts and phone page are already built for it.

| What | Free source | How far back |
|---|---|---|
| Unusual options (volume far above open interest, big premium) | CBOE delayed option chains: **currently blocked**, see above | From the day the cloud scan was switched on (see below) |
| Heavy stock volume (several times the 20-day average) | Yahoo Finance daily prices | As far as you like |
| New 5%+ stakes (Schedule 13D / 13G) | SEC EDGAR | As far as you like |

## Install the desktop app (Windows)

1. Open the **[latest release](../../releases/latest)**.
2. Download **`FlowScanner-Setup.exe`** and run it. It installs to your user folder (no admin rights) and adds a Start-menu shortcut. Prefer no installer? Download **`FlowScanner.exe`** and double-click it.
3. The app isn't code-signed, so Windows SmartScreen may say "Windows protected your PC". Click **More info → Run anyway**.

Every push to `main` rebuilds the app and replaces the *latest* release.

## Using it

Pick what to scan (**Options flow**, **Stock volume**, **13D / 13G stakes**), a **Look back** period (today up to 90 trading days) and **Tickers**, then click **Start Scan** (F5).

* **Tickers:** about 230 popular, liquid, optionable stocks and ETFs, plus your **watchlist**. You can also scan the watchlist only. For stock volume you can scan **all U.S. stocks** (slow the first time, then cached).
* **Filters apply instantly**, with no re-scan: minimum premium, contracts, volume ÷ open interest, days to expiry, calls / puts / bullish / bearish, minimum score, hide index ETFs, last trade at the ask only.
* **Presets** (header buttons): ★ Bullish bets, ▼ Bearish bets, ⟳ Repeat buyers, ▲ Stock accumulation, ◆ New 13D stakes.
* **Views:** options as *All contracts*, *By ticker* (bullish vs bearish premium per ticker), *Repeat tickers* (flagged in the same direction on 2+ days) or *Largest premium*. Stocks and stakes can be grouped by ticker too.
* **Right-click a row** for *Why this score?*, the price chart, the CBOE option chain, *Show only this ticker*, *All saved days for this ticker*, or to copy the row. Double-click opens the contract quote, chart or SEC filing.
* **Export CSV**, four **themes**, hover over a column heading for what it means, Ctrl+H hides the settings.

13D/13G filings and the all-stocks list come from the SEC, which requires each user's name and email. The app asks the first time you need them and keeps them only on your computer. Options and stock volume don't need them.

### What counts as unusual (options)

Each contract that traded gets a **score from 0 to 100**. It starts at 35, then adds or subtracts points:

| Factor | Points |
|---|---|
| Volume vs open interest at the start of the day: no prior open interest / 10× / 5× / 3× / 2× / 1× / under 1× | +16 / +20 / +15 / +10 / +6 / +2 / −6 |
| Premium (volume × price × 100): $10M / $5M / $1M / $500K / $250K; under $100K | +16 / +13 / +9 / +6 / +3; −4 |
| Expires in 2–7 / 8–30 / 31–60 days; within a day; over 180 days | +3 / +6 / +3; −2; −4 |
| 2–15% / 15–40% out of the money; 40%+ OTM; 10%+ in the money | +6 / +4; −2; −6 |
| Last trade at the ask / at the bid | +6 / −4 |
| A quarter or more of all the ticker's option volume that day | +5 |
| 3+ / 6+ unusual contracts on the ticker, same direction, same day | +6 / +9 |
| Ticker flagged in the same direction on 2+ / 4+ days in the period | +5 / +8 |
| Next day's open interest rose by half the volume or more / didn't rise | +10 / −10 |
| Index product (SPY, QQQ, IWM, SPX…), mostly hedging | −10 |

**Bias:** calls bought at the ask, or puts sold at the bid, are *Bullish*. Puts bought at the ask, or calls sold at the bid, are *Bearish*. A last trade in the middle is *Unclear*.

**Limits of free data.** CBOE gives each contract's total for the day, not each trade. So the app can't tell one big block from many small trades, and the buy/sell side is only a hint from where the last trade printed. The **next day's open interest** confirms it: if open interest rose by about the volume, those were new positions. The app fills this in automatically the next trading day.

### Stock volume score

Starts at 30. Volume 10× / 5× / 3× / 2× the 20-day average: +25 / +18 / +10 / +4. Closed up near the day's high: +10 (buying pressure); down near the low: −10. Heavy volume with little price change: +6 (quiet accumulation or distribution). Up 5%+: +4. Opened 5%+ higher (likely news or earnings): −4. $1B / $100M / $20M traded: +6 / +4 / +2. Several heavy days in the period: +6. Index fund: −10.

### 13D / 13G score

Starts at 40. New 13D (may push for changes): +25. 13D amendment: +5. New 13G (passive): +5. 13G amendment: −10. Owns 20%+ / 10%+: +12 / +8. An amendment showing under 5% (exiting): −8. Filed by an individual: +5. Large index or passive manager (Vanguard, BlackRock…): −15.

This is a research filter, not investment advice. Big option trades are often hedges or parts of spreads, and plenty of "smart money" bets lose.

## Looking back over days and weeks

Free sources don't keep past option volume, so history has to be saved as it happens:

* The **cloud scan** saves each trading day's unusual contracts to this repo's **`data` branch** (one file per day, about 400 days kept).
* The desktop app **downloads** them when *Download cloud history* is ticked (or *File → Download cloud history now*). It also saves its own scans.
* Option history starts on the day the cloud scan first runs. Stock volume and 13D/13G history are available right away.

## Phone page and push notifications

The **Flow scan** workflow runs every 30 minutes from about 9:40 AM to 4:20 PM Eastern on weekdays, and once after the close (about 5:17 PM Eastern in winter, 6:17 PM in summer). Each run:

1. fetches the option chains for the default tickers (plus `EXTRA_TICKERS`);
2. saves the day's snapshot to the `data` branch, including the previous day's next-day open interest;
3. sends **push notifications** for new contracts scoring 80+ with $1M+ premium (each contract once). After the close it also sends a summary of the day's top 5;
4. publishes the **phone page** at `https://chadant1.github.io/unusual-flow-scanner/`, with *Today*, *Recent*, *Repeat*, *Stocks* and *Stakes* tabs. On your phone use *Add to Home Screen* for an app icon.

GitHub runs scheduled jobs on a best-effort basis, so runs can start several minutes late.

### One-time setup

1. **Pages:** *Settings → Pages → Source: GitHub Actions*.
2. **Push notifications:** install the free **ntfy** app ([iPhone](https://apps.apple.com/app/ntfy/id1625396347), [Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy)). Tap **+** and subscribe to a long, hard-to-guess topic name (anyone who knows the name can read it). Then add the repository secret **`NTFY_TOPIC`** with that name (*Settings → Secrets and variables → Actions → New repository secret*). In the desktop app, *File → Phone push alerts* sends a test.
3. **13D/13G on the page (optional):** add the secret **`SEC_CONTACT`** with your name and email, e.g. `Pat Smith pat@gmail.com`. The SEC requires it; it never appears on the page.
4. To run a scan right away: *Actions → Flow scan → Run workflow*.

Optional **repository variables** (*Settings → Secrets and variables → Actions → Variables*):

| Variable | Default | Meaning |
|---|---|---|
| `EXTRA_TICKERS` | none | More tickers for the cloud scan, e.g. `RKLB IONQ HIMS` |
| `ALERT_MIN_SCORE` | 80 | Push only contracts scoring at least this |
| `ALERT_MIN_PREMIUM` | 1000000 | …and with at least this much premium ($) |
| `NTFY_SERVER` | https://ntfy.sh | Your own ntfy server, if you run one |
| `PAGE_URL` | the Pages address | Page opened when you tap a notification |

GitHub pauses scheduled workflows in repos with no commits for 60 days. It emails you, and one click re-enables it.

## Run from source

Python 3.9+ and nothing else (standard library only).
```
python flow_scanner.py                                  # desktop app
python flow_engine.py options --days 5 --csv opts.csv   # command line
python flow_engine.py stocks --days 20 --min-rel 4 --tickers "PLTR SOFI" --only
python flow_engine.py stakes --days 14 --ua "Pat Smith pat@gmail.com"
python tests/test_engine.py && python tests/test_cloud.py   # offline tests (mocked data)
```
On Windows you can double-click `Run_Flow_Scanner.bat`, or `Build_EXE.bat` to build the exe yourself.

## Project layout
```
flow_scanner.py                      desktop app (Tkinter GUI)
flow_engine.py                       data fetching, parsing, scoring, history store, command line
cloud/collect.py                     scheduled scan: saves history, sends push alerts, builds the page
cloud/site/                          phone page (HTML, icons, offline support)
.github/workflows/scan.yml           every 30 min in market hours + after the close
.github/workflows/build-windows.yml  tests → exe → installer → "latest" release
installer/FlowScanner.iss            Inno Setup installer script
assets/                              app icon (scripts/make_icons.py draws it)
tests/test_engine.py, test_cloud.py  offline tests; tests/gui_smoke.py = GUI screenshots under Xvfb
```
