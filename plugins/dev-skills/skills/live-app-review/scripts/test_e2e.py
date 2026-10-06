#!/usr/bin/env python3
"""End-to-end test of live-app-review: review.py, the real review-proxy.py, the fixture apps, and a headless browser.

Run: uv run --with playwright python scripts/test_e2e.py
Needs: Chromium (bundled with Playwright, else /usr/bin/chromium).
Everything runs in temp folders on 127.0.0.1. The fake tailscale (tests/fixtures/bin/tailscale) is first on PATH,
so no real tailnet, Docker, Cloudflare, or wrangler is touched. Logins and tokens are random values made at run time.

Phase 1 (no Funnel): up, auto-login, meta, tab notes, highlights, mocks, a comment with the app version, viewport and pins,
read-only toast, allowWrite, reset button, paused page, status, down.
Phase 2 (Funnel on, short ttl): stale comment from phase 1, expiry gives 410 for every method, the watchdog runs down,
and Funnel is turned off.
"""
import calendar
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

SKILL = Path(__file__).resolve().parent.parent
FIX = SKILL / "tests" / "fixtures"
REVIEW = SKILL / "scripts" / "review.py"
EXPECT_TIMEOUT = 10000
results = []


def check(name):
    def wrap(fn):
        t0 = time.time()
        try:
            fn()
            results.append((name, None))
            print(f"PASS  {name} ({time.time() - t0:.1f}s)", flush=True)
        except Exception as e:  # noqa: BLE001 - report every failure and go on
            results.append((name, e))
            print(f"FAIL  {name}: {type(e).__name__}: {str(e)[:600]}", flush=True)
        return fn
    return wrap


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def busy(port):
    try:
        socket.create_connection(("127.0.0.1", port), 0.3).close()
        return True
    except OSError:
        return False


def wait_for(fn, timeout=15, step=0.2):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(step)
    return False


def group_alive(pgid):
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                rest = (d / "stat").read_text().rsplit(")", 1)[1].split()
            except OSError:
                continue
            if int(rest[2]) == pgid and rest[0] != "Z":
                return True
    return False


def http(method, url, headers=None, data=None):
    """One request without redirects. Returns (status, headers, body text)."""
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as r:
            return r.status, r.headers, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode("utf-8", "replace")


