"""
Functional test suite for Wagtail CMS 8.1.1 (Bakery demo site).

Every test case records: ID, module, scenario, type (positive/negative), technique,
preconditions, steps, test data, expected result, ACTUAL result (observed at run time),
status (Pass/Fail) and screenshot evidence.

Usage:
    QA_ROUND=1 python qa_suite.py            # run everything
    QA_ROUND=2 python qa_suite.py TC-07 TC-49  # run selected test cases

Environment variables:
    QA_BASE        base URL (default http://127.0.0.1:8000)
    QA_ROUND       1 = first execution, 2 = regression after fixes
    QA_PW          password of the seeded accounts (admin/editor/moderator/inactive)
    QA_API_TOKEN   the API token published in the project's .env.example
    QA_SERVER_LOG  path of the server console log (console e-mail backend)
    QA_OUT         evidence/output folder
"""
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timedelta

import requests
from playwright.sync_api import sync_playwright

BASE = os.environ.get("QA_BASE", "http://127.0.0.1:8000")
ROUND = int(os.environ.get("QA_ROUND", "1"))
PW = os.environ.get("QA_PW", "changeme")
DEFAULT_PW = "changeme"  # documented in the CMS readme
API_TOKEN = os.environ.get("QA_API_TOKEN", "")
SERVER_LOG = os.environ.get("QA_SERVER_LOG", "")
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "testdata")
BIG = os.environ.get("QA_BIGDATA", os.path.join(HERE, "testdata_big"))
OUT = os.environ.get("QA_OUT", os.path.join(HERE, "..", "04_Evidence", f"round{ROUND}"))
os.makedirs(OUT, exist_ok=True)
SFX = f"r{ROUND}"  # suffix so round 1 and round 2 data never collide

TESTS = []
STATE = {}  # values shared between dependent test cases


def tc(tid, module, scenario, ttype, technique, pre, steps, data, expected, req=""):
    def deco(fn):
        TESTS.append(dict(id=tid, module=module, scenario=scenario, type=ttype,
                          technique=technique, preconditions=pre, steps=steps,
                          data=data, expected=expected, requirement=req, fn=fn))
        return fn
    return deco


# ----------------------------------------------------------------- helpers
class Ctx:
    def __init__(self, browser, tid):
        self.browser = browser
        self.tid = tid
        self.shots = []
        self.contexts = []

    def page(self, **kw):
        c = self.browser.new_context(viewport={"width": 1366, "height": 850}, **kw)
        self.contexts.append(c)
        return c.new_page()

    def shot(self, pg, label="", full=False):
        name = f"{self.tid}{('_' + label) if label else ''}.png"
        pg.screenshot(path=os.path.join(OUT, name), full_page=full)
        self.shots.append(name)
        return name

    def close(self):
        for c in self.contexts:
            try:
                c.close()
            except Exception:
                pass


def login(pg, user, pw, remember=False):
    pg.goto(BASE + "/admin/login/")
    pg.fill("#id_username", user)
    pg.fill("#id_password", pw)
    if remember:
        pg.check("input[name=remember]")
    pg.click("form button[type=submit]")
    pg.wait_for_load_state()
    return pg


def admin_page(ctx, user="admin"):
    pg = ctx.page()
    login(pg, user, PW)
    if "/admin/login/" in pg.url:
        raise RuntimeError(f"precondition failed: could not log in as {user}")
    return pg


def messages(pg):
    """Collect visible feedback text (flash messages, field errors, help-critical)."""
    sels = [".messages", ".error-message", ".w-field__errors", ".help-critical",
            ".errorlist", "[role=alert]", ".w-field--error", ".help-block"]
    out = []
    for s in sels:
        for el in pg.query_selector_all(s):
            try:
                t = " ".join(el.inner_text().split())
            except Exception:
                t = ""
            if t and t not in out and not t.startswith("Keyboard shortcuts") and "content checks guide" not in t:
                out.append(t)
    return " | ".join(out)[:600]


def click_action(pg, name):
    """Trigger a footer action (e.g. action-publish) that lives in the 'More actions' dropdown."""
    pg.evaluate(f"document.querySelector('button[name=\"{name}\"]').click()")
    _settle(pg)


def _settle(pg):
    pg.wait_for_load_state("networkidle")
    pg.wait_for_timeout(700)
    pg.wait_for_load_state("networkidle")


def save_draft(pg):
    pg.click("footer button:has-text('Save draft')")
    _settle(pg)


def set_field(pg, selector, value):
    pg.evaluate("([s,v])=>{const e=document.querySelector(s); e.removeAttribute('maxlength'); e.value=v; e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true}));}", [selector, value])


def new_blog_page(pg, title, slug, intro="QA test introduction text.", author=True):
    """Open 'Add blog page' and fill the mandatory fields (title, slug, one author)."""
    pg.goto(BASE + "/admin/pages/add/blog/blogpage/61/")
    pg.wait_for_load_state("networkidle")
    set_field(pg, "#id_title", title)
    if pg.query_selector("textarea#id_introduction"):
        pg.fill("textarea#id_introduction", intro)
    set_field(pg, "#id_slug", slug)
    if author:  # 'Authors' is a required chooser (min_num=1); choose person #1 (Roberta Johnson)
        pg.evaluate("document.querySelector('[name=\"blog_person_relationship-0-person\"]').value='1'")
    return pg


def page_id_from_url(url):
    m = re.search(r"/admin/pages/(\d+)/", url)
    return int(m.group(1)) if m else None


def status(url, **kw):
    return requests.get(BASE + url, allow_redirects=False, timeout=30, **kw).status_code


def user_pk(pg, username):
    pg.goto(BASE + f"/admin/users/?q={username}")
    for row in pg.query_selector_all("main table tbody tr"):
        if username in row.inner_text():
            a = row.query_selector("a[href*='/admin/users/edit/']")
            if a:
                return int(re.search(r"/edit/(\d+)/", a.get_attribute("href")).group(1))
    return None


def create_user(pg, username, email, p1, p2=None, groups=()):
    pg.goto(BASE + "/admin/users/new/")
    pg.fill("#id_username", username)
    pg.fill("#id_email", email)
    pg.fill("#id_first_name", "QA")
    pg.fill("#id_last_name", "Tester")
    pg.fill("#id_password1", p1)
    pg.fill("#id_password2", p2 if p2 is not None else p1)
    for g in groups:
        gid = {"Moderators": "1", "Editors": "2"}[g]
        pg.evaluate(f"document.querySelector('input[name=groups][value=\"{gid}\"]').checked=true")
    pg.click("main form button[type=submit]")
    pg.wait_for_load_state()


def logout(pg):
    pg.evaluate("""()=>{const f=document.querySelector("form[action$='/admin/logout/']"); if(f){f.submit(); return true;}
        const t=document.querySelector('input[name=csrfmiddlewaretoken]').value;
        const fm=document.createElement('form'); fm.method='post'; fm.action='/admin/logout/';
        const i=document.createElement('input'); i.name='csrfmiddlewaretoken'; i.value=t; fm.appendChild(i); document.body.appendChild(fm); fm.submit(); }""")
    pg.wait_for_url("**/admin/login/**")
    pg.wait_for_load_state()


def post_with_csrf(pg, path, fields=None):
    return pg.evaluate("""async ([p,f])=>{const t=document.querySelector('input[name=csrfmiddlewaretoken]')?.value || (document.cookie.match(/csrftoken=([^;]+)/)||[])[1];
        const fd=new FormData(); fd.append('csrfmiddlewaretoken',t); for(const k in f){fd.append(k,f[k]);}
        const r=await fetch(p,{method:'POST',body:fd,redirect:'follow'}); return r.status;}""", [path, fields or {}])


def last_reset_link(after_pos):
    with open(SERVER_LOG, encoding="utf-8", errors="ignore") as fh:
        fh.seek(after_pos)
        text = fh.read().replace("=\n", "")  # undo quoted-printable soft line breaks
    links = re.findall(r"https?://[^\s]+/admin/password_reset/confirm/[^\s]+/", text)
    return links[-1].replace("http://localhost:8000", BASE) if links else None


def log_size():
    return os.path.getsize(SERVER_LOG) if SERVER_LOG and os.path.exists(SERVER_LOG) else 0


# ================================================================ AUTH
@tc("TC-01", "Authentication", "Login with valid administrator credentials", "Positive", "EP (valid class)",
    "Admin account exists and is active", ["Open /admin/login/", "Enter username and password", "Click 'Sign in'"],
    "username=admin, password=<configured password>", "User is redirected to the Wagtail Dashboard", "FR-01")
def t01(c):
    pg = c.page(); login(pg, "admin", PW); c.shot(pg)
    ok = pg.url.rstrip("/").endswith("/admin") and "Dashboard" in pg.title()
    return f"Landed on {pg.url.replace(BASE,'')} - page title '{pg.title()}'", ok


@tc("TC-02", "Authentication", "Login with valid username and wrong password", "Negative", "EP (invalid class)",
    "Admin account exists", ["Open /admin/login/", "Enter admin / WrongPass!23", "Click 'Sign in'"],
    "username=admin, password=WrongPass!23", "Login refused with a generic error message; user stays on login page", "FR-01")
def t02(c):
    pg = c.page(); login(pg, "admin", "WrongPass!23"); c.shot(pg)
    msg = messages(pg) or pg.inner_text("main")[:200]
    ok = "/admin/login/" in pg.url and "didn't match" in msg
    return f"Stayed on login page. Message: '{msg[:120]}'", ok


