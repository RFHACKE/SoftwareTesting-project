"""
Non-functional test suite for Wagtail CMS 8.1.1 (Bakery demo).
Covers performance, load, reliability, compatibility (viewports/devices), security
configuration and accessibility (axe-core, WCAG 2.1 A/AA).

    QA_ROUND=1 python nfr_suite.py
Writes <QA_OUT>/nfr_results.json and screenshots.
"""
import json
import os
import re
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from playwright.sync_api import sync_playwright

BASE = os.environ.get("QA_BASE", "http://127.0.0.1:8000")
ROUND = int(os.environ.get("QA_ROUND", "1"))
PW = os.environ.get("QA_PW", "changeme")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("QA_OUT", os.path.join(HERE, "..", "04_Evidence", f"round{ROUND}"))
AXE = os.environ.get("QA_AXE", os.path.join(HERE, "node_modules", "axe-core", "axe.min.js"))
SRC = os.environ.get("QA_CMS_SRC", "")          # path to the CMS source (static checks)
RESTART = os.environ.get("QA_RESTART_CMD", "")  # command that restarts the server WITHOUT resetting data
CHROME = os.environ.get("QA_CHROME", "/opt/pw-browsers/chromium")
os.makedirs(OUT, exist_ok=True)

PAGES = ["/", "/blog/", "/blog/wild-yeast/", "/breads/", "/breads/bagel/", "/locations/",
         "/locations/reykjavik/", "/recipes/", "/recipes/hot-cross-bun/", "/gallery/", "/about/",
         "/contact-us/", "/search/?q=bread"]
R = {"round": ROUND}


def pct(vals, p):
    vals = sorted(vals)
    k = (len(vals) - 1) * p / 100
    f, c = int(k), min(int(k) + 1, len(vals) - 1)
    return vals[f] + (vals[c] - vals[f]) * (k - f)


def timed_get(url, session=None):
    s = session or requests
    t = time.perf_counter()
    try:
        r = s.get(url, timeout=30)
        return (time.perf_counter() - t) * 1000, r.status_code
    except Exception:
        return (time.perf_counter() - t) * 1000, 0


# ------------------------------------------------------------ performance
def performance():
    out = []
    for path in PAGES:
        timed_get(BASE + path)  # warm-up
        ms = [timed_get(BASE + path)[0] for _ in range(20)]
        out.append(dict(page=path, samples=20, mean_ms=round(statistics.mean(ms), 1),
                        p95_ms=round(pct(ms, 95), 1), max_ms=round(max(ms), 1)))
        print("perf", out[-1], flush=True)
    R["performance"] = out
    # admin pages measured in a real browser (navigation timing)
    adm = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME)
        pg = b.new_page(viewport={"width": 1366, "height": 850})
        pg.goto(BASE + "/admin/login/"); pg.fill("#id_username", "admin"); pg.fill("#id_password", PW)
        pg.click("form button[type=submit]"); pg.wait_for_load_state()
        for path in ["/admin/", "/admin/pages/61/", "/admin/pages/62/edit/", "/admin/images/", "/admin/users/"]:
            vals = []
            for _ in range(5):
                pg.goto(BASE + path, wait_until="load")
                vals.append(pg.evaluate("performance.getEntriesByType('navigation')[0].loadEventEnd"))
            adm.append(dict(page=path, samples=5, mean_load_ms=round(statistics.mean(vals), 1), max_load_ms=round(max(vals), 1)))
            print("admin", adm[-1], flush=True)
        b.close()
    R["admin_performance"] = adm


def load_test():
    levels = []
    urls = [BASE + u for u in ["/", "/blog/", "/breads/", "/blog/wild-yeast/"]]
    for users in [1, 10, 25, 50]:
        total = 200
        jobs = [urls[i % len(urls)] for i in range(total)]
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=users) as ex:
            res = list(ex.map(timed_get, jobs))
        dur = time.perf_counter() - t0
        ms = [r[0] for r in res]
        errs = sum(1 for r in res if r[1] != 200)
        levels.append(dict(users=users, requests=total, duration_s=round(dur, 2), throughput_rps=round(total / dur, 1),
                           mean_ms=round(statistics.mean(ms), 1), p95_ms=round(pct(ms, 95), 1),
                           max_ms=round(max(ms), 1), errors=errs, error_rate_pct=round(errs * 100 / total, 2)))
        print("load", levels[-1], flush=True)
    R["load"] = levels