class Review:
    """A temp review folder with the fixtures, random fake login and ports, and the fake tailscale first on PATH."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="lar-e2e-"))
        shutil.copytree(FIX, self.dir, ignore=shutil.ignore_patterns("bin", "__pycache__"), dirs_exist_ok=True)
        self.api, self.web, self.proxy = free_port(), free_port(), free_port()
        user, pw = "u" + secrets.token_hex(4), "p" + secrets.token_hex(8)
        (self.dir / ".fixture.env").write_text(f"FIXTURE_USER={user}\nFIXTURE_PASS={pw}\n")
        os.chmod(self.dir / ".fixture.env", 0o600)
        self.edit(lambda c: (c["apps"][0].update(port=self.api), c["apps"][1].update(port=self.web), c["proxy"].update(port=self.proxy),
                             c.pop("ttl", None), c.update(ttl="7d")))
        self.ts = self.dir / "ts"
        self.ts.mkdir()
        me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        self.env = dict(os.environ, PATH=f"{FIX / 'bin'}{os.pathsep}{os.environ['PATH']}", FAKE_TS_DIR=str(self.ts), FAKE_TS_OPERATOR=me)
        for k in ("REVIEW_TOKEN", "REVIEW_PROXY_SCRIPT"):  # this test uses the real proxy
            self.env.pop(k, None)
        self.pgids = set()

    def edit(self, fn):
        f = self.dir / "review.json"
        c = json.loads(f.read_text())
        fn(c)
        f.write_text(json.dumps(c, indent=1))

    def run(self, *args, timeout=90):
        r = subprocess.run([sys.executable, str(REVIEW), "-C", str(self.dir), *args], capture_output=True, text=True, timeout=timeout, env=self.env)
        st = self.state()
        for c in (st or {}).get("components", []):
            if c.get("pgid"):
                self.pgids.add(c["pgid"])
        return r

    def state(self):
        try:
            return json.loads((self.dir / ".review" / "state.json").read_text())
        except (OSError, ValueError):
            return None

    def link(self):
        r = self.run("link")
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    def local_url(self, link, path="/__review/"):
        """The link of `up` uses the public host when Funnel is on. The test opens the same token on 127.0.0.1."""
        return f"http://127.0.0.1:{self.proxy}{path}?t=" + link.split("t=", 1)[1]

    def calls(self):
        f = self.ts / "calls.log"
        return f.read_text().splitlines() if f.exists() else []

    def cleanup(self):
        try:
            self.run("down", timeout=60)
        except Exception:  # noqa: BLE001
            pass
        for g in self.pgids:
            try:
                os.killpg(g, signal.SIGKILL)
            except OSError:
                pass
        shutil.rmtree(self.dir, ignore_errors=True)


# ---- page helpers ----
def wait_frame(page, path="/"):
    page.wait_for_function(
        "p => { const f = document.getElementById('cmt-frame'); try { return f.contentDocument.readyState === 'complete' && f.contentDocument.location.pathname === p; } catch (e) { return false; } }",
        arg=path, timeout=EXPECT_TIMEOUT)
    page.wait_for_timeout(700)   # one layer poll (500 ms): the layer has bound the new document


def frame(page):
    return page.frame_locator("#cmt-frame")


def tab(page, title, path):
    page.get_by_role("tab", name=title).click()
    wait_frame(page, path)


def hl_marked(page):
    return page.evaluate("() => [...document.getElementById('cmt-frame').contentDocument.querySelectorAll('[data-cmt-hl]')].map(e => e.id)")


def pin_vs_box(page):
    """Pin centre and the centre of #home-box, both in wrapper coordinates."""
    return page.evaluate("""() => {
        const f = document.getElementById('cmt-frame'), fr = f.getBoundingClientRect();
        const r = f.contentDocument.getElementById('home-box').getBoundingClientRect();
        const p = document.querySelector('.cmt-pin').getBoundingClientRect();
        return { bx: fr.left + r.left, by: fr.top + r.top, bw: r.width, bh: r.height, px: p.left + p.width / 2, py: p.top + p.height / 2,
                 fw: Math.round(fr.width), fh: Math.round(fr.height) };
    }""")


def inside(b, slack=24):
    return b["bx"] - slack <= b["px"] <= b["bx"] + b["bw"] + slack and b["by"] - slack <= b["py"] <= b["by"] + b["bh"] + slack


def start_page(ctx, url):
    page = ctx.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.goto(url)
    page.wait_for_selector("#cmt-root[data-mode]", state="attached", timeout=EXPECT_TIMEOUT)
    wait_frame(page)
    return page