@tc("TC-03", "Authentication", "Login with a username that does not exist", "Negative", "EP (invalid class)",
    "None", ["Open /admin/login/", "Enter ghost_user_xyz / any password", "Click 'Sign in'"],
    "username=ghost_user_xyz, password=Whatever#1", "Same generic message as a wrong password (no user enumeration)", "FR-01, NFR-03")
def t03(c):
    pg = c.page(); login(pg, "ghost_user_xyz", "Whatever#1"); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/login/" in pg.url and "didn't match" in msg
    return f"Message: '{msg[:120]}' (identical wording to TC-02: {ok})", ok


@tc("TC-04", "Authentication", "Submit login form with empty fields", "Negative", "EP (invalid: empty)",
    "None", ["Open /admin/login/", "Leave both fields blank", "Click 'Sign in'"],
    "username='', password=''", "Form is not submitted; required-field validation is shown", "FR-01")
def t04(c):
    pg = c.page(); pg.goto(BASE + "/admin/login/"); pg.click("form button[type=submit]"); pg.wait_for_timeout(500)
    c.shot(pg)
    valid = pg.evaluate("document.querySelector('#id_username').checkValidity()")
    vmsg = pg.evaluate("document.querySelector('#id_username').validationMessage")
    ok = ("/admin/login/" in pg.url) and not valid
    return f"Browser blocked submission; username field validationMessage='{vmsg}'", ok


@tc("TC-05", "Authentication", "Login attempt by a deactivated account", "Negative", "State transition (inactive state)",
    "Seeded account 'inactive' has is_active = False", ["Open /admin/login/", "Enter inactive / its password", "Click 'Sign in'"],
    "username=inactive", "Login refused; dashboard not accessible", "FR-01, FR-09")
def t05(c):
    pg = c.page(); login(pg, "inactive", PW); c.shot(pg)
    ok = "/admin/login/" in pg.url
    return f"Result URL {pg.url.replace(BASE,'')}; message '{messages(pg)[:100]}'", ok


@tc("TC-06", "Authentication", "Access an admin URL without being logged in", "Negative", "EP (invalid: anonymous)",
    "Browser has no session", ["Open /admin/pages/61/ directly"],
    "URL=/admin/pages/61/", "Redirect to login page with ?next= pointing back to the requested page", "FR-01, NFR-03")
def t06(c):
    pg = c.page(); pg.goto(BASE + "/admin/pages/61/"); c.shot(pg)
    ok = "/admin/login/" in pg.url and "next=" in pg.url
    return f"Redirected to {pg.url.replace(BASE,'')}", ok


@tc("TC-07", "Authentication", "Repeated failed logins (brute-force protection)", "Negative", "BVA (attempt count) / Security",
    "Test account qa_lock exists (password known)", ["Submit 10 wrong passwords for qa_lock", "Submit the correct password"],
    "10 x 'Wrong#Pass<n>' then correct password", "Account/IP is temporarily locked or throttled after repeated failures; correct password does not log in immediately", "NFR-03")
def t07(c):
    pg = c.page()
    for i in range(10):
        login(pg, "qa_lock", f"Wrong#Pass{i}")
    c.shot(pg, "after10fails")
    login(pg, "qa_lock", "Lock#Test2026")
    c.shot(pg, "correct_pw")
    logged_in = "/admin/login/" not in pg.url and "locked" not in pg.content().lower()
    body = (messages(pg) or pg.inner_text("body"))[:150].replace("\n", " ")
    return ("10 failed attempts were accepted without any lockout/delay; the 11th attempt with the correct password logged in immediately"
            if logged_in else f"Login blocked after repeated failures: '{body}'"), not logged_in


@tc("TC-08", "Authentication", "Logout terminates the session", "Positive", "State transition (logged-in -> logged-out)",
    "Admin is logged in", ["Log in", "Use Account menu > Log out", "Open /admin/ again"],
    "admin", "After logout /admin/ redirects to the login page", "FR-01")
def t08(c):
    pg = admin_page(c); logout(pg); c.shot(pg, "after_logout")
    pg.goto(BASE + "/admin/"); c.shot(pg, "revisit")
    ok = "/admin/login/" in pg.url
    return f"After logout, /admin/ -> {pg.url.replace(BASE,'')}", ok


@tc("TC-09", "Authentication", "Re-use an old session cookie after logout", "Negative", "Security / session",
    "Admin logged in; session cookie copied", ["Log in and copy sessionid cookie", "Log out", "Send a request to /admin/ with the old cookie"],
    "old sessionid", "Old session is invalid; server redirects to login (302)", "NFR-03")
def t09(c):
    pg = admin_page(c)
    sid = [k for k in pg.context.cookies() if k["name"] == "sessionid"][0]["value"]
    logout(pg)
    r = requests.get(BASE + "/admin/", cookies={"sessionid": sid}, allow_redirects=False)
    ok = r.status_code == 302 and "/admin/login/" in r.headers.get("Location", "")
    return f"Request with old cookie -> HTTP {r.status_code} Location={r.headers.get('Location')}", ok


@tc("TC-10", "Authentication", "'Remember me' unchecked creates a browser-session cookie", "Positive", "Decision table (remember flag)",
    "Admin account active", ["Log in without ticking 'Remember me'", "Inspect sessionid cookie expiry", "Log in again with 'Remember me' ticked"],
    "remember=False / True", "Unchecked: cookie expires at browser close (expires=-1). Checked: persistent cookie", "FR-01")
def t10(c):
    pg = c.page(); login(pg, "admin", PW, remember=False)
    e1 = [k for k in pg.context.cookies() if k["name"] == "sessionid"][0]["expires"]
    pg2 = c.page(); login(pg2, "admin", PW, remember=True); c.shot(pg2)
    e2 = [k for k in pg2.context.cookies() if k["name"] == "sessionid"][0]["expires"]
    days = (e2 - time.time()) / 86400 if e2 > 0 else 0
    ok = e1 == -1 and e2 > 0
    return f"Without remember: expires={e1} (session cookie). With remember: persistent, ~{days:.1f} days", ok


@tc("TC-11", "Authentication", "Open-redirect attempt through the ?next parameter", "Negative", "Security",
    "Admin account active", ["Open /admin/login/?next=https://evil.example.com/", "Log in with valid credentials"],
    "next=https://evil.example.com/", "After login the user stays on the CMS domain (dashboard)", "NFR-03")
def t11(c):
    pg = c.page(); pg.goto(BASE + "/admin/login/?next=https://evil.example.com/")
    pg.fill("#id_username", "admin"); pg.fill("#id_password", PW); pg.click("form button[type=submit]"); pg.wait_for_load_state()
    c.shot(pg)
    ok = pg.url.startswith(BASE)
    return f"Ended on {pg.url}", ok


@tc("TC-12", "Authentication", "Login with publicly documented default password", "Negative", "Security / error guessing",
    "Fresh installation following the official readme", ["Open /admin/login/", "Enter admin / changeme (documented in readme)"],
    "username=admin, password=changeme", "A deployed site must not accept the published default password", "NFR-03")
def t12(c):
    pg = c.page(); login(pg, "admin", DEFAULT_PW); c.shot(pg)
    inside = "/admin/login/" not in pg.url
    return ("Logged in as superuser with the documented default password 'changeme' (all 6 seeded accounts share it)"
            if inside else "Default password rejected"), not inside


# ================================================================ PASSWORD RESET
@tc("TC-13", "Password reset", "Request reset for a registered e-mail", "Positive", "EP (valid class)",
    "User qa_reset with e-mail qa.reset@example.com exists", ["Open /admin/password_reset/", "Enter registered e-mail", "Submit"],
    "qa.reset@example.com", "Confirmation page shown and a reset e-mail with a one-time link is sent", "FR-13")
def t13(c):
    pos = log_size()
    pg = c.page(); pg.goto(BASE + "/admin/password_reset/"); pg.fill("#id_email", "qa.reset@example.com")
    pg.click("form button[type=submit]"); pg.wait_for_load_state(); time.sleep(1); c.shot(pg)
    link = last_reset_link(pos)
    STATE["reset_link"] = link
    ok = "/password_reset/done/" in pg.url and link is not None
    return f"Redirected to {pg.url.replace(BASE,'')}; e-mail captured with reset link: {'yes' if link else 'no'}", ok


@tc("TC-14", "Password reset", "Request reset for an unregistered e-mail", "Negative", "EP (invalid class)",
    "None", ["Open /admin/password_reset/", "Enter nobody@example.com", "Submit"],
    "nobody@example.com", "Same confirmation page as TC-13 (no account enumeration) and no e-mail sent", "FR-13, NFR-03")
def t14(c):
    pos = log_size()
    pg = c.page(); pg.goto(BASE + "/admin/password_reset/"); pg.fill("#id_email", "nobody@example.com")
    pg.click("form button[type=submit]"); pg.wait_for_load_state(); time.sleep(1); c.shot(pg)
    link = last_reset_link(pos)
    ok = "/password_reset/done/" in pg.url and link is None
    return f"Redirected to {pg.url.replace(BASE,'')}; e-mail sent: {'yes' if link else 'no'}", ok


@tc("TC-15", "Password reset", "Request reset with malformed e-mail", "Negative", "EP (invalid format)",
    "None", ["Open /admin/password_reset/", "Enter 'not-an-email'", "Submit"],
    "not-an-email", "Validation error: enter a valid e-mail address", "FR-13")