def reliability():
    codes = {}
    t0 = time.perf_counter()
    s = requests.Session()
    for i in range(1000):
        _, c = timed_get(BASE + PAGES[i % len(PAGES)], s)
        codes[c] = codes.get(c, 0) + 1
    rel = dict(requests=1000, duration_s=round(time.perf_counter() - t0, 1), status_codes=codes,
               error_rate_pct=round(100 * sum(v for k, v in codes.items() if k != 200) / 1000, 2))
    # persistence across a restart: content created by the functional suite must survive
    if RESTART:
        before = requests.get(BASE + "/api/v2/pages/?limit=20&fields=title").json().get("meta", {}).get("total_count")
        t = time.time()
        subprocess.run(RESTART, shell=True, check=False, capture_output=True)
        after = requests.get(BASE + "/api/v2/pages/?limit=20&fields=title").json().get("meta", {}).get("total_count")
        rel.update(restart_recovery_s=round(time.time() - t, 1), live_pages_before_restart=before,
                   live_pages_after_restart=after, data_persisted=before == after)
    # graceful handling of malformed requests
    bad = {
        "/search/?q=%00%ff": requests.get(BASE + "/search/?q=%00%ff").status_code,
        "/blog/?page=-1": requests.get(BASE + "/blog/?page=-1").status_code,
        "/blog/?page=abc": requests.get(BASE + "/blog/?page=abc").status_code,
        "/api/v2/pages/?limit=1000": requests.get(BASE + "/api/v2/pages/?limit=1000").status_code,
        "/api/v2/pages/999999/": requests.get(BASE + "/api/v2/pages/999999/").status_code,
    }
    rel["malformed_requests"] = bad
    R["reliability"] = rel
    print("reliability", rel, flush=True)


# ------------------------------------------------------------ compatibility
def compatibility():
    out = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME)
        configs = [("Desktop 1920x1080", dict(viewport={"width": 1920, "height": 1080})),
                   ("Laptop 1366x768", dict(viewport={"width": 1366, "height": 768})),
                   ("Tablet iPad (gen 7)", p.devices["iPad (gen 7)"]),
                   ("Mobile iPhone 13", p.devices["iPhone 13"]),
                   ("Mobile Pixel 7", p.devices["Pixel 7"])]
        for name, cfg in configs:
            ctx = b.new_context(**{k: v for k, v in cfg.items() if k != "default_browser_type"})
            pg = ctx.new_page()
            console = []
            pg.on("console", lambda m: console.append(m.text[:160]) if m.type == "error" else None)
            row = dict(config=name, viewport=f"{pg.viewport_size['width']}x{pg.viewport_size['height']}", pages={})
            for path in ["/", "/blog/wild-yeast/", "/contact-us/", "/admin/login/"]:
                pg.goto(BASE + path); pg.wait_for_load_state("networkidle")
                overflow = pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
                broken_imgs = pg.evaluate("Array.from(document.images).filter(i=>i.complete && i.naturalWidth===0 && i.src).length")
                row["pages"][path] = dict(horizontal_overflow=overflow, broken_images=broken_imgs)
                if path in ("/", "/admin/login/"):
                    fn = f"NFT-COMPAT_{re.sub('[^A-Za-z0-9]+', '_', name)}_{'home' if path == '/' else 'login'}.png"
                    pg.screenshot(path=os.path.join(OUT, fn)); row.setdefault("evidence", []).append(fn)
            # mobile navigation usable?
            pg.goto(BASE + "/")
            row["nav_links_visible"] = pg.evaluate("Array.from(document.querySelectorAll('header a, nav a')).filter(a=>a.offsetParent!==null).length")
            # admin login works on this device
            pg.goto(BASE + "/admin/login/"); pg.fill("#id_username", "admin"); pg.fill("#id_password", PW)
            pg.click("form button[type=submit]"); pg.wait_for_load_state()
            row["admin_login_ok"] = "/admin/login/" not in pg.url
            fn = f"NFT-COMPAT_{re.sub('[^A-Za-z0-9]+', '_', name)}_dashboard.png"
            pg.screenshot(path=os.path.join(OUT, fn)); row.setdefault("evidence", []).append(fn)
            pg.goto(BASE + "/admin/pages/62/edit/"); pg.wait_for_load_state("networkidle")
            row["console_errors"] = len(console)
            row["console_error_samples"] = sorted(set(console))[:5]
            row["ok"] = row["admin_login_ok"] and not any(v["horizontal_overflow"] or v["broken_images"] for v in row["pages"].values())
            out.append(row); print("compat", row, flush=True)
            ctx.close()
        row = dict(browser=f"Chromium {b.version}")
        b.close()
    R["compatibility"] = out
    R["browser"] = row["browser"]