def phase1(browser):
    rv = Review()
    S = {}
    try:
        @check("e2e 1: review.py up starts the apps, the real proxy and the watchdog, and prints one local link")
        def _():
            r = rv.run("up")
            assert r.returncode == 0, r.stderr + r.stdout
            lines = r.stdout.splitlines()
            link = lines[lines.index("Share link:") + 1]
            assert link.startswith(f"http://127.0.0.1:{rv.proxy}/__review/?t="), link
            S["link"] = link
            st = rv.state()
            assert [c["name"] for c in st["components"]] == ["api", "web", "proxy", "watchdog"], st
            S["comps"] = st["components"]
            assert rv.run("status").returncode == 0

        if not S.get("link"):
            return rv, S
        ctx = browser.new_context(viewport={"width": 1440, "height": 1100})
        S["ctx"] = ctx
        base = f"http://127.0.0.1:{rv.proxy}"

        @check("e2e 2: the token link opens the wrapper, drops the token from the URL, and auto-login signs the iframe in")
        def _():
            S["page"] = page = start_page(ctx, S["link"])
            assert "t=" not in page.url, page.url
            expect(frame(page).locator("#me")).to_have_text("reviewer", timeout=EXPECT_TIMEOUT)
            expect(frame(page).locator("#token")).to_have_text("present", timeout=EXPECT_TIMEOUT)
            assert page.evaluate("() => window.cmt.mode()") == "shared"
            st, _h, _b = http("GET", base + "/__review/")
            assert st == 403, "no cookie, no access"

        page = S.get("page")
        if not page:
            return rv, S

        @check("e2e 3: meta shows the app version and the reset button is visible")
        def _():
            meta = page.evaluate("() => window.cmt.meta()")
            assert meta["version"] == "abc1234" and meta["resetEnabled"] is True and meta["readOnly"] is True and meta["expiresAt"], meta
            expect(page.locator("#cmt-reset")).to_be_visible(timeout=EXPECT_TIMEOUT)

        @check("e2e 4: tab notes and highlights follow the tabs")
        def _():
            expect(page.locator("#cmt-screen-note")).to_have_text("Start here. Press C to comment.", timeout=EXPECT_TIMEOUT)
            assert page.locator("#cmt-hl-toggle").get_attribute("hidden") is not None
            tab(page, "Orders", "/orders")
            expect(page.locator("#cmt-screen-note")).to_be_hidden(timeout=EXPECT_TIMEOUT)
            expect(page.locator("#cmt-hl-toggle")).to_be_visible(timeout=EXPECT_TIMEOUT)
            assert hl_marked(page) == ["order-1"], hl_marked(page)
            tab(page, "Settings", "/settings")
            expect(page.locator("#cmt-screen-note")).to_have_text("Saving is blocked in this review.", timeout=EXPECT_TIMEOUT)
            assert hl_marked(page) == ["save-settings"], hl_marked(page)

        @check("e2e 5: mock rules answer before the app: table hit, table miss, literal path, mocksFile; other paths reach the API")
        def _():
            tab(page, "Orders", "/orders")
            f = frame(page)
            expect(f.locator("#order-1")).to_contain_text('"source":"mock"', timeout=EXPECT_TIMEOUT)
            expect(f.locator("#order-1")).to_contain_text("Mock widget")
            expect(f.locator("#order-9")).to_contain_text("404")
            expect(f.locator("#order-9")).to_contain_text("mock: no such order")
            expect(f.locator("#order-special")).to_contain_text("a literal segment beats {id}")
            got = page.evaluate("() => fetch('/api/orders').then(r => r.json())")
            assert got["orders"][0]["source"] == "api", got

        @check("e2e 6: a comment gets the app version, and its pin stays on its element when the viewport changes")
        def _():
            tab(page, "Home", "/")
            frame(page).locator("#home-box").click()
            pop = page.locator(".cmt-pop")
            expect(pop).to_be_visible(timeout=EXPECT_TIMEOUT)
            pop.get_by_placeholder("Your name").fill("Ana")
            pop.get_by_label("Comment").fill("The box is too grey")
            pop.get_by_role("button", name="Save").click()
            expect(page.locator(".cmt-pin")).to_have_count(1, timeout=EXPECT_TIMEOUT)
            fetch_all = "() => fetch('/__review/api/comments?project=fixture-review').then(r => r.json())"
            assert wait_for(lambda: page.evaluate(fetch_all)["comments"], 8), "the comment never reached the proxy"
            comments = page.evaluate(fetch_all)["comments"]
            assert len(comments) == 1 and comments[0]["appVersion"] == "abc1234", comments
            assert page.locator(".cmt-pin.cmt-stale").count() == 0, "same version is not stale"
            desk = pin_vs_box(page)
            assert desk["fw"] == 1440 and inside(desk), desk
            page.click('[data-vp="mobile"]')
            page.wait_for_timeout(900)
            mob = pin_vs_box(page)
            assert mob["fw"] == 390 and mob["fh"] == 844 and inside(mob), mob
            assert abs(mob["px"] - desk["px"]) > 50, "the pin moved with the element"
            page.click('[data-vp="tablet"]')
            page.wait_for_timeout(900)
            tab_ = pin_vs_box(page)
            assert tab_["fw"] == 834 and inside(tab_), tab_
            page.click('[data-vp="desktop"]')
            page.wait_for_timeout(900)
            assert inside(pin_vs_box(page))

        @check("e2e 6b: Tablet and Mobile keep 834x1112 and 390x844 in a window that is shorter than the preset")
        def _():
            page.set_viewport_size({"width": 1440, "height": 700})
            size = lambda: page.evaluate("() => { const r = document.getElementById('cmt-frame').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }")  # noqa: E731
            try:
                page.click('[data-vp="tablet"]')
                page.wait_for_timeout(700)
                assert size() == [834, 1112], size()
                page.click('[data-vp="mobile"]')
                page.wait_for_timeout(700)
                assert size() == [390, 844], size()
                page.click('[data-vp="desktop"]')
                page.wait_for_timeout(700)
                assert size()[0] == 1440 and size()[1] <= 700, size()  # desktop fills the window again, no page scroll
                assert page.evaluate("() => document.documentElement.scrollHeight <= innerHeight")
            finally:
                page.set_viewport_size({"width": 1440, "height": 1100})

        @check("e2e 7: read-only blocks a POST with the toast, allowWrite lets one through, and nothing changed in the app")
        def _():
            page.get_by_role("button", name="Browse").click()
            tab(page, "Settings", "/settings")
            before = json.loads((rv.dir / ".fixture-state" / "state.json").read_text())["settings"]
            frame(page).locator("#save-settings").click()
            expect(page.locator("#cmt-toast")).to_have_class(re.compile(r"cmt-show"), timeout=EXPECT_TIMEOUT)
            expect(page.locator("#cmt-toast")).to_have_text("Read-only review: this change was not sent to the app.")
            expect(frame(page).locator("#result")).to_contain_text("read-only review", timeout=EXPECT_TIMEOUT)
            expect(frame(page).locator("#result")).to_contain_text("403")
            assert json.loads((rv.dir / ".fixture-state" / "state.json").read_text())["settings"] == before
            tab(page, "Home", "/")
            frame(page).locator("#create-order").click()
            expect(frame(page).locator("#result")).to_contain_text("201", timeout=EXPECT_TIMEOUT)

        @check("e2e 8: the reset button runs the fixture reset command, and every reviewer's changes go back to the seed")
        def _():
            orders = lambda: page.evaluate("() => fetch('/api/orders').then(r => r.json())")["orders"]  # noqa: E731
            assert len(orders()) == 3, "the allowed create-order added one"
            page.once("dialog", lambda d: d.accept())
            page.locator("#cmt-reset").click()
            expect(page.locator("#cmt-toast")).to_have_text("Demo data reset.", timeout=EXPECT_TIMEOUT)
            assert len(orders()) == 2
            wait_frame(page)
            expect(frame(page).locator("#me")).to_have_text("reviewer", timeout=EXPECT_TIMEOUT)  # the login ran again
            log = rv.dir / ".review" / "reset.log"
            assert log.exists() and oct(log.stat().st_mode & 0o777) == "0o600"
            page.once("dialog", lambda d: d.accept())
            page.locator("#cmt-reset").click()
            expect(page.locator("#cmt-toast")).to_contain_text("Reset is limited to once every 30 seconds", timeout=EXPECT_TIMEOUT)

        @check("e2e 9: a dead app gives the paused page (HTML and JSON) and status fails")
        def _():
            for c in rv.state()["components"]:
                if c["name"] in ("web", "api"):
                    os.killpg(c["pgid"], signal.SIGKILL)
            assert wait_for(lambda: not busy(rv.web) and not busy(rv.api), 5)
            # the browser sends the cookie. Playwright's own request client does not send a Secure cookie to http://127.0.0.1
            get = ("p => fetch(p, {headers: {Accept: p === '/' ? 'text/html' : 'application/json'}})"
                   ".then(async r => ({status: r.status, retry: r.headers.get('retry-after'), text: await r.text()}))")
            res = page.evaluate(get, "/")
            assert res["status"] == 503 and res["retry"] == "30" and "Review paused, try again later" in res["text"], res
            res = page.evaluate(get, "/api/orders")
            assert res["status"] == 503 and json.loads(res["text"]) == {"detail": "review paused", "retryAfterSeconds": 30}, res
            assert "token" not in res["text"].lower()
            s = rv.run("status")
            assert s.returncode == 1, s.stdout + s.stderr

        @check("e2e 10: down ends every process and port, removes the token, and keeps the comments")
        def _():
            ctx.close()
            d = rv.run("down")
            assert d.returncode == 0, d.stderr
            assert wait_for(lambda: not any(group_alive(c["pgid"]) for c in S["comps"]), 8)
            assert not any(busy(p) for p in (rv.api, rv.web, rv.proxy))
            assert rv.state() is None and not (rv.dir / ".review" / "token").exists() and not list((rv.dir / ".review").glob("*.pid"))
            assert (rv.dir / ".review" / "comments.json").exists()
            assert rv.run("down").returncode == 0
    except BaseException:
        rv.cleanup()
        raise
    return rv, S