def t15(c):
    pg = c.page(); pg.goto(BASE + "/admin/password_reset/"); pg.fill("#id_email", "not-an-email")
    pg.click("form button[type=submit]"); pg.wait_for_timeout(500); c.shot(pg)
    vm = pg.evaluate("document.querySelector('#id_email').validationMessage")
    ok = "/password_reset/" in pg.url and "done" not in pg.url and bool(vm)
    return f"Submission blocked; validationMessage='{vm}'", ok


@tc("TC-16", "Password reset", "Set a new password through the e-mailed link", "Positive", "State transition",
    "TC-13 executed (reset link available)", ["Open the reset link", "Enter new password twice", "Submit", "Log in with the new password"],
    "New password: Reset#Pass2026", "Password changed; login with the new password succeeds", "FR-13")
def t16(c):
    link = STATE.get("reset_link")
    if not link:
        return "Blocked: no reset link from TC-13", False
    pg = c.page(); pg.goto(link); pg.wait_for_load_state()
    STATE["reset_link_final"] = pg.url
    pg.fill("#id_new_password1", "Reset#Pass2026"); pg.fill("#id_new_password2", "Reset#Pass2026")
    pg.click("form button[type=submit]"); pg.wait_for_load_state(); c.shot(pg, "changed")
    pg2 = c.page(); login(pg2, "qa_reset", "Reset#Pass2026"); c.shot(pg2, "login")
    ok = "/admin/login/" not in pg2.url
    return f"Reset completed ({pg.url.replace(BASE,'')}); login with new password: {'success' if ok else 'failed'}", ok


@tc("TC-17", "Password reset", "Re-use a password-reset link a second time", "Negative", "State transition (invalid transition)",
    "TC-16 used the link", ["Open the same reset link again"],
    "Used reset link", "Link is rejected as invalid/expired", "FR-13, NFR-03")
def t17(c):
    link = STATE.get("reset_link")
    if not link:
        return "Blocked: no reset link from TC-13", False
    pg = c.page(); pg.goto(link); pg.wait_for_load_state(); c.shot(pg)
    txt = pg.inner_text("body").lower()
    ok = pg.query_selector("#id_new_password1") is None and ("invalid" in txt or "expired" in txt or "used" in txt)
    return "Second use shows: " + " ".join(pg.inner_text("main").split())[:140], ok


# ================================================================ USER MANAGEMENT
@tc("TC-18", "User management", "Create a new user with valid data", "Positive", "EP (valid class)",
    "Logged in as admin", ["Open Settings > Users > Add user", "Fill username, e-mail, names, password twice", "Tick group 'Editors'", "Save"],
    "qa_editor_<round>, qa.editor@example.com, Str0ng#Pass2026", "User created; success message shown; user listed", "FR-09")
def t18(c):
    pg = admin_page(c); u = f"qa_editor_{SFX}"
    create_user(pg, u, f"{u}@example.com", "Str0ng#Pass2026", groups=["Editors"]); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/users/" in pg.url and "new" not in pg.url and u in pg.content()
    return f"Message: '{msg[:120]}'", ok


@tc("TC-19", "User management", "Create user with non-matching password confirmation", "Negative", "EP (invalid)",
    "Logged in as admin", ["Open Add user", "Enter Password1 and a different Password2", "Save"],
    "Str0ng#Pass2026 / Str0ng#Pass2027", "Error: the two password fields didn't match; user not created", "FR-09")
def t19(c):
    pg = admin_page(c); create_user(pg, f"qa_mismatch_{SFX}", "mm@example.com", "Str0ng#Pass2026", "Str0ng#Pass2027"); c.shot(pg, full=True)
    msg = messages(pg)
    ok = "/admin/users/new/" in pg.url and "match" in msg.lower()
    return f"Error shown: '{msg[:150]}'", ok


@tc("TC-20", "User management", "Create user with an all-numeric password", "Negative", "EP (invalid: numeric)",
    "Logged in as admin", ["Open Add user", "Enter password 84736251 twice", "Save"],
    "84736251", "Rejected: password is entirely numeric", "FR-09, NFR-03")
def t20(c):
    pg = admin_page(c); create_user(pg, f"qa_numeric_{SFX}", "num@example.com", "84736251"); c.shot(pg, full=True)
    msg = messages(pg)
    ok = "/admin/users/new/" in pg.url and "numeric" in msg.lower()
    return f"Error shown: '{msg[:150]}'", ok


@tc("TC-21", "User management", "Password length one below minimum (7 chars)", "Negative", "BVA (min-1)",
    "Logged in as admin; minimum length = 8", ["Open Add user", "Enter 7-character password", "Save"],
    "Qx7#mKp (7)", "Rejected: password too short (minimum 8)", "FR-09")
def t21(c):
    pg = admin_page(c); create_user(pg, f"qa_len7_{SFX}", "l7@example.com", "Qx7#mKp"); c.shot(pg, full=True)
    msg = messages(pg)
    ok = "/admin/users/new/" in pg.url and "too short" in msg.lower()
    return f"Error shown: '{msg[:150]}'", ok


@tc("TC-22", "User management", "Password length exactly at minimum (8 chars)", "Positive", "BVA (min)",
    "Logged in as admin", ["Open Add user", "Enter 8-character password", "Save"],
    "Qx7#mKp2 (8)", "Accepted; user created", "FR-09")
def t22(c):
    pg = admin_page(c); u = f"qa_len8_{SFX}"; create_user(pg, u, "l8@example.com", "Qx7#mKp2"); c.shot(pg)
    ok = "/admin/users/new/" not in pg.url
    return f"Result: {'user created' if ok else 'rejected: ' + messages(pg)[:120]}", ok


@tc("TC-23", "User management", "Password length one above minimum (9 chars)", "Positive", "BVA (min+1)",
    "Logged in as admin", ["Open Add user", "Enter 9-character password", "Save"],
    "Qx7#mKp2z (9)", "Accepted; user created", "FR-09")
def t23(c):
    pg = admin_page(c); create_user(pg, f"qa_len9_{SFX}", "l9@example.com", "Qx7#mKp2z"); c.shot(pg)
    ok = "/admin/users/new/" not in pg.url
    return f"Result: {'user created' if ok else 'rejected: ' + messages(pg)[:120]}", ok


@tc("TC-24", "User management", "Create user with a duplicate username", "Negative", "EP (invalid: duplicate)",
    "User 'editor' already exists", ["Open Add user", "Enter username 'editor'", "Save"],
    "username=editor", "Error: a user with that username already exists", "FR-09")
def t24(c):
    pg = admin_page(c); create_user(pg, "editor", "dup@example.com", "Str0ng#Pass2026"); c.shot(pg, full=True)
    msg = messages(pg)
    ok = "/admin/users/new/" in pg.url and "already" in msg.lower()
    return f"Error shown: '{msg[:150]}'", ok


@tc("TC-25", "User management", "Create user with invalid e-mail address", "Negative", "EP (invalid format)",
    "Logged in as admin", ["Open Add user", "Enter e-mail 'qa@@example'", "Save"],
    "qa@@example", "Validation error for e-mail; user not created", "FR-09")
def t25(c):
    pg = admin_page(c); create_user(pg, f"qa_bademail_{SFX}", "qa@@example", "Str0ng#Pass2026"); pg.wait_for_timeout(300); c.shot(pg)
    vm = pg.evaluate("document.querySelector('#id_email') && document.querySelector('#id_email').validationMessage")
    ok = "/admin/users/new/" in pg.url
    return f"Not submitted; e-mail validationMessage='{vm}' {messages(pg)[:80]}", ok


@tc("TC-26", "User management", "Deactivate a user and attempt to log in", "Positive", "State transition (active -> inactive)",
    "TC-18 created qa_editor_<round>", ["Edit the user", "Untick 'Active'", "Save", "Try to log in as that user"],
    "qa_editor_<round>", "User saved as inactive; login is refused", "FR-09")
def t26(c):
    pg = admin_page(c); u = f"qa_editor_{SFX}"; pk = user_pk(pg, u)
    if not pk:
        return "Blocked: user from TC-18 not found", False
    pg.goto(BASE + f"/admin/users/edit/{pk}/")
    box = pg.query_selector("#id_is_active")
    if box.is_checked():
        pg.evaluate("document.querySelector('#id_is_active').click()")
    pg.click("main form button[type=submit]:has-text('Save')"); pg.wait_for_load_state(); c.shot(pg, "saved")
    p2 = c.page(); login(p2, u, "Str0ng#Pass2026"); c.shot(p2, "login")
    ok = "/admin/login/" in p2.url
    return f"User saved ({messages(pg)[:60]}); login afterwards: {'refused' if ok else 'ALLOWED'}", ok


@tc("TC-27", "User management", "Delete a user", "Positive", "EP (valid)",
    "TC-22 created qa_len8_<round>", ["Open user edit > Delete", "Confirm 'Yes, delete'"],
    "qa_len8_<round>", "User removed from the list; success message", "FR-09")
def t27(c):
    pg = admin_page(c); u = f"qa_len8_{SFX}"; pk = user_pk(pg, u)
    if not pk:
        return "Blocked: user from TC-22 not found", False
    pg.goto(BASE + f"/admin/users/delete/{pk}/"); pg.click("main form button[type=submit], main form input[type=submit]"); pg.wait_for_load_state()
    c.shot(pg); msg = messages(pg)
    gone = user_pk(pg, u) is None
    return f"Message '{msg[:80]}'; user still listed: {not gone}", gone