# ------------------------------------------------------------ security configuration
def security():
    sec = {}
    r = requests.get(BASE + "/")
    h = r.headers
    sec["headers"] = {k: h.get(k) for k in ["X-Frame-Options", "X-Content-Type-Options", "Referrer-Policy",
                                            "Cross-Origin-Opener-Policy", "Content-Security-Policy",
                                            "Content-Security-Policy-Report-Only", "Strict-Transport-Security", "Server"]}
    s = requests.Session()
    lp = s.get(BASE + "/admin/login/")
    tok = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', lp.text).group(1)
    s.post(BASE + "/admin/login/", data={"username": "admin", "password": PW, "csrfmiddlewaretoken": tok},
           headers={"Referer": BASE + "/admin/login/"}, allow_redirects=False)
    ck = {c.name: dict(secure=c.secure, httponly=c.has_nonstandard_attr("HttpOnly"),
                       samesite=c.get_nonstandard_attr("SameSite")) for c in s.cookies}
    sec["cookies"] = ck
    nf = requests.get(BASE + "/qa-nonexistent-url/")
    sec["debug_404_discloses_urlconf"] = "URLconf" in nf.text
    t500 = requests.get(BASE + "/test500/")
    sec["test_helper_routes_exposed"] = {"/test404/": requests.get(BASE + "/test404/").status_code, "/test500/": t500.status_code}
    sec["django_admin_exposed"] = requests.get(BASE + "/django-admin/", allow_redirects=False).status_code
    if SRC:
        base_py = open(os.path.join(SRC, "bakerydemo", "settings", "base.py")).read()
        sec["hardcoded_secret_key_in_repo"] = bool(re.search(r'^SECRET_KEY\s*=\s*"', base_py, re.M))
        envx = open(os.path.join(SRC, ".env.example")).read()
        sec["api_token_in_env_example"] = "WAGTAIL_CLI_TOKEN=wagtail_" in envx
        try:
            out = subprocess.run([sys.executable, "manage.py", "check", "--deploy"], cwd=SRC, capture_output=True, text=True,
                                 env=dict(os.environ), timeout=120)
            warns = re.findall(r"\((security\.W\d+)\)", out.stdout + out.stderr)
            sec["django_check_deploy_warnings"] = sorted(set(warns))
        except Exception as e:
            sec["django_check_deploy_warnings"] = f"error {e}"
    R["security"] = sec
    print("security", json.dumps(sec, indent=1), flush=True)


# ------------------------------------------------------------ accessibility
def accessibility():
    axe = open(AXE).read()
    res = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME)
        # bypass_csp lets the test tool inject axe-core; it does not change what the site sends
        pg = b.new_context(viewport={"width": 1366, "height": 850}, bypass_csp=True).new_page()
        targets = PAGES[:]
        for path in targets + ["/admin/login/", "LOGIN", "/admin/", "/admin/pages/62/edit/", "/admin/images/"]:
            if path == "LOGIN":
                pg.fill("#id_username", "admin"); pg.fill("#id_password", PW); pg.click("form button[type=submit]"); pg.wait_for_load_state()
                continue
            pg.goto(BASE + path); pg.wait_for_load_state("networkidle")
            pg.add_script_tag(content=axe)
            v = pg.evaluate("""async()=>{const r=await axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}});
                return {violations:r.violations.map(v=>({id:v.id,impact:v.impact,help:v.help,nodes:v.nodes.length,
                        targets:v.nodes.slice(0,3).map(n=>n.target.join(' '))})), passes:r.passes.length}}""")
            res.append(dict(page=path, **v))
            print("a11y", path, [(x["id"], x["nodes"]) for x in v["violations"]], flush=True)
        b.close()
    R["accessibility"] = res


if __name__ == "__main__":
    parts = sys.argv[1:] or ["performance", "load", "reliability", "compatibility", "security", "accessibility"]
    fn = os.path.join(OUT, "nfr_results.json")
    if os.path.exists(fn) and sys.argv[1:]:
        R.update(json.load(open(fn)))
    for part in parts:
        globals()[{"load": "load_test"}.get(part, part)]()
    json.dump(R, open(fn, "w"), indent=2)
    print("saved", fn)
