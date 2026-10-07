#!/usr/bin/env python3
"""Headless test of the frame-mode layer: tab notes, highlights, viewport, app version, read-only toast, reset button.

Run: uv run --with playwright python scripts/test_layer_frame.py
Needs: Chromium (bundled, else /usr/bin/chromium). The sibling mockup-review skill holds inject.py and the static template.
A small stub server plays the proxy: it serves the wrapper with a generated cmt-config, the fixture pages,
/__review/meta, /__review/reset, a comments API, and a read-only 403. It does not use review-proxy.py.
Everything stays on 127.0.0.1. Nothing is deployed.
"""
import copy
import http.server
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

SKILL = Path(__file__).resolve().parent.parent
MOCKUP = SKILL.parent / "mockup-review"
FIXTURES = SKILL / "tests" / "fixtures"
FRAME_TEMPLATE = SKILL / "assets" / "template" / "review-frame.html"
STATIC_TEMPLATE = MOCKUP / "assets" / "template" / "index.html"
EXPECT_TIMEOUT = 8000
results = []

SCREENS = [
    {"id": "home", "title": "Home", "src": "/", "note": "Start here. Press C to comment."},
    {"id": "orders", "title": "Orders", "src": "/orders", "highlight": "#order-1"},
    {"id": "settings", "title": "Settings", "src": "/settings", "note": "Saving is blocked in this review.", "highlight": "#save-settings"},
    {"id": "errors", "title": "Errors", "src": "/errors"},
]
PAGES = {"/": "index.html", "/orders": "orders.html", "/settings": "settings.html", "/errors": "errors.html"}


def check(name):
    """Register a test. A failure is recorded and the run continues."""
    def wrap(fn):
        t0 = time.time()
        try:
            fn()
            results.append((name, None))
            print(f"PASS  {name} ({time.time() - t0:.1f}s)", flush=True)
        except Exception as e:  # noqa: BLE001 - report every failure
            results.append((name, e))
            print(f"FAIL  {name}: {type(e).__name__}: {str(e)[:400]}", flush=True)
        return fn
    return wrap