@tc("TC-28", "User management", "Editor (non-admin) tries to open user management", "Negative", "Decision table (role x action)",
    "Logged in as 'editor' (Editors group)", ["Log in as editor", "Open /admin/users/"],
    "editor", "Access denied; editor redirected with a permission message", "FR-09, FR-10")
def t28(c):
    pg = admin_page(c, "editor"); pg.goto(BASE + "/admin/users/"); c.shot(pg)
    ok = "/admin/users/" not in pg.url
    return f"Redirected to {pg.url.replace(BASE,'')} - '{messages(pg)[:80]}'", ok


# ================================================================ PAGES / POSTS
@tc("TC-29", "Content (blog posts)", "Create a blog post and save as draft", "Positive", "EP (valid)",
    "Logged in as admin", ["Pages > Blog > Add child page > Blog page", "Enter title and introduction", "Click 'Save draft'"],
    "Title='QA Sourdough Diary <round>'", "Page created as Draft; success message; not visible on public site", "FR-02")
def t29(c):
    pg = admin_page(c); title = f"QA Sourdough Diary {SFX}"
    slug = f"qa-sourdough-diary-{SFX}"; STATE["post_slug"] = slug
    new_blog_page(pg, title, slug); save_draft(pg); c.shot(pg)
    pid = page_id_from_url(pg.url); STATE["post_id"] = pid
    pub = status(f"/blog/{slug}/")
    ok = pid is not None and pub == 404
    return f"Message '{messages(pg)[:80]}'; page id={pid}; public URL /blog/{slug}/ -> HTTP {pub}", ok


@tc("TC-30", "Content (blog posts)", "Publish the draft blog post", "Positive", "State transition (draft -> live)",
    "TC-29 draft exists", ["Open the draft", "More actions > Publish"],
    "Page from TC-29", "Page becomes Live and is reachable on the public site (HTTP 200)", "FR-02")
def t30(c):
    pid = STATE.get("post_id")
    if not pid:
        return "Blocked: TC-29 failed", False
    pg = admin_page(c); pg.goto(BASE + f"/admin/pages/{pid}/edit/"); click_action(pg, "action-publish"); c.shot(pg, "admin")
    code = status(f"/blog/{STATE['post_slug']}/")
    p2 = c.page(); p2.goto(BASE + f"/blog/{STATE['post_slug']}/"); c.shot(p2, "public")
    return f"Message '{messages(pg)[:80]}'; public page HTTP {code}", code == 200


@tc("TC-31", "Content (blog posts)", "Create a page with an empty title", "Negative", "BVA (length 0) / EP",
    "Logged in as admin", ["Open Add Blog page", "Leave title empty", "Save draft"],
    "Title=''", "Validation error 'This field is required'; page not created", "FR-02")
def t31(c):
    pg = admin_page(c); new_blog_page(pg, "", slug=f"qa-empty-title-{SFX}"); save_draft(pg); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/pages/add/" in pg.url and "required" in msg.lower()
    return f"Stayed on add form; errors: '{msg[:150]}'", ok


@tc("TC-32", "Content (blog posts)", "Title of exactly 255 characters (maximum)", "Positive", "BVA (max)",
    "Logged in as admin; title max_length=255", ["Open Add Blog page", "Enter a 255-char title", "Save draft"],
    "'T'*255", "Page saved", "FR-02")
def t32(c):
    pg = admin_page(c); new_blog_page(pg, "T" * 254 + "X", slug=f"qa-title-255-{SFX}"); save_draft(pg); c.shot(pg)
    ok = "/admin/pages/add/" not in pg.url
    return f"Result: {'saved' if ok else 'rejected: ' + messages(pg)[:120]}", ok


@tc("TC-33", "Content (blog posts)", "Title of 256 characters (maximum + 1)", "Negative", "BVA (max+1)",
    "Logged in as admin", ["Remove client maxlength", "Enter a 256-char title", "Save draft"],
    "'T'*256", "Server rejects: at most 255 characters", "FR-02")
def t33(c):
    pg = admin_page(c); new_blog_page(pg, "T" * 256, slug=f"qa-title-256-{SFX}"); save_draft(pg); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/pages/add/" in pg.url and "255" in msg
    return f"Errors: '{msg[:160]}'", ok


@tc("TC-34", "Content (blog posts)", "Create a page with a duplicate slug under the same parent", "Negative", "EP (invalid: duplicate)",
    "Blog already has slug 'wild-yeast'", ["Open Add Blog page", "Title 'Duplicate', slug 'wild-yeast'", "Save draft"],
    "slug=wild-yeast", "Error: slug already in use; page not created", "FR-02")
def t34(c):
    pg = admin_page(c); new_blog_page(pg, "Duplicate slug test", slug="wild-yeast"); save_draft(pg); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/pages/add/" in pg.url and "in use" in msg.lower()
    return f"Errors: '{msg[:160]}'", ok


@tc("TC-35", "Content (blog posts)", "Create a page with an invalid slug", "Negative", "EP (invalid characters)",
    "Logged in as admin", ["Open Add Blog page", "Enter slug 'my post!!'", "Save draft"],
    "slug='my post!!'", "Validation error for slug; page not created", "FR-02")
def t35(c):
    pg = admin_page(c); new_blog_page(pg, "Invalid slug test", slug="my post!!"); save_draft(pg); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/pages/add/" in pg.url and "slug" in msg.lower()
    return f"Errors: '{msg[:160]}'", ok


@tc("TC-36", "Content (blog posts)", "Edit a published post and re-publish", "Positive", "State transition (live -> live+draft -> live)",
    "TC-30 post is live", ["Open the post", "Change title", "Save draft (public still shows old title)", "Publish"],
    "New title 'QA Sourdough Diary <round> (edited)'", "Draft changes hidden until publish; after publish the public page shows the new title", "FR-03")
def t36(c):
    pid = STATE.get("post_id")
    if not pid:
        return "Blocked: TC-29 failed", False
    pg = admin_page(c); pg.goto(BASE + f"/admin/pages/{pid}/edit/")
    newt = f"QA Sourdough Diary {SFX} (edited)"
    set_field(pg, "#id_title", newt); save_draft(pg)
    before = requests.get(BASE + f"/blog/{STATE['post_slug']}/").text
    click_action(pg, "action-publish"); c.shot(pg)
    after = requests.get(BASE + f"/blog/{STATE['post_slug']}/").text
    p2 = c.page(); p2.goto(BASE + f"/blog/{STATE['post_slug']}/"); c.shot(p2, "public")
    ok = "(edited)" not in before and "(edited)" in after
    return f"Draft saved: public showed edited title before publish={'(edited)' in before}; after publish={'(edited)' in after}", ok


@tc("TC-37", "Content (blog posts)", "Revision history records each change", "Positive", "Positive flow",
    "TC-36 executed", ["Open page History"], "Page from TC-29",
    "History lists creation, draft save and publish events", "FR-03")
def t37(c):
    pid = STATE.get("post_id")
    if not pid:
        return "Blocked", False
    pg = admin_page(c); pg.goto(BASE + f"/admin/pages/{pid}/history/"); c.shot(pg, full=True)
    rows = pg.query_selector_all("main table tbody tr")
    txt = pg.inner_text("main").lower()
    ok = len(rows) >= 3 and "publish" in txt
    return f"{len(rows)} history entries listed (contains 'publish': {'publish' in txt})", ok


@tc("TC-38", "Content (blog posts)", "Preview a draft before publishing", "Positive", "Positive flow",
    "TC-29 page exists", ["Edit page, change intro, Save draft", "Open 'View draft'"],
    "Intro 'Preview marker <round>'", "Draft view renders the unpublished change", "FR-03")
def t38(c):
    pid = STATE.get("post_id")
    if not pid:
        return "Blocked", False
    pg = admin_page(c); pg.goto(BASE + f"/admin/pages/{pid}/edit/")
    pg.fill("textarea#id_introduction", f"Preview marker {SFX}"); save_draft(pg)
    pg.goto(BASE + f"/admin/pages/{pid}/view_draft/"); c.shot(pg)
    ok = f"Preview marker {SFX}" in pg.content()
    return f"Draft view contains the unpublished text: {ok}", ok


@tc("TC-39", "Content (blog posts)", "Schedule a post to go live in the future", "Positive", "State transition (draft -> scheduled)",
    "Logged in as admin", ["Create page", "Set schedule: go-live = now + 2 days", "Publish"],
    "go_live_at = today+2d", "Page status 'Scheduled'; not visible publicly yet", "FR-03")
def t39(c):
    pg = admin_page(c); slug = f"qa-scheduled-{SFX}"
    new_blog_page(pg, f"QA Scheduled {SFX}", slug=slug)
    future = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
    set_field(pg, "#id_go_live_at", future)
    click_action(pg, "action-publish"); c.shot(pg)
    code = status(f"/blog/{slug}/")
    pid = page_id_from_url(pg.url)
    if pid is None:
        pg.goto(BASE + "/admin/pages/61/"); c.shot(pg, "list")
    txt = pg.inner_text("body").lower()
    ok = code == 404 and "/admin/pages/add/" not in pg.url
    return f"Message '{messages(pg)[:90]}'; public URL HTTP {code}; 'scheduled' shown: {'scheduled' in txt}", ok