def phase2(browser, rv):
    """Same folder: the comment from phase 1 is still there, the app version changed, Funnel is on, and the ttl is short."""
    rv.edit(lambda c: c.update(appVersion="def5678", ttl="25s"))
    S = {}

    @check("e2e 11: up --funnel turns Funnel on through the fake tailscale and prints the public link")
    def _():
        r = rv.run("up", "--funnel")
        assert r.returncode == 0, r.stderr + r.stdout
        link = r.stdout.splitlines()[r.stdout.splitlines().index("Share link:") + 1]
        assert link.startswith("https://demo-node.tail0000.ts.net/__review/?t="), link
        S["link"], S["comps"] = link, rv.state()["components"]
        assert any(c.startswith("funnel --bg --https=443 http://127.0.0.1:") for c in rv.calls()), rv.calls()
        assert [c["name"] for c in S["comps"]] == ["api", "web", "proxy", "watchdog"]

    if not S.get("link"):
        return
    base = f"http://127.0.0.1:{rv.proxy}"
    wd = [c for c in S["comps"] if c["name"] == "watchdog"][0]
    os.kill(wd["pid"], signal.SIGSTOP)   # hold the watchdog, so the proxy shows its 410 page before down runs (contract R2)

    @check("e2e 12: a comment from the older app version shows as stale with both actions")
    def _():
        ctx = browser.new_context(viewport={"width": 1440, "height": 1100})
        try:
            page = start_page(ctx, rv.local_url(S["link"]))
            expect(page.locator(".cmt-pin")).to_have_count(1, timeout=EXPECT_TIMEOUT)
            expect(page.locator(".cmt-pin.cmt-stale")).to_have_count(1, timeout=EXPECT_TIMEOUT)
            page.locator(".cmt-pin.cmt-stale").click()
            pop = page.locator(".cmt-pop")
            expect(pop.locator("em.cmt-from")).to_have_text("from abc1234", timeout=EXPECT_TIMEOUT)
            assert pop.locator("button.cmt-still").inner_text() == "Still an issue"
            assert pop.locator("button.cmt-fixed").inner_text() == "Resolved in def5678"
            assert page.evaluate("() => window.cmt.meta().version") == "def5678"
        finally:
            ctx.close()

    @check("e2e 13: after the expiry time every request answers 410 before the token gate, and no cookie is set")
    def _():
        exp = rv.state()["expiresAt"]
        end = calendar.timegm(time.strptime(exp, "%Y-%m-%dT%H:%M:%SZ"))
        assert wait_for(lambda: time.time() > end + 0.5, 60, 0.5)
        token_url = rv.local_url(S["link"])
        for method, url in (("GET", base + "/__review/"), ("GET", token_url), ("POST", base + "/api/orders"), ("DELETE", base + "/api/orders/1"),
                            ("GET", base + "/__review/meta"), ("HEAD", base + "/")):
            st, h, body = http(method, url, headers={"Accept": "text/html"}, data=b"{}" if method == "POST" else None)
            assert st == 410, (method, url.split("?")[0], st)
            assert "set-cookie" not in {k.lower() for k in h.keys()}
            if method != "HEAD":
                assert "This review has ended" in body and "Review ended" in body
        assert rv.state() is not None, "the held watchdog has not run yet"

    @check("e2e 14: the watchdog runs down: processes and ports end, Funnel is turned off, the log says why")
    def _():
        os.kill(wd["pid"], signal.SIGCONT)
        assert wait_for(lambda: rv.state() is None, 25), "the watchdog did not run down"
        assert wait_for(lambda: not any(group_alive(c["pgid"]) for c in S["comps"]), 12), "a process group is still alive"
        assert not any(busy(p) for p in (rv.api, rv.web, rv.proxy))
        assert any(c.startswith("funnel --https=443 off") for c in rv.calls()), rv.calls()
        assert "expired: running down" in (rv.dir / ".review" / "watchdog.log").read_text()
        assert not (rv.dir / ".review" / "token").exists()
        assert rv.run("down").returncode == 0, "down after the watchdog is still safe"


def main():
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception:  # noqa: BLE001 - bundled browser missing
            browser = p.chromium.launch(headless=True, executable_path="/usr/bin/chromium")
        rv = None
        try:
            rv, _S = phase1(browser)
            if rv and rv.state() is None and all(e is None for _n, e in results):
                phase2(browser, rv)
        finally:
            browser.close()
            if rv:
                rv.cleanup()
    failed = [n for n, e in results if e]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