# ---- Stub of the proxy ----
class Stub:
    """One stub server. Tests change its fields before they open a page."""

    def __init__(self):
        self.screens = copy.deepcopy(SCREENS)
        self.meta = {"version": "new2222", "expiresAt": None, "readOnly": True, "resetEnabled": False}
        self.meta_status = 200
        self.comments = []          # served by the comments API
        self.posts = []             # every POST/PATCH body of the comments API
        self.resets = []            # headers of every POST /__review/reset
        self.reset_answer = (200, {"ok": True, "durationMs": 5})
        self.sessions = 0
        stub = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):  # quiet
                pass

            def send(self, status, body, ctype="application/json; charset=utf-8", extra=None):
                data = body if isinstance(body, bytes) else (json.dumps(body) if not isinstance(body, str) else body).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def body(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    return json.loads(raw) if raw else {}
                except ValueError:
                    return {}

            def wrapper(self):
                cfg = {"project": "fixture-review", "title": "Fixture shop review", "version": "v1", "reviewNote": "Sample data only.",
                       "apiBase": "/__review/api/comments", "frame": {"screens": stub.screens}}
                text = json.dumps(cfg).replace("<", "\\u003c")
                html = FRAME_TEMPLATE.read_text(encoding="utf-8")
                html = re.sub(r'(<script type="application/json" id="cmt-config">).*?(</script>)', lambda m: m.group(1) + text + m.group(2), html, count=1, flags=re.S)
                self.send(200, html, "text/html; charset=utf-8")

            def do_GET(self):
                path = urlsplit(self.path).path
                if path in ("/__review/", "/__review/index.html"):
                    return self.wrapper()
                if path in ("/__review/layer.css", "/__review/layer.js"):   # the real proxy serves the same two files
                    return self.send(200, (MOCKUP / "assets" / "layer" / path.rsplit("/", 1)[1]).read_bytes(), "text/css" if path.endswith(".css") else "text/javascript")
                if path == "/__review/meta":
                    return self.send(stub.meta_status, stub.meta if stub.meta_status == 200 else {"error": "x"})
                if path == "/__review/session":
                    stub.sessions += 1
                    return self.send(200, {"store": []})
                if path == "/__review/api/comments":
                    return self.send(200, {"comments": stub.comments})
                if path in PAGES:
                    return self.send(200, (FIXTURES / "app" / PAGES[path]).read_bytes(), "text/html; charset=utf-8")
                if path == "/api/me":
                    return self.send(401, {"detail": "no"})
                return self.send(404, {"detail": "not found"})

            def do_POST(self):
                path = urlsplit(self.path).path
                if path == "/__review/api/comments":
                    b = self.body()
                    stub.posts.append(("POST", b))
                    if b.get("type") == "reply":
                        for c in stub.comments:
                            if c["id"] == b.get("commentId"):
                                c["replies"].append({k: b[k] for k in ("id", "author", "text", "createdAt")})
                    else:
                        c = {k: v for k, v in b.items() if k not in ("type", "project")}
                        c.setdefault("replies", [])
                        stub.comments.append(c)
                    return self.send(200, {"ok": True})
                if path == "/__review/reset":
                    stub.resets.append({k.lower(): v for k, v in self.headers.items()})
                    status, body = stub.reset_answer
                    return self.send(status, body)
                if path == "/api/settings":
                    self.body()
                    return self.send(403, {"detail": "read-only review"}, extra={"X-Review-Read-Only": "1"})
                if path == "/api/forbidden":
                    self.body()
                    return self.send(403, {"detail": "no"})
                return self.send(404, {"detail": "not found"})

            def do_PATCH(self):
                if urlsplit(self.path).path == "/__review/api/comments":
                    b = self.body()
                    stub.posts.append(("PATCH", b))
                    for c in stub.comments:
                        if c["id"] == b.get("id") and "resolved" in b:
                            c["resolved"] = b["resolved"]
                    return self.send(200, {"ok": True})
                return self.send(404, {"detail": "not found"})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def seed(cid, **kw):
    c = {"id": cid, "n": kw.pop("n", 1), "screen": "path:/", "version": "v1", "path": "#home-title", "fx": 0.5, "fy": 0.5, "pageX": 100, "pageY": 100,
         "where": "Fixture shop", "text": "Old problem " + cid, "author": "Ana", "createdAt": "2026-10-01T10:00:00.000Z", "resolved": False,
         "replies": [], "appVersion": ""}
    c.update(kw)
    return c


# ---- Page helpers ----
def open_review(ctx, stub, hash_=""):
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(stub.base + "/__review/" + hash_)
    page.wait_for_selector("#cmt-root[data-mode]", state="attached")
    page.errors = errors
    wait_frame(page)
    return page


def wait_frame(page, path="/"):
    page.wait_for_function(
        "p => { const f = document.getElementById('cmt-frame'); try { return f.contentDocument.readyState === 'complete' && f.contentDocument.location.pathname === p; } catch (e) { return false; } }",
        arg=path, timeout=EXPECT_TIMEOUT)
    page.wait_for_timeout(700)   # one syncFrame poll (500 ms): the layer has bound the new document


def frame_of(page):
    return page.frame_locator("#cmt-frame")


def tab(page, title):
    page.get_by_role("tab", name=title).click()


def pref(page, key):
    return page.evaluate("k => { const p = JSON.parse(localStorage.getItem('cmt:fixture-review:prefs') || '{}'); return p[k]; }", key)


def frame_rect(page):
    return page.evaluate("() => { const r = document.getElementById('cmt-frame').getBoundingClientRect(); return {w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.left)}; }")


def hl_marked(page):
    return page.evaluate("() => [...document.getElementById('cmt-frame').contentDocument.querySelectorAll('[data-cmt-hl]')].map(e => e.id)")


def set_name(page, name="Ana"):
    page.evaluate("n => { const k = 'cmt:fixture-review:prefs'; const p = JSON.parse(localStorage.getItem(k) || '{}'); p.name = n; localStorage.setItem(k, JSON.stringify(p)); }", name)


def run_all(browser):
    new_ctx = lambda **kw: browser.new_context(viewport={"width": 1440, "height": 1100}, **kw)  # noqa: E731

    # ---- Static checks ----
    @check("wrapper template: it loads the layer from /__review and holds no copy, and keeps cmtLogin")
    def _():
        html = FRAME_TEMPLATE.read_text(encoding="utf-8")
        assert 'href="layer.css"' in html and 'src="layer.js"' in html and "cmt:begin" not in html and "window.cmt = " not in html
        assert html.count('id="cmt-config"') == 1, "the wrapper needs exactly one cmt-config block"
        assert "function cmtLogin" in html and "window.cmtFrameReady" in html, "the wrapper keeps cmtLogin and cmtFrameReady"

    stub = Stub()
    stub.meta = {"version": "new2222", "expiresAt": None, "readOnly": True, "resetEnabled": False}

    # ---- L8: tab note and highlights ----
    @check("L8: the tab note follows the active tab and is hidden when the tab has no note")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        note = page.locator("#cmt-screen-note")
        assert note.get_attribute("role") == "note"
        expect(note).to_have_text("Start here. Press C to comment.", timeout=EXPECT_TIMEOUT)
        assert page.evaluate("() => { const n = document.getElementById('cmt-screen-note'); const f = document.getElementById('cmt-frame'); return n.nextElementSibling === f && n.previousElementSibling.localName === 'cmt-tabs'; }"), "note sits between the tab bar and the iframe"
        tab(page, "Orders")
        wait_frame(page, "/orders")
        expect(note).to_be_hidden(timeout=EXPECT_TIMEOUT)
        assert note.get_attribute("hidden") is not None
        tab(page, "Settings")
        wait_frame(page, "/settings")
        expect(note).to_have_text("Saving is blocked in this review.", timeout=EXPECT_TIMEOUT)
        ctx.close()

    @check("L8: the note is plain text, not HTML")
    def _():
        s2 = Stub()
        s2.screens[0]["note"] = "<b id=x>bold</b> <img src=x onerror=window.pwned=1>"
        ctx = new_ctx()
        page = open_review(ctx, s2)
        assert page.locator("#cmt-screen-note b").count() == 0
        assert "<b id=x>" in page.locator("#cmt-screen-note").inner_text()
        assert page.evaluate("() => window.pwned") is None
        ctx.close()
        s2.close()

    @check("L8: highlight toggle shows only on tabs with a selector, marks elements, and remembers its state")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        toggle = page.locator("#cmt-hl-toggle")
        assert toggle.get_attribute("hidden") is not None, "home has no highlight, so the toggle is hidden"
        assert hl_marked(page) == []
        tab(page, "Orders")
        wait_frame(page, "/orders")
        expect(toggle).to_be_visible(timeout=EXPECT_TIMEOUT)
        assert toggle.inner_text() == "Highlights" and toggle.get_attribute("aria-pressed") == "true"
        assert hl_marked(page) == ["order-1"], hl_marked(page)
        outline = page.evaluate("() => { const d = document.getElementById('cmt-frame').contentDocument; return getComputedStyle(d.getElementById('order-1')).outlineWidth; }")
        assert outline == "3px", outline
        assert page.evaluate("() => document.getElementById('cmt-frame').contentDocument.querySelectorAll('#cmt-hl-style').length") == 1
        # the marks survive a DOM change (the MutationObserver must not loop or drop them)
        page.evaluate("() => { const d = document.getElementById('cmt-frame').contentDocument; d.body.append(Object.assign(d.createElement('p'), { textContent: 'later' })); }")
        page.wait_for_timeout(500)
        assert hl_marked(page) == ["order-1"]
        toggle.click()
        assert toggle.get_attribute("aria-pressed") == "false" and hl_marked(page) == []
        assert pref(page, "highlight") is False
        page.reload()
        page.wait_for_selector("#cmt-root[data-mode]", state="attached")
        wait_frame(page)
        tab(page, "Orders")
        wait_frame(page, "/orders")
        assert toggle.get_attribute("aria-pressed") == "false" and hl_marked(page) == [], "the choice persists"
        toggle.click()
        assert hl_marked(page) == ["order-1"]
        tab(page, "Settings")
        wait_frame(page, "/settings")
        assert hl_marked(page) == ["save-settings"]
        tab(page, "Home")
        wait_frame(page, "/")
        assert hl_marked(page) == []
        ctx.close()

    @check("L8: a bad selector marks nothing and raises no error; the selector never enters a stylesheet")
    def _():
        s2 = Stub()
        s2.screens = [{"id": "home", "title": "Home", "src": "/"}, {"id": "bad", "title": "Bad", "src": "/orders", "highlight": "###[["}]
        ctx = new_ctx()
        page = open_review(ctx, s2)
        tab(page, "Bad")
        wait_frame(page, "/orders")
        assert hl_marked(page) == []
        assert page.errors == [], page.errors
        css = page.evaluate("() => { const d = document.getElementById('cmt-frame').contentDocument; return [...d.querySelectorAll('style')].map(s => s.textContent).join(' '); }")
        assert "###" not in css
        ctx.close()
        s2.close()

    # ---- L13: viewport ----
    @check("L13: viewport selector sets iframe sizes, grey backdrop, html class, and the saved choice")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        group = page.locator("#cmt-viewport")
        assert group.get_attribute("role") == "group" and group.get_attribute("aria-label") == "Viewport"
        btns = page.locator("#cmt-viewport button.cmt-vp")
        assert [btns.nth(i).inner_text() for i in range(3)] == ["Desktop", "Tablet", "Mobile"]
        assert [btns.nth(i).get_attribute("data-vp") for i in range(3)] == ["desktop", "tablet", "mobile"]
        assert page.locator('[data-vp="desktop"]').get_attribute("aria-pressed") == "true"
        full = frame_rect(page)
        assert full["w"] == 1440 and page.evaluate("() => window.cmt.viewport()") == "desktop"
        page.click('[data-vp="mobile"]')
        r = frame_rect(page)
        assert (r["w"], r["h"]) == (390, 844), r
        assert r["x"] == (1440 - 390) // 2, r
        assert page.evaluate("() => document.documentElement.classList.contains('cmt-vp-mobile')")
        assert page.evaluate("() => getComputedStyle(document.body).backgroundColor") != "rgb(255, 255, 255)", "grey backdrop"
        assert page.locator('[data-vp="mobile"]').get_attribute("aria-pressed") == "true"
        assert page.evaluate("() => window.cmt.viewport()") == "mobile" and pref(page, "viewport") == "mobile"
        page.click('[data-vp="tablet"]')
        r = frame_rect(page)
        assert (r["w"], r["h"]) == (834, 1112), r   # a 1100 px window: the preset height holds and the page scrolls
        page.set_viewport_size({"width": 1440, "height": 1400})
        page.wait_for_timeout(200)
        r = frame_rect(page)
        assert (r["w"], r["h"]) == (834, 1112), r
        page.set_viewport_size({"width": 600, "height": 1100})
        page.wait_for_timeout(200)
        assert frame_rect(page)["w"] == 600, "max-width:100% keeps the frame in a narrow window"
        page.set_viewport_size({"width": 1440, "height": 1100})
        page.click('[data-vp="desktop"]')
        r = frame_rect(page)
        assert r["w"] == 1440 and r["x"] == 0, r
        assert not page.evaluate("() => document.getElementById('cmt-frame').getAttribute('style')"), "desktop removes inline sizing"
        assert not page.evaluate("() => /cmt-vp-(tablet|mobile)/.test(document.documentElement.className)")
        page.click('[data-vp="tablet"]')
        page.reload()
        page.wait_for_selector("#cmt-root[data-mode]", state="attached")
        assert frame_rect(page)["w"] == 834, "the choice persists"
        ctx.close()

    @check("L13: pins move when the viewport changes")
    def _():
        s2 = Stub()
        s2.comments = [seed("pin1aaaa", path="#home-box")]
        ctx = new_ctx()
        page = open_review(ctx, s2)
        pin = page.locator(".cmt-pin")
        expect(pin).to_have_count(1, timeout=EXPECT_TIMEOUT)
        x0 = pin.bounding_box()["x"]
        page.click('[data-vp="mobile"]')
        page.wait_for_timeout(500)
        expect(pin).to_have_count(1, timeout=EXPECT_TIMEOUT)
        x1 = pin.bounding_box()["x"]
        fr = frame_rect(page)
        assert abs(x1 - x0) > 50, (x0, x1)
        assert fr["x"] <= x1 <= fr["x"] + fr["w"], (x1, fr)
        ctx.close()
        s2.close()

    # ---- L11: meta, app version, stale comments ----
    @check("L11: window.cmt.meta() returns the answer, and null when meta fails; the layer keeps working")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        assert page.evaluate("() => window.cmt.meta()") == stub.meta
        ctx.close()
        s2 = Stub()
        s2.meta_status = 500
        s2.comments = [seed("pin2aaaa", appVersion="old1111")]
        ctx = new_ctx()
        page = open_review(ctx, s2)
        assert page.evaluate("() => window.cmt.meta()") is None
        expect(page.locator(".cmt-pin")).to_have_count(1, timeout=EXPECT_TIMEOUT)
        assert page.locator(".cmt-pin.cmt-stale").count() == 0, "no version, no stale"
        assert page.locator("#cmt-reset").get_attribute("hidden") is not None
        assert page.errors == []
        ctx.close()
        s2.close()

    @check("L11: a new comment carries appVersion from meta, and no appVersion key when meta has no version")
    def _():
        for version, expect_key in (("new2222", True), (None, False)):
            s2 = Stub()
            s2.meta["version"] = version
            ctx = new_ctx()
            page = open_review(ctx, s2)
            frame_of(page).locator("#home-title").click()
            pop = page.locator(".cmt-pop")
            expect(pop).to_be_visible(timeout=EXPECT_TIMEOUT)
            pop.get_by_placeholder("Your name").fill("Ana")
            pop.get_by_label("Comment").fill("New problem")
            pop.get_by_role("button", name="Save").click()
            for _ in range(40):
                if s2.posts:
                    break
                page.wait_for_timeout(100)
            assert s2.posts, "the comment reached the API"
            method, body = s2.posts[0]
            assert method == "POST" and body["type"] == "comment"
            assert ("appVersion" in body) == expect_key, body
            if expect_key:
                assert body["appVersion"] == "new2222"
            ctx.close()
            s2.close()

    @check("L11: a comment saved right after a deploy carries the new version, not the one from the last refresh")
    def _():
        s2 = Stub()
        s2.meta["version"] = "old1111"
        ctx = new_ctx()
        page = open_review(ctx, s2)
        assert page.evaluate("() => window.cmt.meta().version") == "old1111"
        frame_of(page).locator("#home-title").click()
        pop = page.locator(".cmt-pop")
        expect(pop).to_be_visible(timeout=EXPECT_TIMEOUT)
        s2.meta["version"] = "new3333"   # a deploy between the last refresh and the click on Save
        pop.get_by_placeholder("Your name").fill("Ana")
        pop.get_by_label("Comment").fill("Fresh problem")
        pop.get_by_role("button", name="Save").click()
        for _ in range(40):
            if s2.posts:
                break
            page.wait_for_timeout(100)
        assert s2.posts and s2.posts[0][1]["appVersion"] == "new3333", s2.posts
        assert len(s2.posts) == 1
        ctx.close()
        s2.close()

    @check("L11: a stale comment shows the dashed pin, the from tag, and both actions; Still an issue asks for a name first")
    def _():
        s2 = Stub()
        s2.comments = [seed("stale001", appVersion="old1111"), seed("same0001", n=2, path="#home-text", appVersion="new2222", text="Same version"),
                       seed("plain001", n=3, path="#me", text="No version")]
        ctx = new_ctx()
        page = open_review(ctx, s2)
        expect(page.locator(".cmt-pin")).to_have_count(3, timeout=EXPECT_TIMEOUT)
        assert page.locator(".cmt-pin.cmt-stale").count() == 1, "only the comment with another version is stale"
        page.locator(".cmt-pin.cmt-stale").click()
        pop = page.locator(".cmt-pop")
        expect(pop.locator("em.cmt-tag.cmt-from")).to_have_text("from old1111", timeout=EXPECT_TIMEOUT)
        assert pop.locator("button.cmt-still").inner_text() == "Still an issue"
        assert pop.locator("button.cmt-fixed").inner_text() == "Resolved in new2222"
        page.get_by_role("button", name=re.compile(r"^Comments \(")).click()
        assert page.locator(".cmt-item em.cmt-from").count() == 1
        assert page.locator(".cmt-item em.cmt-from").first.inner_text() == "from old1111"
        page.locator(".cmt-panel").get_by_role("button", name="Close").click()
        # no saved name: the action focuses the name field and sends nothing
        pop.locator("button.cmt-still").click()
        assert page.evaluate("() => document.activeElement && document.activeElement.getAttribute('aria-label')") == "Your name"
        page.wait_for_timeout(200)
        assert s2.posts == []
        pop.get_by_placeholder("Your name").fill("Ben")
        pop.locator("button.cmt-still").click()
        for _ in range(40):
            if s2.posts:
                break
            page.wait_for_timeout(100)
        method, body = s2.posts[0]
        assert method == "POST" and body["type"] == "reply" and body["commentId"] == "stale001"
        assert body["text"] == "Still an issue in new2222" and body["author"] == "Ben" and "appVersion" not in body, body
        expect(page.locator(".cmt-pop button.cmt-still")).to_have_count(0, timeout=EXPECT_TIMEOUT)
        assert page.locator(".cmt-pop button.cmt-fixed").count() == 0, "a confirmed comment shows no buttons"
        assert page.locator(".cmt-pop em.cmt-from").count() == 1, "but it keeps the from tag"
        ctx.close()
        s2.close()

    @check("L11: Resolved in <version> adds a reply, then sends PATCH resolved:true, and the pin stops being stale")
    def _():
        s2 = Stub()
        s2.comments = [seed("stale002", appVersion="old1111")]
        ctx = new_ctx()
        page = open_review(ctx, s2)
        set_name(page, "Ana")
        page.reload()
        page.wait_for_selector("#cmt-root[data-mode]", state="attached")
        wait_frame(page)
        page.locator(".cmt-pin.cmt-stale").click()
        page.locator(".cmt-pop button.cmt-fixed").click()
        for _ in range(40):
            if len(s2.posts) >= 2:
                break
            page.wait_for_timeout(100)
        assert [m for m, _b in s2.posts] == ["POST", "PATCH"], s2.posts
        assert s2.posts[0][1]["text"] == "Resolved in new2222" and s2.posts[0][1]["type"] == "reply"
        patch = s2.posts[1][1]
        assert patch["id"] == "stale002" and patch["resolved"] is True and "appVersion" not in patch, patch
        assert page.locator(".cmt-pin.cmt-stale").count() == 0
        ctx.close()
        s2.close()

    @check("L11: Export JSON keeps appVersion")
    def _():
        s2 = Stub()
        s2.comments = [seed("exp00001", appVersion="old1111")]
        ctx = new_ctx()
        page = open_review(ctx, s2)
        expect(page.locator(".cmt-pin")).to_have_count(1, timeout=EXPECT_TIMEOUT)
        assert page.evaluate("() => window.cmt.exportJSON().comments[0].appVersion") == "old1111"
        ctx.close()
        s2.close()

    # ---- L3: read-only toast ----
    @check("L3: a read-only 403 shows the toast once, from fetch and XMLHttpRequest, and it hides after 4 seconds")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        tab(page, "Settings")
        wait_frame(page, "/settings")
        page.get_by_role("button", name="Browse").click()
        toast = page.locator("#cmt-toast")
        assert toast.get_attribute("role") == "status" and toast.get_attribute("aria-live") == "polite"
        assert "cmt-toast" in (toast.get_attribute("class") or "") and "cmt-ui" in (toast.get_attribute("class") or "")
        page.evaluate("() => { window.__shows = 0; new MutationObserver(ms => ms.forEach(m => { if (m.target.classList.contains('cmt-show') && !(m.oldValue || '').includes('cmt-show')) window.__shows++; })).observe(document.getElementById('cmt-toast'), { attributes: true, attributeFilter: ['class'], attributeOldValue: true }); }")
        frame_of(page).locator("#save-settings").click()
        expect(toast).to_have_class(re.compile(r"cmt-show"), timeout=EXPECT_TIMEOUT)
        assert toast.inner_text() == "Read-only review: this change was not sent to the app."
        # a second block inside 2 seconds, from XHR this time, shows no new toast
        page.evaluate("() => { const x = new (document.getElementById('cmt-frame').contentWindow.XMLHttpRequest)(); x.open('POST', '/api/settings'); x.send('{}'); }")
        page.wait_for_timeout(600)
        assert page.evaluate("() => window.__shows") == 1
        expect(toast).not_to_have_class(re.compile(r"cmt-show"), timeout=6000)
        # XHR alone triggers the toast (after the 2 second limit)
        page.wait_for_timeout(1500)
        page.evaluate("() => { const x = new (document.getElementById('cmt-frame').contentWindow.XMLHttpRequest)(); x.open('POST', '/api/settings'); x.send('{}'); }")
        expect(toast).to_have_class(re.compile(r"cmt-show"), timeout=EXPECT_TIMEOUT)
        ctx.close()

    @check("L3: a 403 without the X-Review-Read-Only header shows no toast")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        res = page.evaluate("() => document.getElementById('cmt-frame').contentWindow.fetch('/api/forbidden', { method: 'POST', body: '{}' }).then(r => r.status)")
        assert res == 403
        page.wait_for_timeout(500)
        assert "cmt-show" not in (page.locator("#cmt-toast").get_attribute("class") or "")
        ctx.close()

    # ---- L12: reset ----
    @check("L12: the reset button is hidden unless meta says resetEnabled is true")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        assert page.locator("#cmt-reset").get_attribute("hidden") is not None
        ctx.close()
        s2 = Stub()
        s2.meta["resetEnabled"] = True
        ctx = new_ctx()
        page = open_review(ctx, s2)
        btn = page.locator("#cmt-reset")
        expect(btn).to_be_visible(timeout=EXPECT_TIMEOUT)
        assert btn.inner_text() == "Reset demo data"
        ctx.close()
        s2.close()

    @check("L12: reset asks first, sends the CSRF header, re-runs the login, reloads the iframe, and shows the toast")
    def _():
        s2 = Stub()
        s2.meta["resetEnabled"] = True
        ctx = new_ctx()
        page = open_review(ctx, s2)
        btn = page.locator("#cmt-reset")
        expect(btn).to_be_visible(timeout=EXPECT_TIMEOUT)
        dialogs = []
        page.once("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        btn.click()
        page.wait_for_timeout(300)
        assert dialogs == ["Reset the demo data? Everything reviewers changed in the app goes back to its start state. Comments stay."], dialogs
        assert s2.resets == [], "Cancel sends nothing"
        page.evaluate("() => { document.getElementById('cmt-frame').contentWindow.__marker = 1; }")
        sessions = s2.sessions
        page.once("dialog", lambda d: d.accept())
        btn.click()
        expect(page.locator("#cmt-toast")).to_have_text("Demo data reset.", timeout=EXPECT_TIMEOUT)
        assert len(s2.resets) == 1 and s2.resets[0].get("x-review-reset") == "1", s2.resets
        assert s2.sessions > sessions, "cmtLogin ran again"
        wait_frame(page)
        assert page.evaluate("() => document.getElementById('cmt-frame').contentWindow.__marker") is None, "the iframe reloaded"
        assert btn.is_enabled() and btn.inner_text() == "Reset demo data"
        ctx.close()
        s2.close()

    @check("L12: reset shows the 429 and error messages, and the button works again")
    def _():
        s2 = Stub()
        s2.meta["resetEnabled"] = True
        ctx = new_ctx()
        page = open_review(ctx, s2)
        btn = page.locator("#cmt-reset")
        expect(btn).to_be_visible(timeout=EXPECT_TIMEOUT)
        page.on("dialog", lambda d: d.accept())
        s2.reset_answer = (429, {"error": "rate limited", "retryAfterSeconds": 17})
        btn.click()
        expect(page.locator("#cmt-toast")).to_have_text("Reset is limited to once every 30 seconds. Try again in 17 s.", timeout=EXPECT_TIMEOUT)
        assert btn.is_enabled()
        s2.reset_answer = (500, {"ok": False, "error": "reset failed (exit 3)", "durationMs": 9})
        btn.click()
        expect(page.locator("#cmt-toast")).to_have_text("Reset failed: reset failed (exit 3)", timeout=EXPECT_TIMEOUT)
        assert btn.is_enabled() and btn.inner_text() == "Reset demo data"
        ctx.close()
        s2.close()

    # ---- Empty space: where a hover and a click can land ----
    def hl_box(page):
        return page.locator(".cmt-hl").bounding_box()

    def iframe_body(page):
        return page.evaluate("() => { const r = document.getElementById('cmt-frame').contentDocument.body.getBoundingClientRect(); return {w: r.width, h: r.height}; }")

    @check("empty space: the outline never covers body, and it follows the pointer over one container")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        top = page.evaluate("() => document.getElementById('cmt-frame').getBoundingClientRect().top")
        body, seen = iframe_body(page), set()
        for x, y in ((1300, 110), (1300, 150), (1300, 480), (4, 300)):   # between two blocks, right of a narrow box, and the page margin
            page.mouse.move(x, top + y)
            page.wait_for_timeout(120)
            box = hl_box(page)
            assert box is not None, (x, y)
            assert box["height"] < body["h"] - 100 and box["width"] < body["w"], f"outline covers body at {x},{y}: {box}"
            seen.add((round(box["y"]), round(box["height"])))
        assert len(seen) >= 2, f"the outline did not follow the pointer: {seen}"
        ctx.close()

    @check("empty space: a click anchors to the nearest element, never to body, and the pin stays on it after a scroll")
    def _():
        s2 = Stub()
        ctx = new_ctx()
        page = open_review(ctx, s2)
        top = page.evaluate("() => document.getElementById('cmt-frame').getBoundingClientRect().top")
        page.mouse.click(1300, top + 480)
        pop = page.locator(".cmt-pop")
        expect(pop).to_be_visible(timeout=EXPECT_TIMEOUT)
        pop.get_by_placeholder("Your name").fill("Ana")
        pop.get_by_label("Comment").fill("Empty area")
        pop.get_by_role("button", name="Save").click()
        for _ in range(40):
            if s2.posts:
                break
            page.wait_for_timeout(100)
        body = s2.posts[0][1]
        assert body["path"] not in ("", "body", "html"), body
        assert 0 <= body["fx"] <= 1 and 0 <= body["fy"] <= 1
        assert not body["where"].startswith("Page"), body
        el = frame_of(page).locator(body["path"]).bounding_box()
        pin = page.locator(".cmt-pin").first.bounding_box()
        cx, cy = pin["x"] + pin["width"] / 2, pin["y"] + pin["height"] / 2
        assert el["x"] - 2 <= cx <= el["x"] + el["width"] + 2 and el["y"] - 2 <= cy <= el["y"] + el["height"] + 2, (el, cx, cy)
        page.evaluate("() => document.getElementById('cmt-frame').contentWindow.scrollTo(0, 30)")
        page.wait_for_timeout(300)
        pin2 = page.locator(".cmt-pin").first.bounding_box()
        assert abs((pin["y"] - pin2["y"]) - 30) <= 2, (pin, pin2)   # the pin moved with the element
        ctx.close()
        s2.close()

    @check("empty space: the gray area around a small viewport is not the app. No outline, no composer, no comment")
    def _():
        s2 = Stub()
        ctx = new_ctx()
        page = open_review(ctx, s2)
        page.get_by_role("button", name="Mobile").click()
        page.wait_for_timeout(500)
        page.mouse.move(100, 400)
        page.wait_for_timeout(150)
        assert hl_box(page) is None, "outline on the wrapper page"
        page.mouse.click(100, 400)
        page.wait_for_timeout(300)
        assert page.locator(".cmt-pop").count() == 0 and not s2.posts
        ctx.close()
        s2.close()

    @check("empty space: the outline hides when the pointer leaves the iframe, and when the iframe scrolls")
    def _():
        ctx = new_ctx()
        page = open_review(ctx, stub)
        top = page.evaluate("() => document.getElementById('cmt-frame').getBoundingClientRect().top")
        page.mouse.move(700, top + 140)
        page.wait_for_timeout(120)
        assert hl_box(page) is not None
        page.evaluate("() => document.getElementById('cmt-frame').contentDocument.body.dispatchEvent(new MouseEvent('mouseout', {bubbles: true, relatedTarget: null}))")
        expect(page.locator(".cmt-hl")).to_be_hidden(timeout=EXPECT_TIMEOUT)
        page.mouse.move(700, top + 141)
        page.wait_for_timeout(120)
        assert hl_box(page) is not None
        page.evaluate("() => document.getElementById('cmt-frame').contentWindow.scrollTo(0, 40)")
        expect(page.locator(".cmt-hl")).to_be_hidden(timeout=EXPECT_TIMEOUT)
        ctx.close()

    # ---- Panel list at 340 px and at a 375 px viewport ----
    LONG = "When the CPM submits the rematch request the EMS does not show the new status until the page reloads and then the whole plan is shown again. " * 3
    WHERE = "Maria Fernanda de los Angeles Rodriguez Hernandez Castellanos › Request overview of the rematch"

    def panel_stub():
        s2 = Stub()
        s2.comments = [seed("aaaa1", n=1, text=LONG, where=WHERE, replies=[{"id": "r1r1", "author": "Ben", "text": "Seen", "createdAt": "2026-10-02T10:00:00.000Z"}] * 2),
                       seed("bbbb2", n=2, text="Short one", where="Fixture shop", resolved=True),
                       seed("cccc3", n=1, screen="path:/orders", path="#orders-title", text=LONG, where="Orders"),
                       seed("dddd4", n=2, screen="path:/orders", path="#orders-text", text="Second on orders", where="Orders")]
        return s2

    for vw in (1440, 375):
        @check(f"panel at {vw} px: items grow with their text, never overlap, and a long where label stays on one line")
        def _(vw=vw):
            s2 = panel_stub()
            ctx = browser.new_context(viewport={"width": vw, "height": 900})
            page = open_review(ctx, s2)
            page.get_by_role("button", name=re.compile(r"^Comments \(\d+\)$")).click()
            page.get_by_role("button", name=re.compile(r"^All \(")).click()
            expect(page.locator(".cmt-item")).to_have_count(4, timeout=EXPECT_TIMEOUT)
            assert page.locator(".cmt-panel").bounding_box()["width"] == (340 if vw > 600 else vw)
            rows = page.evaluate("""() => [...document.querySelectorAll('.cmt-item')].map(e => {
              const j = e.querySelector('.cmt-ijump'), t = e.querySelector('.cmt-itext'), w = e.querySelector('.cmt-where'), r = e.getBoundingClientRect();
              return {top: r.top, bottom: r.bottom, cut: j.scrollHeight > j.clientHeight + 1, lines: Math.round(t.clientHeight / parseFloat(getComputedStyle(t).lineHeight)),
                      whereH: w.getBoundingClientRect().height, whereTitle: w.title, ellipsis: getComputedStyle(w).textOverflow, meta: e.querySelector('.cmt-imeta').innerText}; })""")
            assert not any(r["cut"] for r in rows), rows
            assert all(a["bottom"] <= b["top"] for a, b in zip(rows, rows[1:])), "items overlap"
            assert max(r["lines"] for r in rows) <= 3
            assert all(r["whereH"] < 22 and r["ellipsis"] == "ellipsis" for r in rows), rows
            assert rows[0]["whereTitle"] == WHERE
            assert "Ana" in rows[0]["meta"] and "2 replies" in rows[0]["meta"], rows[0]["meta"]
            assert "Resolved" in rows[1]["meta"]
            ctx.close()
            s2.close()

    @check("panel: long text is clamped with Show more. The toggle shows the whole text. Short text has no toggle")
    def _():
        s2 = panel_stub()
        ctx = new_ctx()
        page = open_review(ctx, s2)
        page.get_by_role("button", name=re.compile(r"^Comments \(\d+\)$")).click()
        page.get_by_role("button", name=re.compile(r"^All \(")).click()
        items = page.locator(".cmt-item")
        expect(items).to_have_count(4, timeout=EXPECT_TIMEOUT)
        expect(items.nth(0).get_by_role("button", name="Show more")).to_be_visible()
        expect(items.nth(1).get_by_role("button", name="Show more")).to_be_hidden()
        assert items.nth(0).locator(".cmt-itext").evaluate("e => e.scrollHeight > e.clientHeight + 1")
        items.nth(0).get_by_role("button", name="Show more").click()
        assert items.nth(0).locator(".cmt-itext").evaluate("e => e.scrollHeight <= e.clientHeight + 1")
        expect(items.nth(0).get_by_role("button", name="Show less")).to_be_visible()
        items.nth(0).locator(".cmt-ijump").click()   # the thread view shows all of it
        expect(page.locator(".cmt-pop .cmt-text").first).to_have_text(LONG, timeout=EXPECT_TIMEOUT)
        ctx.close()
        s2.close()

    @check("panel: items sit under one sticky header per screen, and numbers count inside the group")
    def _():
        s2 = panel_stub()
        ctx = new_ctx()
        page = open_review(ctx, s2)
        page.get_by_role("button", name=re.compile(r"^Comments \(\d+\)$")).click()
        page.get_by_role("button", name=re.compile(r"^All \(")).click()
        expect(page.locator(".cmt-gh")).to_have_text(["Home", "Orders"], timeout=EXPECT_TIMEOUT)
        assert page.locator(".cmt-gh").first.evaluate("e => getComputedStyle(e).position") == "sticky"
        groups = page.evaluate("() => [...document.querySelectorAll('.cmt-grp')].map(g => [...g.querySelectorAll('.cmt-item b')].map(b => b.textContent))")
        assert groups == [["#1", "#2"], ["#1", "#2"]], groups
        ctx.close()
        s2.close()

    # ---- Static mockup mode ----
    @check("static mockup: the new frame-mode UI does not exist and window.cmt stays the same")
    def _():
        ctx = new_ctx()
        page = ctx.new_page()
        built = Path(tempfile.mkdtemp(prefix="lar-static-")) / "index.html"
        subprocess.run([sys.executable, str(MOCKUP / "scripts" / "inject.py"), str(STATIC_TEMPLATE), str(built)], check=True, capture_output=True)
        page.goto(built.as_uri())
        page.wait_for_selector("#cmt-root[data-mode]", state="attached")
        for sel in ("#cmt-reset", "#cmt-hl-toggle", "#cmt-viewport", "#cmt-toast", "#cmt-screen-note"):
            assert page.locator(sel).count() == 0, sel
        assert page.evaluate("() => [window.cmt.meta(), window.cmt.viewport()]") == [None, "desktop"]
        ctx.close()

    stub.close()


def main():
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception:  # noqa: BLE001 - bundled browser missing
            browser = p.chromium.launch(headless=True, executable_path="/usr/bin/chromium")
        try:
            run_all(browser)
        finally:
            browser.close()
    failed = [n for n, e in results if e]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