@tc("TC-40", "Content (blog posts)", "Expiry date earlier than go-live date", "Negative", "Decision table (dates)",
    "Logged in as admin", ["Create page", "go-live = +5 days, expiry = +1 day", "Publish"],
    "go_live_at=+5d, expire_at=+1d", "Validation error: go-live must be before expiry", "FR-03")
def t40(c):
    pg = admin_page(c); new_blog_page(pg, f"QA Bad schedule {SFX}", slug=f"qa-bad-schedule-{SFX}")
    set_field(pg, "#id_go_live_at", (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d %H:%M"))
    set_field(pg, "#id_expire_at", (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M"))
    click_action(pg, "action-publish"); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/pages/add/" in pg.url and ("before" in msg.lower() or "expiry" in msg.lower())
    return f"Errors: '{msg[:160]}'", ok


@tc("TC-41", "Content (blog posts)", "Script tag in a page title is not executed", "Negative", "Security / error guessing",
    "Logged in as admin", ["Create post titled <script>alert('xss')</script> QA", "Publish", "Open public page"],
    "<script>alert('xss')</script> QA", "Title shown as text; no JavaScript dialog; HTML escaped", "NFR-03")
def t41(c):
    pg = admin_page(c); slug = f"qa-xss-{SFX}"
    new_blog_page(pg, "<script>alert('xss')</script> QA", slug=slug); click_action(pg, "action-publish")
    p2 = c.page(); dialogs = []
    p2.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    p2.goto(BASE + f"/blog/{slug}/"); p2.wait_for_timeout(800); c.shot(p2)
    raw = "<script>alert('xss')</script>" in requests.get(BASE + f"/blog/{slug}/").text
    ok = not dialogs and not raw
    return f"Dialogs fired: {len(dialogs)}; raw script tag in HTML: {raw}", ok


@tc("TC-42", "Content (blog posts)", "Unpublish a live post", "Positive", "State transition (live -> draft)",
    "TC-30 post is live", ["Open page > Unpublish", "Confirm"], "Post from TC-29",
    "Public URL returns 404; page remains in admin as Draft", "FR-04")
def t42(c):
    pid = STATE.get("post_id")
    if not pid:
        return "Blocked", False
    pg = admin_page(c); pg.goto(BASE + f"/admin/pages/{pid}/unpublish/"); pg.click("main form button[type=submit], main form input[type=submit]")
    pg.wait_for_load_state(); c.shot(pg)
    code = status(f"/blog/{STATE['post_slug']}/")
    return f"Message '{messages(pg)[:80]}'; public URL HTTP {code}", code == 404


@tc("TC-43", "Content (blog posts)", "Delete a page", "Positive", "Positive flow",
    "TC-29 page exists", ["Open page > Delete", "Confirm 'Yes, delete it'"], "Post from TC-29",
    "Page removed (admin edit URL 404); public URL 404", "FR-04")
def t43(c):
    pid = STATE.get("post_id")
    if not pid:
        return "Blocked", False
    pg = admin_page(c); pg.goto(BASE + f"/admin/pages/{pid}/delete/"); c.shot(pg, "confirm")
    pg.click("main form button[type=submit], main form input[type=submit]"); pg.wait_for_load_state(); c.shot(pg)
    r = pg.request.get(BASE + f"/admin/pages/{pid}/edit/")
    ok = r.status == 404
    return f"Message '{messages(pg)[:80]}'; admin edit URL now HTTP {r.status}", ok


@tc("TC-44", "Content (blog posts)", "Copy an existing page", "Positive", "Positive flow",
    "Blog post 'wild-yeast' exists", ["Open page > Copy", "New title/slug", "Submit"],
    "new_slug=qa-copy-<round>", "Copy created as a draft under the same parent", "FR-02")
def t44(c):
    pg = admin_page(c); pg.goto(BASE + "/admin/pages/62/copy/")
    pg.fill("#id_new_title", f"QA Copy {SFX}"); set_field(pg, "#id_new_slug", f"qa-copy-{SFX}")
    pg.click("main form button[type=submit], main form input[type=submit]"); pg.wait_for_load_state(); c.shot(pg)
    ok = f"QA Copy {SFX}" in pg.content()
    return f"Message '{messages(pg)[:100]}'; copy listed: {ok}", ok


@tc("TC-45", "Content (blog posts)", "Locked page cannot be edited by another user", "Negative", "State transition (unlocked -> locked)",
    "Admin locks blog post 'Tracking Wild Yeast'", ["Admin locks page", "Editor opens edit view", "Admin unlocks"],
    "Page id 62", "Editor sees the page is locked and cannot save changes", "FR-03")
def t45(c):
    pg = admin_page(c); pg.goto(BASE + "/admin/pages/62/edit/")
    post_with_csrf(pg, "/admin/pages/62/lock/")
    ed = admin_page(c, "editor"); ed.goto(BASE + "/admin/pages/62/edit/"); c.shot(ed)
    txt = ed.inner_text("body").lower()
    can_save = ed.query_selector("footer button:has-text('Save draft')") is not None and ed.query_selector("footer button:has-text('Save draft')").is_enabled()
    pg.goto(BASE + "/admin/pages/62/edit/"); post_with_csrf(pg, "/admin/pages/62/unlock/")
    ok = "locked" in txt and not can_save
    return f"Editor view mentions 'locked': {'locked' in txt}; save button usable: {can_save}", ok


# ================================================================ WORKFLOW
@tc("TC-46", "Moderation workflow", "Editor submits a page for moderation", "Positive", "State transition (draft -> in moderation)",
    "'Moderators approval' workflow active on site root", ["Log in as editor", "Create blog page", "Submit to Moderators approval"],
    "Title 'QA Workflow <round>'", "Page enters 'In Moderation'; not public", "FR-05")
def t46(c):
    pg = admin_page(c, "editor"); slug = f"qa-workflow-{SFX}"; STATE["wf_slug"] = slug
    new_blog_page(pg, f"QA Workflow {SFX}", slug=slug); click_action(pg, "action-submit"); c.shot(pg)
    edit = pg.query_selector(".messages a[href*='/edit/']")
    pid = page_id_from_url(edit.get_attribute("href")) if edit else None
    STATE["wf_id"] = pid
    txt = pg.inner_text("body").lower()
    ok = pid is not None and status(f"/blog/{slug}/") == 404 and ("moderation" in txt or "submitted" in txt)
    return f"Message '{messages(pg)[:100]}'; page id {pid}; public 404: {status(f'/blog/{slug}/') == 404}", ok


@tc("TC-47", "Moderation workflow", "Editor cannot publish directly (forged publish request)", "Negative", "Decision table (role x action) / Security",
    "Editors group lacks publish permission; editor owns an unlocked draft", ["As editor create and save a draft (not submitted)", "Inject a hidden 'action-publish' button into the edit form and submit it"],
    "Forged POST action-publish", "Publish is refused/ignored; page stays unpublished (public URL 404)", "FR-05, FR-10")
def t47(c):
    pg = admin_page(c, "editor"); slug = f"qa-forged-{SFX}"
    new_blog_page(pg, f"QA Forged publish {SFX}", slug); save_draft(pg)
    pid = page_id_from_url(pg.url)
    if not pid:
        return "Blocked: editor could not create draft", False
    pg.evaluate("""()=>{const f=document.querySelector('form#page-edit-form')||document.querySelector('main form[method=post]');
        const b=document.createElement('button'); b.name='action-publish'; b.value='action-publish'; b.type='submit'; b.style.display='none'; f.appendChild(b); b.click();}""")
    _settle(pg); c.shot(pg)
    code = status(f"/blog/{slug}/")
    return f"After forged publish the server responded: '{messages(pg)[:90] or 'edit form re-displayed'}'; public URL HTTP {code}", code == 404


@tc("TC-48", "Moderation workflow", "Moderator approves the submitted page", "Positive", "State transition (in moderation -> live)",
    "TC-46 page in moderation", ["Log in as moderator", "Open the page", "Click Approve (and publish)"],
    "moderator", "Page published; public URL 200", "FR-05")
def t48(c):
    pid = STATE.get("wf_id")
    if not pid:
        return "Blocked: TC-46 failed", False
    pg = admin_page(c, "moderator"); pg.goto(BASE + f"/admin/pages/{pid}/edit/")
    pg.wait_for_load_state("networkidle"); c.shot(pg, "before")
    label = pg.evaluate("""()=>{const b=Array.from(document.querySelectorAll('button[data-workflow-action-name=approve]')).find(x=>!x.dataset.workflowActionModalUrl);
        if(!b) return null; const t=b.innerText.trim(); b.click(); return t;}""")
    if not label:
        return "No 'Approve' workflow action available to the moderator", False
    _settle(pg); c.shot(pg)
    code = status(f"/blog/{STATE['wf_slug']}/")
    return f"Moderator clicked '{label}' -> '{messages(pg)[:80]}'; public URL HTTP {code}", code == 200


# ================================================================ MEDIA
def upload_image(pg, path, title):
    pg.goto(BASE + "/admin/images/add/")
    pg.fill("#id_title", title)
    pg.set_input_files("#id_file", path)
    pg.click("main form button[type=submit]"); pg.wait_for_load_state()


@tc("TC-49", "Media library", "Upload a valid JPEG image", "Positive", "EP (valid file type)",
    "Logged in as admin", ["Images > Add an image", "Title + choose valid_bread.jpg", "Upload"],
    "valid_bread.jpg (1200x800, 34 KB)", "Image saved and listed in the library", "FR-06")
def t49(c):
    pg = admin_page(c); upload_image(pg, os.path.join(DATA, "valid_bread.jpg"), f"QA Bread {SFX}"); c.shot(pg)
    ok = "/admin/images/add/" not in pg.url
    m = re.search(r"/admin/images/(\d+)/", pg.content())
    pg.goto(BASE + f"/admin/images/?q=QA%20Bread%20{SFX}"); c.shot(pg, "listing")
    hrefs = pg.evaluate("Array.from(document.querySelectorAll('a')).filter(a=>(a.innerText+a.title+(a.querySelector('img')?a.querySelector('img').alt:'')).includes('QA Bread')).map(a=>a.getAttribute('href'))")
    link = next((h for h in hrefs if re.search(r"/admin/images/(\d+)/", h or "")), None)
    if link:
        STATE["img_id"] = int(re.search(r"/admin/images/(\d+)/", link).group(1))
    return f"Message '{messages(pg)[:60]}'; image listed: {link is not None}", ok and link is not None


@tc("TC-50", "Media library", "Upload a text file renamed to .jpg", "Negative", "EP (invalid: content/extension mismatch)",
    "Logged in as admin", ["Images > Add", "Choose fake_image.jpg (plain text)", "Upload"],
    "fake_image.jpg", "Rejected: not a valid image", "FR-06, NFR-03")
def t50(c):
    pg = admin_page(c); upload_image(pg, os.path.join(DATA, "fake_image.jpg"), "QA fake"); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/images/add/" in pg.url and msg != ""
    return f"Errors: '{msg[:160]}'", ok


@tc("TC-51", "Media library", "Upload an executable as an image", "Negative", "EP (invalid extension)",
    "Logged in as admin", ["Images > Add", "Choose script.exe", "Upload"],
    "script.exe", "Rejected: unsupported file extension", "FR-06, NFR-03")
def t51(c):
    pg = admin_page(c); upload_image(pg, os.path.join(DATA, "script.exe"), "QA exe"); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/images/add/" in pg.url and ("extension" in msg.lower() or "format" in msg.lower() or "valid" in msg.lower())
    return f"Errors: '{msg[:160]}'", ok


@tc("TC-52", "Media library", "Upload image of exactly 10 MiB (limit)", "Positive", "BVA (max)",
    "Max upload size = 10 MiB (10,485,760 bytes)", ["Images > Add", "Choose 10,485,760-byte PNG", "Upload"],
    "size_limit_exact.png", "Accepted", "FR-06")
def t52(c):
    pg = admin_page(c); upload_image(pg, os.path.join(BIG, "size_limit_exact.png"), f"QA 10MiB {SFX}"); c.shot(pg)
    ok = "/admin/images/add/" not in pg.url
    return f"Result: {'accepted' if ok else 'rejected: ' + messages(pg)[:120]}", ok


@tc("TC-53", "Media library", "Upload image of 10 MiB + 1 byte", "Negative", "BVA (max+1)",
    "Max upload size = 10 MiB", ["Images > Add", "Choose 10,485,761-byte PNG", "Upload"],
    "size_limit_plus1.png", "Rejected: file too large (max 10.0 MB)", "FR-06")
def t53(c):
    pg = admin_page(c); upload_image(pg, os.path.join(BIG, "size_limit_plus1.png"), "QA 10MiB+1"); c.shot(pg)
    msg = messages(pg)
    ok = "/admin/images/add/" in pg.url and ("too large" in msg.lower() or "size" in msg.lower())
    return f"Errors: '{msg[:160]}'", ok


@tc("TC-54", "Media library", "Upload a PDF document", "Positive", "EP (valid)",
    "Logged in as admin", ["Documents > Add", "Title + menu.pdf", "Upload", "Download it from its public URL"],
    "menu.pdf", "Document stored and downloadable (HTTP 200)", "FR-06")
def t54(c):
    pg = admin_page(c); pg.goto(BASE + "/admin/documents/add/")
    pg.fill("#id_title", f"QA Menu {SFX}"); pg.set_input_files("#id_file", os.path.join(DATA, "menu.pdf"))
    pg.click("main form button[type=submit]"); pg.wait_for_load_state(); c.shot(pg)
    pg.goto(BASE + f"/admin/documents/?q=QA%20Menu%20{SFX}")
    hrefs = pg.evaluate("Array.from(document.querySelectorAll('a[href^=\"/documents/\"]')).map(a=>a.getAttribute('href'))")
    code = status(hrefs[0]) if hrefs else None
    return f"Message '{messages(pg)[:60]}'; download link {hrefs[:1]} -> HTTP {code}", code == 200


@tc("TC-55", "Media library", "Download recipe PDFs linked from public recipe pages", "Positive", "Positive flow / link check",
    "Demo content loaded (load_initial_data)", ["Open /recipes/southern-cornbread/ and /recipes/mincemeat-tart/", "Click the cookbook PDF links"],
    "/documents/1/..., /documents/2/...", "Both PDFs download (HTTP 200)", "FR-06")
def t55(c):
    pg = c.page(); res = []
    for u in ["/recipes/southern-cornbread/", "/recipes/mincemeat-tart/"]:
        pg.goto(BASE + u)
        for h in pg.evaluate("Array.from(document.querySelectorAll('a[href^=\"/documents/\"]')).map(a=>a.getAttribute('href'))"):
            res.append((h, status(h)))
    pg.goto(BASE + "/recipes/southern-cornbread/"); c.shot(pg, "recipe", full=True)
    if res:
        pg.goto(BASE + res[0][0]); c.shot(pg, "download")
    ok = res and all(s == 200 for _, s in res)
    return "; ".join(f"{h} -> HTTP {s}" for h, s in res) or "no links found", bool(ok)


@tc("TC-56", "Media library", "Delete an uploaded image", "Positive", "Positive flow",
    "TC-49 image exists", ["Open image > Delete", "Confirm"], "QA Bread <round>",
    "Image removed from library", "FR-06")
def t56(c):
    iid = STATE.get("img_id")
    if not iid:
        return "Blocked: TC-49 failed", False
    pg = admin_page(c); pg.goto(BASE + f"/admin/images/{iid}/delete/"); pg.click("main form button[type=submit], main form input[type=submit]")
    pg.wait_for_load_state(); c.shot(pg)
    r = pg.request.get(BASE + f"/admin/images/{iid}/")
    return f"Message '{messages(pg)[:60]}'; image edit URL now HTTP {r.status}", r.status == 404


# ================================================================ SEARCH
@tc("TC-57", "Search", "Public search for an existing term", "Positive", "EP (valid: matching term)",
    "Demo content loaded", ["Type 'bread' in the site search box", "Submit"], "q=bread",
    "Result list with at least one matching page", "FR-07")
def t57(c):
    pg = c.page(); pg.goto(BASE + "/"); pg.fill("#search-input", "bread"); pg.press("#search-input", "Enter"); pg.wait_for_load_state(); c.shot(pg)
    n = len(pg.query_selector_all(".search__results li"))
    return f"{n} results listed; intro: '{(pg.query_selector('.search__introduction').inner_text() if pg.query_selector('.search__introduction') else '')[:80]}'", n > 0


@tc("TC-58", "Search", "Public search for a term with no matches", "Negative", "EP (valid: non-matching)",
    "None", ["Search for 'zzqqxx'"], "q=zzqqxx", "Friendly 'No results found' message", "FR-07")
def t58(c):
    pg = c.page(); pg.goto(BASE + "/search/?q=zzqqxx"); c.shot(pg)
    ok = "No results found" in pg.content()
    return f"Message shown: {ok}", ok


@tc("TC-59", "Search", "Search with empty query", "Negative", "BVA (length 0)",
    "None", ["Open /search/?q="], "q=''", "Page loads without error (HTTP 200)", "FR-07")
def t59(c):
    pg = c.page(); r = pg.goto(BASE + "/search/?q="); c.shot(pg)
    return f"HTTP {r.status}", r.status == 200


@tc("TC-60", "Search", "Search with a 5,000-character query", "Negative", "BVA (very long input)",
    "None", ["Open /search/?q=<5000 x 'a'>"], "q='a'*5000", "No server error; handled gracefully", "FR-07, NFR-04")
def t60(c):
    t = time.time(); r = requests.get(BASE + "/search/?q=" + "a" * 5000); el = time.time() - t
    pg = c.page(); pg.goto(BASE + "/search/?q=" + "a" * 5000); c.shot(pg)
    return f"HTTP {r.status_code} in {el:.2f}s", r.status_code == 200


@tc("TC-61", "Search", "Script injection in the search box", "Negative", "Security / error guessing",
    "None", ["Search for <script>alert(1)</script>"], "q=<script>alert(1)</script>",
    "Query echoed as escaped text; no script execution", "NFR-03")
def t61(c):
    pg = c.page(); dialogs = []; pg.on("dialog", lambda d: (dialogs.append(1), d.dismiss()))
    pg.goto(BASE + "/search/?q=%3Cscript%3Ealert(1)%3C/script%3E"); pg.wait_for_timeout(600); c.shot(pg)
    raw = "<script>alert(1)</script>" in requests.get(BASE + "/search/?q=%3Cscript%3Ealert(1)%3C/script%3E").text
    return f"Dialogs: {len(dialogs)}; unescaped in HTML: {raw}", not dialogs and not raw


@tc("TC-62", "Search", "Admin page search finds content by title", "Positive", "EP (valid)",
    "Logged in as admin", ["Use admin search with 'yeast'"], "q=yeast", "'Tracking Wild Yeast' appears in results", "FR-07")
def t62(c):
    pg = admin_page(c); pg.goto(BASE + "/admin/pages/search/?q=yeast"); c.shot(pg)
    ok = "Wild Yeast" in pg.content()
    return f"'Tracking Wild Yeast' found: {ok}", ok


# ================================================================ CATEGORIES (snippets)
@tc("TC-63", "Categories (snippets)", "Create a new bread type category", "Positive", "EP (valid)",
    "Logged in as admin", ["Breads > Bread types > Add", "Title 'QA Sourdough <round>'", "Save"],
    "QA Sourdough <round>", "Category saved and listed", "FR-08")
def t63(c):
    pg = admin_page(c); pg.goto(BASE + "/admin/snippets/breads/breadtype/add/")
    pg.fill("#id_title", f"QA Sourdough {SFX}"); pg.click("footer button[type=submit]:has-text('Save'), main form button[type=submit]:has-text('Save')")
    pg.wait_for_load_state(); c.shot(pg)
    pg.goto(BASE + "/admin/snippets/breads/breadtype/")
    ok = f"QA Sourdough {SFX}" in pg.content()
    return f"Listed after save: {ok}", ok


@tc("TC-64", "Categories (snippets)", "Create a bread type with an empty title", "Negative", "EP (invalid: empty)",
    "Logged in as admin", ["Breads > Bread types > Add", "Leave title empty", "Save"],
    "title=''", "Validation error; nothing saved", "FR-08")
def t64(c):
    pg = admin_page(c); pg.goto(BASE + "/admin/snippets/breads/breadtype/add/")
    pg.evaluate("document.querySelector('#id_title').removeAttribute('required')")
    pg.click("footer button[type=submit]:has-text('Save'), main form button[type=submit]:has-text('Save')"); pg.wait_for_load_state(); c.shot(pg)
    msg = messages(pg)
    ok = "/add/" in pg.url and "required" in msg.lower()
    return f"Errors: '{msg[:120]}'", ok


@tc("TC-65", "Categories (snippets)", "Filter public breads by category", "Positive", "Positive flow",
    "Breads have bread types", ["Open /breads/", "Check bread type labels shown"], "/breads/",
    "Bread listing renders with category information", "FR-08")
def t65(c):
    pg = c.page(); r = pg.goto(BASE + "/breads/"); c.shot(pg, full=True)
    cards = len(pg.query_selector_all("main a[href^='/breads/']"))
    return f"HTTP {r.status}; {cards} bread links listed", r.status == 200 and cards > 0


# ================================================================ FORMS / REDIRECTS / API / ERRORS
def fill_contact(pg, subject="QA enquiry", name="QA Tester", email="qa@example.com", body="Testing the contact form."):
    pg.goto(BASE + "/contact-us/")
    pg.fill("#id_subject", subject); pg.fill("#id_your_name", name); pg.fill("#id_your_email", email)
    opts = pg.evaluate("Array.from(document.querySelectorAll('#id_purpose option')).map(o=>o.value).filter(v=>v)")
    if opts:
        pg.select_option("#id_purpose", opts[0])
    pg.fill("#id_body", body)


@tc("TC-66", "Contact form", "Submit the contact form with valid data", "Positive", "EP (valid)",
    "Contact page published", ["Open /contact-us/", "Fill all fields", "Submit"],
    "QA enquiry / QA Tester / qa@example.com", "Thank-you page shown; submission stored in Forms", "FR-11")
def t66(c):
    pg = c.page(); fill_contact(pg, subject=f"QA enquiry {SFX}"); pg.click("main form [type=submit]"); pg.wait_for_load_state(); c.shot(pg)
    thanks = pg.query_selector(".form-page-thanks") is not None
    ad = admin_page(c); ad.goto(BASE + "/admin/forms/submissions/69/"); c.shot(ad, "admin")
    stored = f"QA enquiry {SFX}" in ad.content()
    return f"Thank-you page: {thanks}; submission visible in admin: {stored}", thanks and stored


@tc("TC-67", "Contact form", "Submit the contact form with required fields empty", "Negative", "EP (invalid: empty)",
    "None", ["Open /contact-us/", "Clear every text field (Subject, Name, E-mail, Body)", "Bypass browser 'required' check", "Submit"],
    "Subject, Your Name, Your Email, Body = '' (Purpose is a drop-down with no empty option)",
    "Form not accepted; 'This field is required' shown under each of the 4 empty required fields", "FR-11")
def t67(c):
    pg = c.page(); pg.goto(BASE + "/contact-us/")
    pg.evaluate("document.querySelectorAll('main form [required]').forEach(e=>e.removeAttribute('required'))")
    for sel in ["#id_subject", "#id_your_name", "#id_your_email", "#id_body"]:
        pg.fill(sel, "")
    pg.click("main form [type=submit]"); pg.wait_for_load_state(); c.shot(pg, full=True)
    errs = pg.inner_text("main form").count("This field is required")
    ok = pg.query_selector(".form-page__thanks, .form-page-thanks") is None and errs == 4
    return (f"Form rejected; {errs} of 4 'This field is required' messages displayed"
            + (" - errors of Name, E-mail and Body are not rendered (only Subject's are)" if errs == 1 else "")), ok


@tc("TC-68", "Contact form", "Submit the contact form with an invalid e-mail", "Negative", "EP (invalid format)",
    "None", ["Fill form with e-mail 'qa.example.com'", "Submit"], "qa.example.com",
    "Rejected with e-mail validation error", "FR-11")
def t68(c):
    pg = c.page(); fill_contact(pg, email="qa.example.com")
    pg.evaluate("document.querySelector('#id_your_email').type='text'")
    pg.click("main form [type=submit]"); pg.wait_for_load_state(); c.shot(pg, full=True)
    rejected = pg.query_selector(".form-page-thanks") is None
    shown = "valid email" in pg.inner_text("main").lower()
    return (f"Submission rejected: {rejected}; e-mail error message displayed to user: {shown}"
            + ("" if shown else " (form re-displayed with no explanation)")), rejected and shown


@tc("TC-69", "Redirects", "Create a URL redirect", "Positive", "Positive flow",
    "Logged in as admin", ["Settings > Redirects > Add", "From /qa-old-<round>/ to /blog/", "Save", "Open old URL"],
    "/qa-old-<round>/ -> /blog/", "Old URL redirects (301/302) to the blog", "FR-12")
def t69(c):
    pg = admin_page(c); pg.goto(BASE + "/admin/redirects/add/")
    pg.fill("#id_old_path", f"/qa-old-{SFX}/"); pg.fill("#id_redirect_link", BASE + "/blog/")
    pg.click("main form button[type=submit]"); pg.wait_for_load_state(); c.shot(pg)
    r = requests.get(BASE + f"/qa-old-{SFX}/", allow_redirects=False)
    return f"HTTP {r.status_code} -> {r.headers.get('Location')}", r.status_code in (301, 302) and "/blog/" in r.headers.get("Location", "")


@tc("TC-70", "Public API", "Read-only API lists only live pages", "Positive", "Positive flow",
    "Draft page exists (TC-29 / TC-46 drafts)", ["GET /api/v2/pages/?type=blog.BlogPage&limit=20"],
    "API v2", "JSON list returned; unpublished drafts are not exposed", "FR-12")
def t70(c):
    r = requests.get(BASE + "/api/v2/pages/?type=blog.BlogPage&limit=20&fields=title")
    titles = [i["title"] for i in r.json().get("items", [])]
    leak = [t for t in titles if t.startswith("QA Scheduled") or t.startswith("QA Bad schedule")]
    pg = c.page(); pg.goto(BASE + "/api/v2/pages/?type=blog.BlogPage&limit=20&fields=title"); c.shot(pg)
    return f"HTTP {r.status_code}; {len(titles)} live blog pages; draft/scheduled leaked: {leak}", r.status_code == 200 and not leak


@tc("TC-71", "Public API", "Write API without credentials", "Negative", "EP (invalid: anonymous)",
    "None", ["POST /api/v3-preview/documents/ without Authorization header"], "multipart file",
    "HTTP 401 Unauthorized", "NFR-03")
def t71(c):
    r = requests.post(BASE + "/api/v3-preview/documents/", files={"file": ("x.txt", b"x")}, data={"title": "x"})
    return f"HTTP {r.status_code}: {r.text[:80]}", r.status_code == 401


@tc("TC-72", "Public API", "Write API using the token published in the project's .env.example", "Negative", "Security / error guessing",
    "Installation done per readme (cp .env.example .env; load_initial_data)", ["GET and POST /api/v3-preview/documents/ with 'Authorization: Bearer <token from .env.example>'"],
    "Publicly known token", "Token must not be valid on an installed site (HTTP 401)", "NFR-03")
def t72(c):
    h = {"Authorization": f"Bearer {API_TOKEN}"}
    r = requests.post(BASE + "/api/v3-preview/documents/", headers=h, files={"file": ("x.txt", b"x")}, data={"title": "probe"})
    who = requests.get(BASE + "/api/v3-preview/documents/", headers=h)
    ok = r.status_code == 401
    return (f"POST -> HTTP {r.status_code} ({'token accepted, request reached validation' if r.status_code in (200, 201, 422) else r.text[:60]})"), ok


@tc("TC-73", "Error handling", "Request a non-existent public URL", "Negative", "Error guessing",
    "None", ["Open /this-page-does-not-exist/"], "/this-page-does-not-exist/",
    "Branded 404 page with no technical/configuration details", "NFR-03, NFR-02")
def t73(c):
    pg = c.page(); r = pg.goto(BASE + "/this-page-does-not-exist/"); c.shot(pg)
    leak = "URLconf" in pg.content() or "Django tried these URL patterns" in pg.content()
    return f"HTTP {r.status}; technical URL-pattern list disclosed: {leak}", r.status == 404 and not leak


@tc("TC-74", "Error handling", "Submit an admin form without CSRF token", "Negative", "Security",
    "Logged in as admin", ["POST /admin/redirects/add/ without csrfmiddlewaretoken"], "forged POST",
    "HTTP 403 Forbidden (CSRF verification failed)", "NFR-03")
def t74(c):
    pg = admin_page(c)
    st = pg.evaluate("async()=>{const fd=new FormData(); fd.append('old_path','/csrf-test/'); const r=await fetch('/admin/redirects/add/',{method:'POST',body:fd,headers:{'X-CSRFToken':''}}); return r.status;}")
    return f"HTTP {st}", st == 403


@tc("TC-75", "Search", "Public search for a term containing a double quote (12\" baguette)", "Negative", "Error guessing / EP (special characters)",
    "None", ["Type 12\" baguette in the site search box", "Submit"], 'q=12" baguette',
    "Search handled gracefully (results or 'No results'), HTTP 200", "FR-07, NFR-04")
def t75(c):
    pg = c.page(); r = pg.goto(BASE + "/search/?q=12%22%20baguette"); c.shot(pg)
    codes = {q: status("/search/?q=" + q) for q in ["12%22%20baguette", "%22", "a%00b"]}
    return f"HTTP {r.status} for 12\" baguette; other inputs: {codes}", all(v == 200 for v in codes.values())


@tc("TC-76", "Media library", "Search the image and document libraries with a double quote", "Negative", "Error guessing / EP (special characters)",
    "Logged in as admin", ["Open Images, type \" in the search box", "Open Documents, type \" in the search box"], 'q="',
    "Library search handles the input (HTTP 200, no server error)", "FR-06, FR-07")
def t76(c):
    pg = admin_page(c); res = {}
    for lib in ["images", "documents"]:
        r = pg.goto(BASE + f"/admin/{lib}/?q=%22"); res[lib] = r.status; c.shot(pg, lib)
    return f"Images search HTTP {res['images']}; Documents search HTTP {res['documents']}", all(v == 200 for v in res.values())


@tc("TC-77", "Public API", "API page search with a double quote", "Negative", "Error guessing",
    "None", ['GET /api/v2/pages/?search=12"'], 'search=12"', "HTTP 200 (or 400 with a JSON error), never 500", "FR-12, NFR-04")
def t77(c):
    r = requests.get(BASE + "/api/v2/pages/?search=12%22")
    pg = c.page(); pg.goto(BASE + "/api/v2/pages/?search=12%22"); c.shot(pg)
    return f"HTTP {r.status_code}", r.status_code in (200, 400)


@tc("TC-78", "Media library", "Images render on public pages", "Positive", "Positive flow",
    "Demo content with images loaded", ["Open /, /breads/, /blog/, /gallery/", "Check every <img> loaded"], "4 public pages",
    "All images load (no broken images)", "FR-06")
def t78(c):
    pg = c.page(); broken = {}; total = 0
    for u in ["/", "/breads/", "/blog/", "/gallery/"]:
        pg.goto(BASE + u); pg.wait_for_load_state("networkidle")
        n = pg.evaluate("Array.from(document.images).filter(i=>i.src).length")
        b = pg.evaluate("Array.from(document.images).filter(i=>i.src && i.complete && i.naturalWidth===0).length")
        total += n
        if b:
            broken[u] = b
        if u == "/breads/":
            c.shot(pg)
    return f"{total} images checked; broken: {broken or 'none'}", not broken


@tc("TC-79", "Contact form", "E-mail field is empty when the form is opened", "Negative", "Error guessing / usability",
    "Contact page published", ["Open /contact-us/", "Inspect the 'Your Email' input", "Submit form without touching the e-mail field"],
    "Subject/Name/Body filled, e-mail untouched", "E-mail input is empty (example shown only as placeholder); submission without an e-mail is rejected", "FR-11")
def t79(c):
    pg = c.page(); pg.goto(BASE + "/contact-us/")
    val = pg.eval_on_selector("#id_your_email", "e=>e.value"); ph = pg.eval_on_selector("#id_your_email", "e=>e.placeholder")
    c.shot(pg, "form")
    pg.fill("#id_subject", f"QA prefill {SFX}"); pg.fill("#id_your_name", "QA Tester"); pg.fill("#id_body", "prefill check")
    pg.evaluate("document.querySelectorAll('main form [required]').forEach(e=>e.removeAttribute('required'))")
    pg.click("main form [type=submit]"); pg.wait_for_load_state(); c.shot(pg, "submitted")
    accepted = pg.query_selector(".form-page-thanks") is not None
    return f"E-mail input value='{val}', placeholder='{ph}'; submission without typing an e-mail accepted: {accepted}", val == "" and not accepted


@tc("TC-80", "Content (blog posts)", "Choose a featured image with the image chooser in the page editor", "Positive", "Positive flow (UI widget)",
    "Logged in as admin; images exist in the library", ["Open Add Blog page", "Click 'Choose an image'", "Pick the first image in the chooser dialog"],
    "First image in library", "Chooser dialog opens, lists images and the selected image is shown in the form", "FR-02, FR-06")
def t80(c):
    pg = admin_page(c); pg.goto(BASE + "/admin/pages/add/blog/blogpage/61/"); pg.wait_for_load_state("networkidle")
    pg.click("button:has-text('Choose an image')", timeout=5000)
    try:
        pg.wait_for_selector(".modal-dialog a.image-choice, .modal-dialog [data-chooser-modal-choice], .modal a[data-chooser-modal-choice]", timeout=8000)
    except Exception:
        c.shot(pg)
        return "Clicking 'Choose an image' did nothing - no chooser dialog opened within 8 s", False
    c.shot(pg, "dialog")
    pg.click(".modal-dialog a[data-chooser-modal-choice], .modal-dialog a.image-choice >> nth=0"); pg.wait_for_timeout(1500)
    chosen = pg.eval_on_selector("[name=image]", "e=>e.value")
    c.shot(pg)
    return f"Chooser dialog opened; selected image id stored in form: '{chosen}'", bool(chosen)


@tc("TC-81", "Media library", "Upload image of 10 MiB - 1 byte (just below the limit)", "Positive", "BVA (max-1)",
    "Max upload size = 10 MiB", ["Images > Add", "Choose 10,485,759-byte PNG", "Upload"],
    "size_limit_minus1.png", "Accepted", "FR-06")
def t81(c):
    pg = admin_page(c); upload_image(pg, os.path.join(BIG, "size_limit_minus1.png"), f"QA 10MiB-1 {SFX}"); c.shot(pg)
    ok = "/admin/images/add/" not in pg.url
    return f"Result: {'accepted' if ok else 'rejected: ' + messages(pg)[:120]}", ok


@tc("TC-82", "Content (blog posts)", "Title of 254 characters (maximum - 1)", "Positive", "BVA (max-1)",
    "Logged in as admin", ["Open Add Blog page", "Enter a 254-char title", "Save draft"],
    "'T'*254", "Page saved", "FR-02")
def t82(c):
    pg = admin_page(c); new_blog_page(pg, "T" * 253 + "Y", slug=f"qa-title-254-{SFX}"); save_draft(pg); c.shot(pg)
    ok = "/admin/pages/add/" not in pg.url
    return f"Result: {'saved' if ok else 'rejected: ' + messages(pg)[:120]}", ok


# ----------------------------------------------------------------- runner
def main():
    only = set(sys.argv[1:])
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("QA_CHROME", "/opt/pw-browsers/chromium"))
        for t in TESTS:
            if only and t["id"] not in only:
                continue
            c = Ctx(browser, t["id"])
            start = time.time()
            try:
                actual, ok = t["fn"](c)
                st = "Pass" if ok else "Fail"
            except Exception as e:
                actual, st = f"Execution error: {type(e).__name__}: {str(e).splitlines()[0][:200]}", "Error"
                traceback.print_exc()
            finally:
                c.close()
            rec = {k: v for k, v in t.items() if k != "fn"}
            rec.update(actual=actual, status=st, evidence=c.shots, duration_s=round(time.time() - start, 2),
                       executed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), round=ROUND)
            results.append(rec)
            print(f"{t['id']:6} {st:5} {t['scenario'][:55]:55} | {actual[:110]}", flush=True)
        browser.close()
    fn = os.path.join(OUT, "results.json")
    if only and os.path.exists(fn):
        old = {r["id"]: r for r in json.load(open(fn))}
        for r in results:
            old[r["id"]] = r
        results = [old[k] for k in sorted(old)]
    json.dump(results, open(fn, "w"), indent=2)
    ps = sum(r["status"] == "Pass" for r in results)
    print(f"\n{ps}/{len(results)} passed")


if __name__ == "__main__":
    main()
