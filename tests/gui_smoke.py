"""Manual GUI smoke test on Linux with Xvfb (not run in CI):
    xvfb-run -s "-screen 0 1900x1000x24" python tests/gui_smoke.py OUTPUT_DIR
Runs the offline test fixtures, points the app's HTTP at them, scans, and saves screenshots."""
import os
import runpy
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp"
g = runpy.run_path(os.path.join(HERE, "test_engine.py"))          # fixtures, temp data folder, mocked responses
E = g["E"]
fake = g["FakeHttp"]()
E.Http.get = lambda self, url, retries=3, headers=None: fake.get(url)
sys.path.insert(0, os.path.dirname(HERE))
import flow_scanner as S  # noqa: E402

S.ask_sec_identity = lambda parent, T: "Test User tester@gmail.com"
S.webbrowser.open = lambda *a, **k: None
import tkinter as tk  # noqa: E402

orig_mainloop = tk.Tk.mainloop


def shot(name):
    subprocess.run(["import", "-window", "root", os.path.join(OUT, name + ".png")], check=False)


def mainloop(self, n=0):
    import gc
    app = next(o for o in gc.get_objects() if type(o).__name__ == "App")
    self.geometry("1880x980+0+0")
    steps = []

    def run(i=0):
        if i < len(steps):
            delay = steps[i]()
            self.after(delay or 400, lambda: run(i + 1))
        else:
            self.destroy()

    def scan():
        app.lookback_var.set("Last 10 days")
        app.watch_var.set("ACME")
        app.do_stake.set(True)
        app.f_score.set("0")
        app.f_prem.set("$100K")
        app.refresh()
        app.start_scan()
        return 100

    def wait():
        if app._busy():
            self.after(300, lambda: None)
            return 300
        return 50

    steps += [scan] + [wait] * 30
    steps += [lambda: (app.refresh(), self.update(), print("STATUS:", app.status_var.get()), shot("1_options_all"))[-1]]
    steps += [lambda: (app.view_vars["opt"].set("ticker"), app.render("opt"), self.update(), shot("2_options_by_ticker"))[-1]]
    steps += [lambda: (app.nb.select(app.tab_frames["stk"]), app.f_rel.set("2"), app.f_dollar.set("$5M"),
                       app.refresh(), self.update(), shot("3_stocks"))[-1]]
    steps += [lambda: (app.nb.select(app.tab_frames["stake"]), self.update(), shot("4_stakes"))[-1]]

    def why():
        app.nb.select(app.tab_frames["opt"])
        app.view_vars["opt"].set("all")
        app.render("opt")
        r = max(app.shown["opt"], key=lambda r: r["score"])
        app.show_why("opt", r)
        self.update()
        shot("5_why")
        for w in self.winfo_children():
            if isinstance(w, tk.Toplevel):
                w.destroy()

    steps += [why]
    steps += [lambda: (app.set_theme("Dark"), app.toggle_settings(), self.update(), shot("6_dark_collapsed"))[-1]]
    steps += [lambda: (app.preset("bull"), self.update(), print("BULL rows:", len(app.shown["opt"])), shot("7_bull"))[-1]]

    def report():
        for k in ("opt", "stk", "stake"):
            print(k, "data", len(app.data[k]), "shown", len(app.shown[k]))
        app.set_theme("Light")

    steps += [report]
    self.after(500, run)
    orig_mainloop(self, n)


tk.Tk.mainloop = mainloop
S.run_gui()
print("GUI smoke finished")
