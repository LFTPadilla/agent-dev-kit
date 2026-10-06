#!/usr/bin/env python3
"""Headless test of the review layer: local mode, review-proxy.py with frame mode, the deploy.sh guard, then shared mode on a local `wrangler dev`.

Run: uv run --with playwright python scripts/test_layer.py
Needs: node (npm exec wrangler), curl, and Chromium (bundled, else /usr/bin/chromium).
Everything runs in a temp dir. It never logs in to Cloudflare and never deploys.
"""
import base64
import functools
import hashlib
import http.client
import http.server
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
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

SKILL = Path(__file__).resolve().parent.parent
TEMPLATE = (SKILL / "assets" / "template" / "index.html").read_text(encoding="utf-8")
EXPECT_TIMEOUT = 8000
results = []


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


# ---- Fixture: the real layer from the template, two small screens ----
def fixture(version="v1", renamed=False):
    title_id = "a-title2" if renamed else "a-title"
    screens = f"""<main>
<section data-screen="a" data-title="Alpha"><h1 id="{title_id}">Alpha screen</h1><p id="a-text">Alpha paragraph</p>
<a id="a-link" href="#blocked">A link</a> <button id="a-btn" onclick="window.clicks=(window.clicks||0)+1">Count</button>
<div id="a-box" style="height:200px;width:50%;background:#eee">box</div></section>
<section data-screen="b" data-title="Beta"><h1 id="b-title">Beta screen</h1><p id="b-text">Beta paragraph</p></section>
</main>"""
    html = re.sub(r"<!-- proto:begin.*?<!-- proto:end -->", lambda _m: screens, TEMPLATE, flags=re.S)
    cfg = json.dumps({"project": "fix", "title": "Test prototype", "version": version, "reviewNote": "Sample data only."})
    return re.sub(r'(<script type="application/json" id="cmt-config">).*?(</script>)', lambda m: m.group(1) + cfg + m.group(2), html, flags=re.S)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---- Page helpers ----
def open_page(ctx, url):
    page = ctx.new_page()
    page.goto(url)
    page.wait_for_selector("#cmt-root[data-mode]", state="attached")
    return page


def add_comment(page, sel, text, name="Ana", **click):
    page.click(sel, **click)
    pop = page.locator(".cmt-pop")
    expect(pop).to_be_visible(timeout=EXPECT_TIMEOUT)
    nm = pop.locator('input[aria-label="Your name"]')
    if nm.count():
        nm.fill(name)
    pop.locator("textarea").fill(text)
    pop.get_by_role("button", name="Save").click()
    expect(pop.locator('textarea[aria-label="Reply"]')).to_be_visible(timeout=EXPECT_TIMEOUT)


def open_panel(page):
    if not page.locator(".cmt-panel.cmt-open").count():
        page.get_by_role("button", name=re.compile(r"^Comments \(\d+\)$")).click()


def rect(page, sel):  # document coordinates of an element
    return page.evaluate("s=>{const r=document.querySelector(s).getBoundingClientRect();return {l:r.left+scrollX,t:r.top+scrollY,w:r.width,h:r.height}}", sel)


def pin_center(page, i=0):
    return page.evaluate("i=>{const r=document.querySelectorAll('.cmt-pin')[i].getBoundingClientRect();return [r.left+r.width/2+scrollX,r.top+r.height/2+scrollY]}", i)


def md(page):
    return page.evaluate("cmt.exportMarkdown()")


# ---- Local mode ----
def run_local(browser, base, served):
    ctx = browser.new_context(viewport={"width": 1000, "height": 800})
    state = {}

    @check("local: mode is local, hint shown, Comment mode on, tabs rendered")
    def _():
        page = open_page(ctx, base + "/")
        assert page.evaluate("cmt.mode()") == "local"
        expect(page.locator(".cmt-note")).to_contain_text("Comment mode is on", timeout=EXPECT_TIMEOUT)
        assert page.evaluate("document.documentElement.classList.contains('cmt-on')")
        expect(page.locator("cmt-tabs .cmt-tab")).to_have_count(2)
        expect(page.get_by_role("tab", name="Alpha")).to_have_attribute("aria-selected", "true")
        state["page"] = page

    page = state["page"]

    @check("local: hover outlines the anchor element")
    def _():
        page.hover("#a-text")
        hl = page.locator(".cmt-hl")
        expect(hl).to_be_visible()
        box, el = hl.bounding_box(), page.locator("#a-text").bounding_box()
        assert abs(box["x"] - el["x"]) < 2 and abs(box["width"] - el["width"]) < 2

    @check("local: Comment mode blocks page links and buttons")
    def _():
        page.click("#a-link")
        page.locator(".cmt-pop").get_by_role("button", name="Cancel").click()
        page.click("#a-btn")
        page.locator(".cmt-pop").get_by_role("button", name="Cancel").click()
        assert page.evaluate("location.hash") == "#screen=a"
        assert page.evaluate("window.clicks") is None

    @check("local: create comment makes a numbered pin")
    def _():
        add_comment(page, "#a-title", "First comment")
        expect(page.locator(".cmt-pin")).to_have_count(1)
        expect(page.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, open")

    @check("local: reply, edit and delete a reply")
    def _():
        pop = page.locator(".cmt-pop")
        pop.locator('textarea[aria-label="Reply"]').fill("Reply one")
        pop.get_by_role("button", name="Reply", exact=True).click()
        expect(pop).to_contain_text("Reply one")
        pop.get_by_role("button", name="Edit").nth(1).click()  # first Edit belongs to the comment, second to the reply
        pop.locator('textarea[aria-label="Edit text"]').fill("Reply edited")
        pop.get_by_role("button", name="Save").click()
        expect(pop).to_contain_text("Reply edited")
        pop.get_by_role("button", name="Delete").nth(1).click()
        expect(pop).not_to_contain_text("Reply edited")
        pop.locator('textarea[aria-label="Reply"]').fill("Reply final")
        pop.get_by_role("button", name="Reply", exact=True).click()
        expect(pop).to_contain_text("Reply final")

    @check("local: resolve, counts and filter")
    def _():
        page.locator(".cmt-pop").get_by_role("button", name="Resolve").click()
        expect(page.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, resolved")
        open_panel(page)
        f = page.locator('[aria-label="Filter"] button')
        expect(f.nth(0)).to_have_text("Open (0)")
        expect(f.nth(1)).to_have_text("Resolved (1)")
        expect(f.nth(2)).to_have_text("All (1)")
        expect(page.locator(".cmt-item")).to_have_count(0)
        f.nth(1).click()
        expect(page.locator(".cmt-item")).to_have_count(1)
        f.nth(2).click()
        expect(page.locator(".cmt-item")).to_contain_text("1 reply")
        page.get_by_role("button", name="Close", exact=True).first.click()

    @check("local: screen switch shows the right pins and keeps per-screen numbers")
    def _():
        page.get_by_role("tab", name="Beta").click()
        expect(page.locator(".cmt-pin")).to_have_count(0)
        assert page.evaluate("location.hash") == "#screen=b"
        add_comment(page, "#b-title", "Beta comment")
        expect(page.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, open")
        page.get_by_role("tab", name="Alpha").click()
        expect(page.locator(".cmt-pin")).to_have_count(1)
        expect(page.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, resolved")

    @check("local: panel item switches screen and opens the thread")
    def _():
        page.get_by_role("tab", name="Beta").click()
        open_panel(page)
        page.locator('[aria-label="Filter"] button').nth(2).click()
        page.locator(".cmt-item", has_text="First comment").click()
        expect(page.get_by_role("tab", name="Alpha")).to_have_attribute("aria-selected", "true")
        expect(page.locator(".cmt-pop")).to_contain_text("First comment")

    @check("local: reload keeps comments, and #screen=b opens Beta")
    def _():
        page.reload()
        page.wait_for_selector("#cmt-root[data-mode]", state="attached")
        assert len(page.evaluate("cmt.exportJSON().comments")) == 2
        p2 = open_page(ctx, base + "/#screen=b")
        expect(p2.get_by_role("tab", name="Beta")).to_have_attribute("aria-selected", "true")
        expect(p2.locator("#b-title")).to_be_visible()
        expect(p2.locator("#a-title")).to_be_hidden()
        expect(p2.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, open")
        p2.close()

    @check("local: resize keeps pins inside their anchor box")
    def _():
        page.get_by_role("tab", name="Alpha").click()
        page.keyboard.press("Escape")
        wide = page.locator("#a-box").bounding_box()
        add_comment(page, "#a-box", "Offset comment", position={"x": wide["width"] * 0.75, "y": 50})
        page.keyboard.press("Escape")
        ratios = []
        for width in (1000, 375, 700):
            page.set_viewport_size({"width": width, "height": 800})
            page.wait_for_timeout(150)
            box = rect(page, "#a-box")
            idx = page.evaluate("[...document.querySelectorAll('.cmt-pin')].findIndex(p=>p.getAttribute('aria-label').startsWith('Comment 2'))")
            x, y = pin_center(page, idx)
            assert box["l"] <= x <= box["l"] + box["w"] and box["t"] <= y <= box["t"] + box["h"], (width, box, x, y)
            ratios.append(round((x - box["l"]) / box["w"], 2))
        assert max(ratios) - min(ratios) < 0.03, ratios  # same fractional offset at every width
        page.set_viewport_size({"width": 1000, "height": 800})

    @check("local: keyboard C toggles mode, Esc closes, [ and ] step through comments")
    def _():
        page.locator("body").press("c")
        expect(page.get_by_role("button", name="Browse")).to_have_attribute("aria-pressed", "true")
        page.click("#a-text")
        expect(page.locator(".cmt-pop")).to_have_count(0)
        page.locator("body").press("c")
        expect(page.get_by_role("button", name="Comment", exact=True)).to_have_attribute("aria-pressed", "true")
        open_panel(page)
        page.locator('[aria-label="Filter"] button').nth(2).click()
        page.get_by_role("button", name="Close", exact=True).first.click()
        page.locator("body").press("]")
        expect(page.locator(".cmt-pop")).to_be_visible()
        first = page.locator(".cmt-pop").get_attribute("aria-label")
        page.locator("body").press("]")
        expect(page.locator(".cmt-pop")).not_to_have_attribute("aria-label", first)
        page.locator("body").press("Escape")
        expect(page.locator(".cmt-pop")).to_have_count(0)

    @check("local: export Markdown content")
    def _():
        text = md(page)
        for want in ("# Test prototype: review comments", "## Alpha", "- [x] **#1** [Alpha screen] Ana: First comment",
                     "  - Ana: Reply final", "- [ ] **#2**", "## Beta", "- [ ] **#1** [Beta screen] Ana: Beta comment"):
            assert want in text, f"missing {want!r} in:\n{text}"
        state["json"] = page.evaluate("cmt.exportJSON()")
        state["md"] = text

    @check("local: import JSON merges by id")
    def _():
        fresh = browser.new_context()
        p = open_page(fresh, base + "/")
        data = state["json"]
        assert p.evaluate("o=>cmt.importJSON(o)", data) == 3
        assert p.evaluate("o=>cmt.importJSON(o)", data) == 0  # same ids: nothing new
        data2 = json.loads(json.dumps(data))
        data2["comments"][0]["replies"].append({"id": "extra001", "author": "Bo", "text": "Extra reply", "createdAt": "2030-01-01T00:00:00Z"})
        assert p.evaluate("o=>cmt.importJSON(o)", data2) == 1
        assert "  - Bo: Extra reply" in md(p)
        p.reload()
        p.wait_for_selector("#cmt-root[data-mode]", state="attached")
        assert len(p.evaluate("cmt.exportJSON().comments")) == 3  # persisted
        open_panel(p)
        p.set_input_files('input[type=file]', files=[{"name": "c.json", "mimeType": "application/json", "buffer": json.dumps(data).encode()}])
        expect(p.locator(".cmt-note")).to_contain_text("Imported 0 new items", timeout=EXPECT_TIMEOUT)
        fresh.close()

    def version_checks(p):
        expect(p.locator(".cmt-pin")).to_have_count(0)
        expect(p.get_by_role("button", name="Comments (0)")).to_be_visible()
        open_panel(p)
        sel = p.locator('select[aria-label="Version"]')
        assert set(sel.locator("option").all_inner_texts()) == {"v1", "v2 (current)", "All versions"}
        p.locator('[aria-label="Filter"] button').nth(2).click()
        sel.select_option("all")
        expect(p.locator(".cmt-item", has_text="First comment")).to_contain_text("from v1")
        sel.select_option("v1")
        # "First comment" anchor (#a-title) is gone, so it has no pin. "Offset comment" anchor (#a-box) still exists.
        labels = p.locator(".cmt-pin").evaluate_all("els=>els.map(e=>e.getAttribute('aria-label'))")
        assert labels == ["Comment 2, open"], labels
        p.locator(".cmt-item", has_text="First comment").click()  # anchor gone: thread still opens, read-only
        pop = p.locator(".cmt-pop")
        expect(pop).to_contain_text("First comment")
        assert pop.get_by_role("button", name="Resolve").count() + pop.get_by_role("button", name="Reopen").count() == 0
        assert pop.locator('textarea[aria-label="Reply"]').count() == 0
        assert "(from v1)" in md(p)
        p.close()

    @check("local: version change hides old pins and lists them as from v1")
    def _():
        (served / "index.html").write_text(fixture("v2", renamed=True), encoding="utf-8")
        try:
            version_checks(open_page(ctx, base + "/"))
        finally:
            (served / "index.html").write_text(fixture("v1"), encoding="utf-8")

    @check("local: 375 px layout, no horizontal overflow, targets 36 px or larger")
    def _():
        p = open_page(ctx, base + "/")
        p.set_viewport_size({"width": 375, "height": 700})
        open_panel(p)
        assert abs(p.locator(".cmt-panel").bounding_box()["width"] - 375) < 1
        assert p.evaluate("document.documentElement.scrollWidth") <= 375
        bar = p.locator(".cmt-bar").bounding_box()
        assert bar["x"] >= 0 and bar["x"] + bar["width"] <= 375, bar
        small = p.evaluate("[...document.querySelectorAll('.cmt-ui button, .cmt-ui select')].filter(e=>e.offsetParent&&e.getBoundingClientRect().height<36).length")
        assert small == 0, small
        p.close()

    @check("local: a static host shows no key notice")
    def _():
        expect(page.locator(".cmt-banner")).to_be_hidden()

    @check("local: pin numbers stay stable after a delete, and a new comment takes the next number")
    def _():
        c2 = browser.new_context(viewport={"width": 1000, "height": 800})
        p = open_page(c2, base + "/")
        for sel, text in (("#a-title", "One"), ("#a-text", "Two"), ("#a-box", "Three")):
            add_comment(p, sel, text)
            p.keyboard.press("Escape")
        labels = lambda: sorted(p.locator(".cmt-pin").evaluate_all("els=>els.map(e=>e.getAttribute('aria-label').split(',')[0])"))
        assert labels() == ["Comment 1", "Comment 2", "Comment 3"]
        p.locator('.cmt-pin[aria-label^="Comment 2,"]').click()
        p.locator(".cmt-pop").get_by_role("button", name="Delete").first.click()
        expect(p.locator(".cmt-pin")).to_have_count(2)
        assert labels() == ["Comment 1", "Comment 3"], labels()  # no renumbering
        add_comment(p, "#a-link", "Four")
        p.keyboard.press("Escape")
        assert labels() == ["Comment 1", "Comment 3", "Comment 4"], labels()
        p.locator('.cmt-pin[aria-label^="Comment 4,"]').click()  # delete the newest: its number must not come back
        p.locator(".cmt-pop").get_by_role("button", name="Delete").first.click()
        expect(p.locator(".cmt-pin")).to_have_count(2)
        add_comment(p, "#a-btn", "Five")
        p.keyboard.press("Escape")
        assert labels() == ["Comment 1", "Comment 3", "Comment 5"], labels()
        p.locator('.cmt-pin[aria-label^="Comment 5,"]').click()
        p.locator(".cmt-pop").get_by_role("button", name="Delete").first.click()
        add_comment(p, "#a-link", "Four again")
        p.keyboard.press("Escape")
        assert labels() == ["Comment 1", "Comment 3", "Comment 6"], labels()
        assert "**#3**" in md(p) and "**#6**" in md(p) and "**#2**" not in md(p)
        p.reload()
        p.wait_for_selector("#cmt-root[data-mode]", state="attached")
        assert labels() == ["Comment 1", "Comment 3", "Comment 6"], labels()
        c2.close()

    @check("local: old stored comments without n are numbered once, in creation order")
    def _():
        mk = lambda i, at: {"id": f"old0000{i}", "screen": "a", "version": "v1", "path": "#a-title", "fx": 0.5, "fy": 0.5, "pageX": 5, "pageY": 5,
                            "where": "Alpha screen", "text": f"old {i}", "author": "Ana", "createdAt": at, "resolved": False, "replies": []}
        legacy = [mk(1, "2030-01-03T00:00:00Z"), mk(2, "2030-01-01T00:00:00Z"), mk(3, "2030-01-02T00:00:00Z")]
        c3 = browser.new_context()
        c3.add_init_script("if (!localStorage.getItem('cmt:fix:v2')) localStorage.setItem('cmt:fix:v2', %s)" % json.dumps(json.dumps(legacy)))
        p = open_page(c3, base + "/")
        got = {c["id"]: c["n"] for c in p.evaluate("cmt.exportJSON().comments")}
        assert got == {"old00002": 1, "old00003": 2, "old00001": 3}, got
        stored = json.loads(p.evaluate("localStorage.getItem('cmt:fix:v2')"))
        assert {c["id"]: c["n"] for c in stored} == got  # saved, so it happens once
        c3.close()
    ctx.close()


def run_blocked(browser, base):
    ctx = browser.new_context()
    ctx.add_init_script("Object.defineProperty(window,'localStorage',{get(){throw new DOMException('blocked','SecurityError')}})")

    @check("local: storage blocked keeps working in memory and says Not saved")
    def _():
        p = open_page(ctx, base + "/")
        add_comment(p, "#a-title", "Memory only")
        expect(p.locator(".cmt-status")).to_have_text("Not saved")
        expect(p.locator(".cmt-note")).to_contain_text("Not saved")
        assert "Memory only" in md(p)
    ctx.close()


# ---- inject.py ----
@check("inject.py upgrades an old layer and is idempotent")
def inject_test():
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "index.html"
        old = fixture().replace("review layer v2", "review layer v1")
        old = re.sub(r"(<!-- cmt:begin[^>]*-->).*?(<!-- cmt:end -->)", r"\1<script>/*old*/</script>\2", old, flags=re.S)
        f.write_text(old, encoding="utf-8")
        run = lambda: subprocess.run([sys.executable, str(SKILL / "scripts" / "inject.py"), str(f)], capture_output=True, text=True)
        assert run().returncode == 0
        new = f.read_text(encoding="utf-8")
        assert "/*old*/" not in new and "window.cmt" in new
        assert new.split("<!-- cmt:begin")[0] == old.split("<!-- cmt:begin")[0]  # the rest is untouched
        assert "already current" in run().stdout
        f.write_text("<html></html>", encoding="utf-8")
        assert run().returncode != 0


# ---- Shared mode ----
def api(base, path="", method="GET", body=None, key=None):
    req = urllib.request.Request(f"{base}/api/comments{path}", method=method, data=json.dumps(body).encode() if body is not None else None)
    if body is not None:
        req.add_header("content-type", "application/json")
    if key:
        req.add_header("x-review-key", key)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def start_wrangler(tmp):
    build = tmp / "worker-build"
    (build / "public").mkdir(parents=True)
    shutil.copy(SKILL / "assets" / "worker" / "worker.js", build / "worker.js")
    cfg = (SKILL / "assets" / "worker" / "wrangler.jsonc.template").read_text(encoding="utf-8")
    cfg = cfg.replace("__NAME__", "layer-test").replace("__KV_ID__", "0" * 32).replace("__DATE__", time.strftime("%Y-%m-%d", time.gmtime()))
    (build / "wrangler.jsonc").write_text(cfg, encoding="utf-8")
    (build / "public" / "index.html").write_text(fixture(), encoding="utf-8")
    (build / ".dev.vars").write_text("REVIEW_KEY=test\n", encoding="utf-8")  # temp dir only, never the repo
    port = free_port()
    log = open(tmp / "wrangler.log", "w")
    proc = subprocess.Popen(
        ["npm", "exec", "--yes", "wrangler@latest", "--", "dev", "--port", str(port), "--ip", "127.0.0.1",
         "--inspector-port", str(free_port()), "--persist-to", str(tmp / "state")],
        cwd=build, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        env={**os.environ, "CI": "1", "WRANGLER_SEND_METRICS": "false", "NO_COLOR": "1"})
    base = f"http://127.0.0.1:{port}"
    for _ in range(180):
        if proc.poll() is not None:
            raise RuntimeError("wrangler dev exited:\n" + (tmp / "wrangler.log").read_text()[-1500:])
        try:
            if api(base, "?project=fix")[0] == 401:
                return proc, base
        except Exception:  # noqa: BLE001 - server not up yet
            pass
        time.sleep(0.5)
    raise RuntimeError("wrangler dev did not start:\n" + (tmp / "wrangler.log").read_text()[-1500:])


def stop(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=8)
            return
        except subprocess.TimeoutExpired:
            continue


def run_shared(browser, base):
    K = "test"

    @check("shared: API returns 401 without the key (GET and POST) and with a wrong key")
    def _():
        assert api(base, "?project=fix")[0] == 401
        assert api(base, "?project=fix", key="nope")[0] == 401
        assert api(base, "", "POST", {"project": "fix", "type": "comment"})[0] == 401
        assert api(base, "?project=fix&id=abcd1234", "DELETE")[0] == 401
        assert api(base, "?project=fix", key=K) == (200, {"comments": []})

    @check("shared: API validates input and answers JSON errors")
    def _():
        ok = {"project": "val", "type": "comment", "id": "val00001", "text": "hi", "author": "Ana", "screen": "a", "version": "v1"}
        assert api(base, "", "POST", {**ok, "text": "x" * 4001}, K)[0] == 400
        assert api(base, "", "POST", {**ok, "author": "x" * 81}, K)[0] == 400
        s, b = api(base, "", "POST", {**ok, "surprise": 1}, K)
        assert s == 400 and "unknown field" in b["error"]
        assert api(base, "", "POST", {**ok, "project": "Bad Name"}, K)[0] == 400
        assert api(base, "", "POST", ok, K)[0] == 201
        assert api(base, "", "POST", ok, K)[0] == 409
        assert api(base, "", "PATCH", {"project": "val", "id": "val00001", "text": "changed", "author": "Bo"}, K)[0] == 403
        assert api(base, "", "PATCH", {"project": "val", "id": "val00001", "text": "changed", "author": "Ana"}, K)[0] == 200
        assert api(base, "?project=val&id=val00001&author=Bo", "DELETE", key=K)[0] == 403
        assert api(base, "?project=val&id=val00001&author=Ana", "DELETE", key=K)[0] == 200
        assert api(base, "?project=val&bogus=1", key=K)[0] == 400

    @check("shared: API caps a project at 500 comments")
    def _():
        for i in range(500):
            s, _b = api(base, "", "POST", {"project": "cap", "type": "comment", "id": f"cap{i:05d}", "text": "t", "author": "Ana"}, K)
            assert s == 201, (i, s)
        s, b = api(base, "", "POST", {"project": "cap", "type": "comment", "id": "cap99999", "text": "t", "author": "Ana"}, K)
        assert s == 422 and "limit" in b["error"], (s, b)

    ctx_a, ctx_b = browser.new_context(), browser.new_context()
    url = f"{base}/?k={K}"
    state = {}

    @check("shared: comment made in context A shows in context B after reload")
    def _():
        b = open_page(ctx_b, url)
        a = open_page(ctx_a, url)
        assert a.evaluate("cmt.mode()") == "shared" and b.evaluate("cmt.mode()") == "shared", (a.evaluate("cmt.mode()"), b.evaluate("cmt.mode()"))
        expect(a.locator(".cmt-status")).to_have_text("Synced", timeout=EXPECT_TIMEOUT)
        add_comment(a, "#a-title", "Shared comment", name="Ana")
        expect(a.locator(".cmt-status")).to_have_text("Synced", timeout=EXPECT_TIMEOUT)
        stored = api(base, "?project=fix", key=K)[1]["comments"]
        assert len(stored) == 1, stored
        b.reload()
        b.wait_for_selector("#cmt-root[data-mode]", state="attached")
        expect(b.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, open", timeout=EXPECT_TIMEOUT)
        state["a"], state["b"] = a, b

    a, b = state["a"], state["b"]

    @check("shared: reply and resolve in B reach A on window focus")
    def _():
        b.locator(".cmt-pin").click()
        pop = b.locator(".cmt-pop")
        nm = pop.locator('input[aria-label="Your name"]')
        if nm.count():
            nm.fill("Bo")
        pop.locator('textarea[aria-label="Reply"]').fill("From B")
        pop.get_by_role("button", name="Reply", exact=True).click()
        pop.get_by_role("button", name="Resolve").click()
        expect(b.locator(".cmt-status")).to_have_text("Synced", timeout=EXPECT_TIMEOUT)
        a.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(a.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, resolved", timeout=EXPECT_TIMEOUT)
        assert "  - Bo: From B" in md(a)

    @check("shared: offline edits stay local, then sync when the network returns")
    def _():
        ctx_b.set_offline(True)
        b.get_by_role("tab", name="Beta").click()
        add_comment(b, "#b-text", "Written offline", name="Bo")
        expect(b.locator(".cmt-status")).to_have_text("Offline — saved locally", timeout=EXPECT_TIMEOUT)
        ctx_b.set_offline(False)
        b.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(b.locator(".cmt-status")).to_have_text("Synced", timeout=15000)
        assert any(c["text"] == "Written offline" for c in api(base, "?project=fix", key=K)[1]["comments"])

    @check("shared: pull-comments.sh prints the same Markdown as the page")
    def _():
        out = subprocess.run(["bash", str(SKILL / "scripts" / "pull-comments.sh"), url], capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        b.reload()
        b.wait_for_selector("#cmt-root[data-mode]", state="attached")
        expect(b.locator(".cmt-status")).to_have_text("Synced", timeout=EXPECT_TIMEOUT)
        assert out.stdout.strip() == md(b).strip(), f"--- script\n{out.stdout}\n--- page\n{md(b)}"

    @check("shared: a page without the key falls back to local mode")
    def _():
        ctx_c = browser.new_context()
        p = open_page(ctx_c, f"{base}/")
        assert p.evaluate("cmt.mode()") == "local"
        expect(p.locator(".cmt-pin")).to_have_count(0)
        ctx_c.close()

    @check("shared: the server numbers comments, ignores a client n, and keeps numbers after a delete")
    def _():
        mk = lambda i, **kw: api(base, "", "POST", {"project": "num", "type": "comment", "id": f"num0000{i}", "text": "t", "author": "Ana", "screen": "a", "version": "v1", **kw}, K)
        for i in (1, 2, 3):
            assert mk(i, n=99)[0] == 201
        assert [c["n"] for c in api(base, "?project=num", key=K)[1]["comments"]] == [1, 2, 3]
        assert api(base, "?project=num&id=num00002&author=Ana", "DELETE", key=K)[0] == 200
        assert mk(4)[0] == 201 and mk(5, screen="b")[0] == 201
        got = {c["id"]: c["n"] for c in api(base, "?project=num", key=K)[1]["comments"]}
        assert got == {"num00001": 1, "num00003": 3, "num00004": 4, "num00005": 1}, got
        assert api(base, "?project=num&id=num00004&author=Ana", "DELETE", key=K)[0] == 200  # delete the newest: its number is not used again
        assert mk(8)[0] == 201
        got = {c["id"]: c["n"] for c in api(base, "?project=num", key=K)[1]["comments"]}
        assert got["num00008"] == 5, got
        assert mk(6, n="x")[0] == 400

    @check("shared: a link without the key shows a visible notice, a wrong key says so, and Dismiss hides it")
    def _():
        ctx_c = browser.new_context()
        p = open_page(ctx_c, f"{base}/")
        banner = p.locator(".cmt-banner")
        expect(banner).to_be_visible(timeout=EXPECT_TIMEOUT)
        expect(banner).to_contain_text("no review key")
        expect(banner).to_contain_text("Download JSON")
        expect(p.locator(".cmt-status")).to_have_text("Saved on this device")
        p.get_by_role("button", name="Dismiss").click()
        expect(banner).to_be_hidden()
        p2 = open_page(ctx_c, f"{base}/?k=wrong")
        expect(p2.locator(".cmt-banner")).to_contain_text("key in this link is wrong", timeout=EXPECT_TIMEOUT)
        p3 = open_page(ctx_c, f"{base}/?k={K}")
        assert p3.evaluate("cmt.mode()") == "shared"
        expect(p3.locator(".cmt-banner")).to_be_hidden()
        ctx_c.close()
    ctx_a.close()
    ctx_b.close()


# ---- Review proxy and frame mode ----
PROXY = SKILL / "scripts" / "review-proxy.py"
FRAME_TEMPLATE = (SKILL / "assets" / "template" / "review-frame.html").read_text(encoding="utf-8")
LAYER = re.compile(r"<!-- cmt:begin.*?<!-- cmt:end -->", re.S)
# Fake credentials for the fixture login. They exist only in this test process and its child environment.
LOGIN_USER = "tester"
LOGIN_PASS = "pw-" + secrets.token_urlsafe(12)
APP_TOKEN = "app-" + secrets.token_hex(10)
REVIEW_TOKEN = "rv-" + secrets.token_urlsafe(24)


def frame_page(project, screens):
    cfg = {"project": project, "title": "Frame test", "version": "v1", "reviewNote": "Sample data only.",
           "apiBase": "/__review/api/comments", "frame": {"screens": screens, "sameOrigin": True}}
    return re.sub(r'(<script type="application/json" id="cmt-config">).*?(</script>)', lambda m: m.group(1) + json.dumps(cfg) + m.group(2), FRAME_TEMPLATE, flags=re.S)


APP_SHELL = """<!doctype html><html><head><meta charset="utf-8"><title>Fixture app</title></head><body>
<div id="view"></div><p>token: <span id="token"></span></p>
<script>
const views = {
 '/': '<h1 id="home-title">Home page</h1><button id="go-orders">Go to orders</button><p id="home-text">Home paragraph</p><div id="home-box" style="margin-top:300px;height:120px;width:50%;background:#dde">Home box</div><div style="height:1500px"></div>',
 '/orders': '<h1 id="orders-title">Orders page</h1><button id="go-home">Back home</button><p id="orders-text">Orders paragraph</p>'
};
views['/hashapp#/a'] = '<h1 id="ha-title">Hash view A</h1><p id="ha-text">A text</p>';
views['/hashapp#/b'] = '<h1 id="hb-title">Hash view B</h1><p id="hb-text">B text</p>';
function render() { document.getElementById('view').innerHTML = views[location.pathname === '/hashapp' ? '/hashapp' + location.hash : location.pathname] || '<h1>Not found</h1>'; }
addEventListener('hashchange', render);
function go(p) { history.pushState({}, '', p); render(); }
document.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  window.clicks = (window.clicks || 0) + 1;
  if (b.id === 'go-orders') go('/orders'); else if (b.id === 'go-home') go('/');
});
addEventListener('popstate', render);
try { document.getElementById('token').textContent = localStorage.getItem('app_token') || 'none'; } catch (e) {}
render();
</script></body></html>"""


class AppHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "fixture"

    def log_message(self, *args):
        pass

    def send(self, status, body, ctype="text/html", headers=()):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        if "chunked" in (self.headers.get("Transfer-Encoding") or ""):
            out = b""
            while True:
                size = int(self.rfile.readline().strip() or b"0", 16)
                if not size:
                    self.rfile.readline()
                    return out
                out += self.rfile.read(size)
                self.rfile.readline()
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do_GET(self):
        self.server.hits.append((self.command, self.path))
        path = self.path.split("?")[0]
        if path in ("/", "/orders", "/settings", "/hashapp"):
            self.send(200, APP_SHELL)
        elif path == "/denied":
            self.send(200, "x", headers=[("X-Frame-Options", "DENY"), ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")])
        elif path == "/ok-frame":
            self.send(200, "x", headers=[("X-Frame-Options", "SAMEORIGIN"), ("Content-Security-Policy", "frame-ancestors 'self'")])
        elif path == "/redirect":
            self.send(302, "", headers=[("Location", f"http://127.0.0.1:{self.server.server_address[1]}/orders")])
        elif path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for part in (b"one", b"two"):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                self.wfile.flush()
                time.sleep(0.7)
            self.wfile.write(b"0\r\n\r\n")
        elif path == "/ws" and (self.headers.get("Upgrade") or "").lower() == "websocket":
            accept = base64.b64encode(hashlib.sha1((self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            self.wfile.write(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode())
            self.close_connection = True
            while True:  # echo raw bytes: enough to prove the tunnel works in both directions
                data = self.connection.recv(1024)
                if not data:
                    return
                self.connection.sendall(b"echo:" + data)
        else:
            self.send(404, "not found")

    do_HEAD = do_GET

    def do_POST(self):
        self.server.hits.append((self.command, self.path))
        data = self.body()
        self.send(200, json.dumps({"method": self.command, "path": self.path, "body": data.decode(), "headers": {k.lower(): v for k, v in self.headers.items()}}), "application/json")


class ApiHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.send(200, {"service": "api", "path": self.path})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
        self.server.calls.append(form)
        if self.path == "/api/v1/auth/token" and form.get("username") == LOGIN_USER and form.get("password") == LOGIN_PASS:
            self.send(200, {"access_token": APP_TOKEN + self.server.suffix, "token_type": "bearer", "expires_in": self.server.expires})
        else:
            self.send(401, {"detail": "bad credentials"})


def serve(handler):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.hits, server.calls = [], []
    server.expires, server.suffix = 3600, ""   # the login answer: lifetime in seconds, and a suffix that makes a renewed token different
    server.daemon_threads = True
    server.handle_error = lambda *_a: None   # a test that closes a connection early must not print a traceback
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Proxy:
    """review-proxy.py as a child process. Output goes to files so the tests can search it for secrets."""

    def __init__(self, tmp, name, review_dir, routes, token=REVIEW_TOKEN, env=None, extra=()):
        self.tmp, self.name, self.token, self.proc = tmp, name, token, None
        self.args = ["--review-dir", str(review_dir)] + [a for r in routes for a in ("--route", r)] + list(extra)
        self.env = dict(env or {})
        self.runs = 0

    def start(self, expect_exit=False):
        self.runs += 1
        self.port = free_port()
        self.out, self.err = self.tmp / f"{self.name}{self.runs}.out", self.tmp / f"{self.name}{self.runs}.err"
        env = {k: v for k, v in os.environ.items() if k != "REVIEW_TOKEN"}
        if self.token:
            env["REVIEW_TOKEN"] = self.token
        env.update(self.env)
        self.proc = subprocess.Popen([sys.executable, str(PROXY), "--port", str(self.port)] + self.args, env=env, stdout=open(self.out, "w"),
                                     stderr=open(self.err, "w"), start_new_session=True)
        for _ in range(100):
            if self.proc.poll() is not None:
                if expect_exit:
                    return self
                raise RuntimeError("review-proxy exited: " + self.err.read_text())
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.5).close()
                return self
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("review-proxy did not start")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            stop(self.proc)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def link(self):
        return self.out.read_text().strip()


def hreq(port, method, path, headers=None, body=None, chunked=False):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        c.request(method, path, body=body, headers=headers or {}, encode_chunked=chunked)
        r = c.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        c.close()


def raw(port, data, timeout=6):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    buf = b""
    try:
        s.sendall(data)
        while True:
            d = s.recv(65536)
            if not d:
                break
            buf += d
    except (socket.timeout, OSError):
        pass
    finally:
        s.close()
    head, _, body = buf.partition(b"\r\n\r\n")
    return (int(head.split()[1]) if head else 0), body


def cookie_for(proxy):
    status, h, _ = hreq(proxy.port, "GET", f"/__review/?t={proxy.token}")
    assert status == 302, status
    return h["set-cookie"].split(";")[0]


def comments_api(proxy, cookie, method="GET", query="?project=api-test", body=None):
    data = json.dumps(body).encode() if body is not None else None
    if not query.startswith("?") and method in ("GET", "DELETE"):
        query = "?project=api-test" + query  # "&id=x" style: the project comes first
    hdr = {"Cookie": cookie, **({"Content-Type": "application/json"} if data else {})}
    status, _h, raw_body = hreq(proxy.port, method, "/__review/api/comments" + query, hdr, data)
    return status, json.loads(raw_body or b"null")


def run_proxy_http(tmp, app, api_srv, proxy, review_dir):
    cookie = cookie_for(proxy)

    @check("proxy: token gate answers 403 without token, with a wrong token and with a wrong cookie, and never contacts the app")
    def _():
        before = len(app.hits)
        for path in ("/__review/", "/", "/orders", "/__review/api/comments?project=x", "/__review/session", "/__review/?t=wrong", "/?t=" + REVIEW_TOKEN[:-1]):
            status, h, body = hreq(proxy.port, "GET", path)
            assert status == 403, (path, status)
            assert len(body) < 400 and b"<p>" in body
            assert h["referrer-policy"] == "no-referrer" and h["x-robots-tag"] == "noindex", h
        assert hreq(proxy.port, "GET", "/", {"Cookie": "review_session=bogus"})[0] == 403
        assert hreq(proxy.port, "GET", "/", {"Cookie": "review_session=" + REVIEW_TOKEN})[0] == 403  # the token itself is not the cookie
        assert hreq(proxy.port, "POST", "/__review/api/comments", {"Content-Type": "application/json"}, b"{}")[0] == 403
        assert len(app.hits) == before, app.hits[before:]

    @check("proxy: a valid t sets the session cookie, redirects without t, and the cookie opens the app")
    def _():
        status, h, _b = hreq(proxy.port, "GET", f"/__review/?a=1&t={REVIEW_TOKEN}&b=2")
        assert status == 302 and h["location"] == "/__review/?a=1&b=2", h
        attrs = [a.strip() for a in h["set-cookie"].split(";")]
        assert attrs[0].startswith("review_session=") and REVIEW_TOKEN not in h["set-cookie"]
        assert {"HttpOnly", "Secure", "SameSite=Lax", "Path=/", "Max-Age=604800"} <= set(attrs), attrs
        assert h["referrer-policy"] == "no-referrer" and h["x-robots-tag"] == "noindex"
        status, h, body = hreq(proxy.port, "GET", "/__review/", {"Cookie": cookie})
        assert status == 200 and b"cmt-config" in body and h["x-robots-tag"] == "noindex" and h["referrer-policy"] == "no-referrer"
        status, h, body = hreq(proxy.port, "GET", "/orders", {"Cookie": cookie})
        assert status == 200 and b"Fixture app" in body and h["x-robots-tag"] == "noindex"
        assert hreq(proxy.port, "GET", "/?t=its-an-app-param", {"Cookie": cookie})[0] == 200  # the app can own a t parameter
        assert hreq(proxy.port, "GET", f"//evil.example/x?t={REVIEW_TOKEN}")[1]["location"] == "/evil.example/x"  # no protocol-relative redirect
        _s, h, _b = hreq(proxy.port, "GET", f"/\\evil.example/x?t={REVIEW_TOKEN}")  # a browser reads "/\\host" as "//host"
        assert h["location"] == "/evil.example/x", h
        _s, h, _b = hreq(proxy.port, "GET", f"/__review/?%74={REVIEW_TOKEN}&b=1&t=nope")  # an encoded key is still the token, and must not stay in the URL
        assert _s == 302 and h["location"] == "/__review/?b=1" and REVIEW_TOKEN not in h["location"], h

    @check("proxy: forwards method, body, headers and status, drops hop-by-hop headers and the review cookie")
    def _():
        hdr = {"Cookie": cookie + "; app_session=abc", "X-Custom": "kept", "Connection": "keep-alive, X-Drop", "X-Drop": "gone", "Content-Type": "application/json", "Host": "evil.example"}
        status, _h, body = hreq(proxy.port, "POST", "/echo?x=1", hdr, b'{"k":"v"}')
        got = json.loads(body)
        assert status == 200 and got["method"] == "POST" and got["path"] == "/echo?x=1" and got["body"] == '{"k":"v"}'
        seen = got["headers"]
        assert seen["x-custom"] == "kept" and "x-drop" not in seen, seen
        assert seen["cookie"] == "app_session=abc", seen  # review_session never reaches the app
        assert seen["host"] == f"127.0.0.1:{app.server_address[1]}", seen  # the request cannot choose the upstream host
        assert seen["x-forwarded-proto"] == "http" and seen["x-forwarded-host"] == "evil.example", seen
        _s, _h, body = hreq(proxy.port, "POST", "/echo", {"Cookie": cookie}, iter([b"ab", b"cd", b"ef"]), chunked=True)
        assert json.loads(body)["body"] == "abcdef"  # chunked request body

    @check("proxy: longest route prefix wins, the default route takes the rest")
    def _():
        status, _h, body = hreq(proxy.port, "GET", "/api/ping?z=1", {"Cookie": cookie})
        assert status == 200 and json.loads(body) == {"service": "api", "path": "/api/ping?z=1"}
        before = len(app.hits)
        assert hreq(proxy.port, "GET", "/apix", {"Cookie": cookie})[0] == 404  # /apix is not under /api: the app answers
        assert len(app.hits) == before + 1

    @check("proxy: rewrites only X-Frame-Options DENY to SAMEORIGIN, keeps the app CSP as it is, rewrites upstream redirects")
    def _():
        _s, h, _b = hreq(proxy.port, "GET", "/denied", {"Cookie": cookie})
        assert h["x-frame-options"] == "SAMEORIGIN", h
        assert h["content-security-policy"] == "default-src 'self'; frame-ancestors 'none'", h  # not our business
        _s, h, _b = hreq(proxy.port, "GET", "/ok-frame", {"Cookie": cookie})
        assert h["x-frame-options"] == "SAMEORIGIN" and h["content-security-policy"] == "frame-ancestors 'self'", h
        _s, h, _b = hreq(proxy.port, "GET", "/redirect", {"Cookie": cookie})
        assert h["location"] == "/orders" and h["server"] == "review-proxy", h

    @check("proxy: a malformed Content-Length or chunk size gets 400, and the proxy keeps working")
    def _():
        head = f"POST /echo HTTP/1.1\r\nHost: x\r\nCookie: {cookie}\r\nConnection: close\r\n"
        for extra in ("Content-Length: abc\r\n\r\n", "Content-Length: -5\r\n\r\n", "Transfer-Encoding: chunked\r\n\r\nZZ\r\nab\r\n0\r\n\r\n",
                      "Transfer-Encoding: chunked\r\n\r\n-5\r\nab\r\n0\r\n\r\n"):
            assert raw(proxy.port, (head + extra).encode())[0] == 400, extra
        assert hreq(proxy.port, "GET", "/orders", {"Cookie": cookie})[0] == 200

    @check("proxy: streams a chunked response instead of buffering it")
    def _():
        c = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=15)
        t0 = time.time()
        c.request("GET", "/stream", headers={"Cookie": cookie})
        r = c.getresponse()
        first = r.read(3)
        assert first == b"one" and time.time() - t0 < 0.6, (first, time.time() - t0)
        assert r.read() == b"two"
        c.close()

    @check("proxy: WebSocket upgrade is tunneled in both directions and needs the cookie")
    def _():
        hs = lambda ck: (f"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                         f"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n{ck}\r\n").encode()
        assert raw(proxy.port, hs(""))[0] == 403
        s = socket.create_connection(("127.0.0.1", proxy.port), timeout=6)
        try:
            s.sendall(hs(f"Cookie: {cookie}\r\n"))
            buf = b""
            while b"\r\n\r\n" not in buf:
                buf += s.recv(4096)
            assert buf.startswith(b"HTTP/1.1 101") and b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in buf, buf
            s.sendall(b"hello-tunnel")
            assert s.recv(4096) == b"echo:hello-tunnel"
        finally:
            s.close()

    @check("proxy: no open proxy (absolute-URL and CONNECT request lines are refused)")
    def _():
        canary = serve(AppHandler)
        try:
            url = f"http://127.0.0.1:{canary.server_address[1]}/"
            status, _b = raw(proxy.port, f"GET {url} HTTP/1.1\r\nHost: x\r\nCookie: {cookie}\r\nConnection: close\r\n\r\n".encode())
            assert status == 400, status
            status, _b = raw(proxy.port, f"GET {url} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
            assert status in (400, 403), status
            status, _b = raw(proxy.port, f"CONNECT 127.0.0.1:{canary.server_address[1]} HTTP/1.1\r\nHost: x\r\nCookie: {cookie}\r\nConnection: close\r\n\r\n".encode())
            assert status >= 400, status
            assert hreq(proxy.port, "GET", "/x", {"Cookie": cookie, "Host": f"127.0.0.1:{canary.server_address[1]}"})[0] == 404
            assert canary.hits == [], canary.hits  # nothing reached the canary
        finally:
            canary.shutdown()

    @check("proxy: /__review/ blocks path traversal, hidden files, symlink escapes and the comments file")
    def _():
        (review_dir.parent / "secret.txt").write_text("TOP-SECRET", encoding="utf-8")
        (review_dir / ".hidden").write_text("TOP-SECRET", encoding="utf-8")
        try:
            (review_dir / "link.txt").symlink_to(review_dir.parent / "secret.txt")
        except OSError:
            pass
        for path in ("/__review/../secret.txt", "/__review/%2e%2e/secret.txt", "/__review/..%2fsecret.txt", "/__review/%2e%2e%2fsecret.txt",
                     "/__review/a/../../secret.txt", "/__review//etc/passwd", "/__review/%2fetc%2fpasswd", "/__review/.hidden",
                     "/__review/link.txt", "/__review/x%00.html", "/__review/..\\secret.txt", "/__review/../review.comments.json"):
            status, body = raw(proxy.port, f"GET {path} HTTP/1.1\r\nHost: x\r\nCookie: {cookie}\r\nConnection: close\r\n\r\n".encode())
            assert status in (400, 404) and b"TOP-SECRET" not in body and b"root:" not in body, (path, status)
        assert hreq(proxy.port, "GET", "/__review/index.html", {"Cookie": cookie})[0] == 200
        assert hreq(proxy.port, "PUT", "/__review/index.html", {"Cookie": cookie})[0] == 405


def run_proxy_comments(tmp, review_dir):
    ok = {"project": "api-test", "type": "comment", "id": "api00001", "text": "hi", "author": "Ana", "screen": "path:/", "version": "v1"}
    cf = tmp / "comments-test.json"
    q = Proxy(tmp, "comments", review_dir, ["/=http://127.0.0.1:9"], extra=["--comments-file", str(cf)]).start()
    ck = cookie_for(q)
    call = lambda *a, **k: comments_api(q, ck, *a, **k)

    @check("proxy API: create, reply, edit, resolve and delete follow the Worker contract")
    def _():
        assert call() == (200, {"comments": []})
        assert call("POST", "", ok) == (201, {"ok": True})
        assert call("POST", "", ok)[0] == 409
        r = {"project": "api-test", "type": "reply", "commentId": "api00001", "id": "rep00001", "text": "reply", "author": "Bo"}
        assert call("POST", "", r)[0] == 201 and call("POST", "", r)[0] == 409
        assert call("POST", "", {**r, "commentId": "nope0000", "id": "rep00002"})[0] == 404
        assert call("PATCH", "", {"project": "api-test", "id": "api00001", "replyId": "rep00001", "text": "x", "author": "Ana"})[0] == 403
        assert call("PATCH", "", {"project": "api-test", "id": "api00001", "replyId": "rep00001", "text": "edited", "author": "Bo"})[0] == 200
        assert call("PATCH", "", {"project": "api-test", "id": "api00001", "resolved": True, "author": "Zed"})[0] == 200
        assert call("PATCH", "", {"project": "api-test", "id": "api00001", "replyId": "rep00001", "resolved": True})[0] == 400
        assert call("PATCH", "", {"project": "api-test", "id": "api00001"})[0] == 400
        c = call()[1]["comments"][0]
        assert c["resolved"] is True and c["replies"][0]["text"] == "edited" and c["n"] == 1 and c["createdAt"].endswith("Z")
        assert call("DELETE", "&id=api00001&replyId=rep00001&author=Ana")[0] == 403
        assert call("DELETE", "&id=api00001&replyId=rep00001&author=Bo")[0] == 200
        assert call("DELETE", "&id=api00001&author=Bo")[0] == 403
        assert call("DELETE", "&id=api00001&author=Ana")[0] == 200
        assert call() == (200, {"comments": []})

    @check("proxy API: validation limits match the Worker")
    def _():
        bad = lambda **kw: call("POST", "", {**ok, "id": "val" + secrets.token_hex(3), **kw})[0]
        assert bad(text="x" * 4001) == 400 and bad(author="x" * 81) == 400 and bad(where="x" * 201) == 400
        assert bad(path="x" * 1001) == 400 and bad(screen="x" * 65) == 400 and bad(version="x" * 21) == 400
        assert bad(text="   ") == 400 and bad(fx="1") == 400 and bad(fx=float("nan")) == 400 and bad(createdAt="not a date") == 400
        assert bad(fx=10**400) == 400 and bad(n=10**400) == 400  # the Worker reads these as Infinity: 400, not a dropped connection
        assert bad(createdAt="0001-01-01T00:00:00+05:00") == 400 and bad(createdAt="9999-12-31T23:59:59-05:00") == 400
        assert bad(surprise=1) == 400 and bad(project="Bad Name") == 400 and bad(id="ab") == 400 and bad(type="other") == 400
        assert call("POST", "", {**ok, "id": "val00099", "replies": [{"id": "rr000001", "author": "Bo", "text": "t"}]})[0] == 201
        assert call("POST", "", {**ok, "id": "val00098", "replies": [{"id": "rr000001", "author": "Bo", "text": "t", "extra": 1}]})[0] == 400
        s, b = call("POST", "", {**ok, "id": "val00097", "surprise": 1})
        assert s == 400 and "unknown field" in b["error"]
        assert call(query="?project=api-test&bogus=1")[0] == 400 and call(query="?project=Bad")[0] == 400
        assert call("PUT", "")[0] == 405
        status, _h, body = hreq(q.port, "POST", "/__review/api/comments", {"Cookie": ck, "Content-Type": "application/json"}, b"[1]")
        assert status == 400 and json.loads(body)["error"] == "body must be an object"
        assert hreq(q.port, "POST", "/__review/api/comments", {"Cookie": ck}, b"{not json")[0] == 400
        assert hreq(q.port, "POST", "/__review/api/comments", {"Cookie": ck}, b"[" * 100000)[0] == 400  # nested too deep for the parser
        assert hreq(q.port, "POST", "/__review/api/comments", {"Cookie": ck}, b"x" * 200001)[0] == 413  # request size limit
        assert hreq(q.port, "POST", "/__review/api/comments", {"Cookie": ck}, iter([b"{}"]), chunked=True)[0] == 411

    @check("proxy API: numbers are assigned by the server and stay stable after a delete")
    def _():
        mk = lambda i, **kw: call("POST", "", {**ok, "project": "num-test", "id": f"num{i:05d}", **kw})
        for i in (1, 2, 3):
            assert mk(i, n=99)[0] == 201  # a client n is ignored
        assert [c["n"] for c in call(query="?project=num-test")[1]["comments"]] == [1, 2, 3]
        assert call("DELETE", "?project=num-test&id=num00002&author=Ana")[0] == 200
        mk(4)
        mk(5, screen="path:/orders")
        mk(6, version="v2")
        got = {c["id"]: c["n"] for c in call(query="?project=num-test")[1]["comments"]}
        assert got == {"num00001": 1, "num00003": 3, "num00004": 4, "num00005": 1, "num00006": 1}, got

    @check("proxy API: a number is never used twice, even when the newest comment is deleted")
    def _():
        mk = lambda i: call("POST", "", {**ok, "project": "hw-test", "id": f"hw{i:05d}"})
        nums = lambda: {c["id"]: c["n"] for c in call(query="?project=hw-test")[1]["comments"]}
        for i in (1, 2, 3):
            assert mk(i)[0] == 201
        assert call("DELETE", "?project=hw-test&id=hw00003&author=Ana")[0] == 200
        assert mk(4)[0] == 201 and nums() == {"hw00001": 1, "hw00002": 2, "hw00004": 4}, nums()
        for i in (1, 2, 4):
            assert call("DELETE", f"?project=hw-test&id=hw{i:05d}&author=Ana")[0] == 200
        assert mk(5)[0] == 201 and nums() == {"hw00005": 5}, nums()  # even an empty list keeps counting

    @check("proxy API: concurrent writes keep every comment and unique numbers")
    def _():
        errors = []

        def work(t):
            for i in range(15):
                s, _b = call("POST", "", {**ok, "project": "conc-test", "id": f"c{t}x{i:03d}", "author": f"u{t}"})
                if s != 201:
                    errors.append(s)
        threads = [threading.Thread(target=work, args=(t,)) for t in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        got = call(query="?project=conc-test")[1]["comments"]
        assert not errors and len(got) == 120 and sorted(c["n"] for c in got) == list(range(1, 121))

    @check("proxy API: store file is written atomically (no temp files left, owner-only mode, valid JSON)")
    def _():
        assert [f.name for f in tmp.glob("comments-test.json*")] == ["comments-test.json"], list(tmp.glob("comments-test.json*"))
        assert (cf.stat().st_mode & 0o777) == 0o600
        assert len(json.loads(cf.read_text())["conc-test"]) == 120

    @check("proxy API: comments survive a proxy restart")
    def _():
        before = call(query="?project=num-test")[1]
        q.stop()
        q.start()
        nonlocal_ck = cookie_for(q)
        assert comments_api(q, nonlocal_ck, query="?project=num-test")[1] == before
        assert comments_api(q, nonlocal_ck, "POST", "", {**ok, "project": "num-test", "id": "num00007"})[0] == 201
        assert [c["n"] for c in comments_api(q, nonlocal_ck, query="?project=num-test")[1]["comments"]][-1] == 5  # next after 4 in path:/
    q.stop()

    @check("proxy API: old comments without n are numbered once, in creation order, and the limit of 500 holds")
    def _():
        legacy = tmp / "legacy.json"
        mk = lambda i, at, **kw: {"id": f"leg{i:05d}", "screen": "path:/", "version": "v1", "path": "", "fx": 0, "fy": 0, "pageX": 0, "pageY": 0, "where": "",
                                  "text": "old", "author": "Ana", "createdAt": at, "resolved": False, "replies": [], **kw}
        legacy.write_text(json.dumps({
            "old-test": [mk(1, "2030-01-03T00:00:00.000Z"), mk(2, "2030-01-01T00:00:00.000Z"), mk(3, "2030-01-02T00:00:00.000Z"),
                         mk(4, "2030-01-04T00:00:00.000Z", n=7, screen="path:/orders")],
            "full-test": [mk(i, f"2030-01-01T00:00:{i % 60:02d}.000Z", n=i + 1) for i in range(500)]}), encoding="utf-8")
        p2 = Proxy(tmp, "legacy", review_dir, ["/=http://127.0.0.1:9"], extra=["--comments-file", str(legacy)]).start()
        try:
            c2 = cookie_for(p2)
            got = {c["id"]: c["n"] for c in comments_api(p2, c2, query="?project=old-test")[1]["comments"]}
            assert got == {"leg00001": 3, "leg00002": 1, "leg00003": 2, "leg00004": 7}, got
            assert comments_api(p2, c2, "POST", "", {**ok, "project": "old-test", "id": "leg00005"})[0] == 201
            stored = {c["id"]: c["n"] for c in json.loads(legacy.read_text())["old-test"]}
            assert stored == {"leg00001": 3, "leg00002": 1, "leg00003": 2, "leg00004": 7, "leg00005": 4}, stored  # backfilled once, then stored
            s, b = comments_api(p2, c2, "POST", "", {**ok, "project": "full-test", "id": "leg99999"})
            assert s == 422 and "limit" in b["error"], (s, b)
        finally:
            p2.stop()


def run_proxy_misc(tmp, review_dir):
    @check("proxy: share link is the only stdout line, https with --public-host, and a token is generated when none is given")
    def _():
        p = Proxy(tmp, "link", review_dir, ["/=http://127.0.0.1:9"], token=None, extra=["--public-host", "https://my-pc.tail1234.ts.net"]).start()
        try:
            lines = p.out.read_text().splitlines()
            assert len(lines) == 1 and re.fullmatch(r"https://my-pc\.tail1234\.ts\.net/__review/\?t=[A-Za-z0-9_-]{30,}", lines[0]), lines
            p.token = lines[0].split("t=")[1]
            assert p.token not in p.err.read_text()
            status, h, _b = hreq(p.port, "GET", f"/__review/?t={p.token}")
            assert status == 302 and "set-cookie" in h
            status, _h, body = hreq(p.port, "POST", "/echo", {"Cookie": h["set-cookie"].split(";")[0]})
            assert status == 502  # nothing listens upstream: a clean 502, no hang, no traceback
        finally:
            p.stop()

    @check("proxy: a silent or half-sent request is closed after the idle timeout, before the token gate")
    def _():
        p = Proxy(tmp, "idle", review_dir, ["/=http://127.0.0.1:9"], extra=["--idle-timeout", "2"]).start()
        try:
            for data in (b"", b"GET / HTTP/1.1\r\nHost: x\r\n", b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 60000\r\n\r\n"):
                s = socket.create_connection(("127.0.0.1", p.port), timeout=9)
                t0 = time.time()
                try:
                    if data:
                        s.sendall(data)
                    s.recv(4096)  # the server closes the connection: b"" or an error answer
                except socket.timeout:
                    raise AssertionError(f"the server still waits after 9 s: {data!r}") from None
                except OSError:
                    pass
                finally:
                    s.close()
                assert time.time() - t0 < 6, (data, time.time() - t0)
            assert hreq(p.port, "GET", "/", {})[0] == 403  # still serving
        finally:
            p.stop()

    @check("proxy: default route is required, reserved prefix and bad routes are refused, weak token is refused")
    def _():
        run = lambda *args, env=None: subprocess.run([sys.executable, str(PROXY), "--port", str(free_port()), "--review-dir", str(review_dir), *args],
                                                     capture_output=True, text=True, timeout=20, env={**os.environ, **(env or {})})
        assert run("--route", "/api=http://127.0.0.1:9").returncode != 0
        assert run("--route", "/=http://127.0.0.1:9", "--route", "/__review=http://127.0.0.1:9").returncode != 0
        assert run("--route", "/=https://example.com").returncode != 0
        assert run("--route", "/=http://127.0.0.1:9/base").returncode != 0
        r = run("--route", "/=http://127.0.0.1:9", env={"REVIEW_TOKEN": "short"})
        assert r.returncode != 0 and "REVIEW_TOKEN" in r.stderr


def run_proxy_frame(browser, tmp, proxy, app, api_srv, review_dir):
    home = {"id": "home", "title": "Home", "src": "/"}
    orders = {"id": "orders", "title": "Orders", "src": "/orders"}
    (review_dir / "index.html").write_text(frame_page("frame-fix", [home, orders]), encoding="utf-8")
    (review_dir / "num.html").write_text(frame_page("num-fix", [home]), encoding="utf-8")
    (review_dir / "cross.html").write_text(frame_page("cross-fix", [{"id": "home", "title": "Home", "src": f"http://localhost:{app.server_address[1]}/"}]), encoding="utf-8")
    ctx = browser.new_context(viewport={"width": 1000, "height": 900})
    state = {}
    fl = lambda page: page.frame_locator("#cmt-frame")
    in_frame = lambda page: page.query_selector("#cmt-frame").content_frame()

    def save_comment(page, text, name="Ana"):
        pop = page.locator(".cmt-pop")
        expect(pop).to_be_visible(timeout=EXPECT_TIMEOUT)
        nm = pop.locator('input[aria-label="Your name"]')
        if nm.count():
            nm.fill(name)
        pop.locator("textarea").fill(text)
        pop.get_by_role("button", name="Save").click()
        expect(pop.locator('textarea[aria-label="Reply"]')).to_be_visible(timeout=EXPECT_TIMEOUT)

    def at_screen(page, sid):
        page.wait_for_function("s => cmt.screen() === s", arg=sid, timeout=6000)

    @check("frame: the token link loads the app in the iframe, drops t from the URL and runs in shared mode")
    def _():
        page = ctx.new_page()
        page.goto(f"{proxy.base}/__review/?t={REVIEW_TOKEN}")
        page.wait_for_selector("#cmt-root[data-mode]", state="attached")
        expect(fl(page).locator("#home-title")).to_be_visible(timeout=EXPECT_TIMEOUT)
        assert page.evaluate("location.search") == "" and page.evaluate("cmt.mode()") == "shared"
        at_screen(page, "path:/")
        expect(page.get_by_role("tab", name="Home")).to_have_attribute("aria-selected", "true")
        assert page.locator("iframe#cmt-frame").bounding_box()["width"] >= 998  # fills the window
        state["page"] = page

    page = state["page"]

    @check("frame: hover outlines an element inside the iframe")
    def _():
        fl(page).locator("#home-text").hover()
        hl = page.locator(".cmt-hl")
        expect(hl).to_be_visible()
        box, el = hl.bounding_box(), fl(page).locator("#home-text").bounding_box()
        assert abs(box["x"] - el["x"]) < 2 and abs(box["y"] - el["y"]) < 2 and abs(box["width"] - el["width"]) < 2 and abs(box["height"] - el["height"]) < 2, (box, el)

    @check("frame: Comment mode blocks the app, and a click pins a comment on the iframe element")
    def _():
        fl(page).locator("#go-orders").click()
        page.locator(".cmt-pop").get_by_role("button", name="Cancel").click()
        assert in_frame(page).evaluate("window.clicks") is None and in_frame(page).evaluate("location.pathname") == "/"
        box = fl(page).locator("#home-box").bounding_box()
        fl(page).locator("#home-box").click(position={"x": box["width"] * 0.75, "y": 40})
        save_comment(page, "Box comment")
        expect(page.locator(".cmt-pin")).to_have_count(1)
        expect(page.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, open")
        x, y = pin_center(page)
        assert abs(x - (box["x"] + box["width"] * 0.75)) < 3 and abs(y - (box["y"] + 40)) < 3, (x, y, box)
        c = page.evaluate("cmt.exportJSON().comments[0]")
        assert c["screen"] == "path:/" and c["path"] == "#home-box" and c["where"].startswith("Home page"), c
        page.keyboard.press("Escape")

    @check("frame: the pin follows iframe scrolling and hides when its anchor is out of view")
    def _():
        _x, y0 = pin_center(page)
        in_frame(page).evaluate("scrollTo(0, 150)")
        page.wait_for_timeout(150)
        _x, y1 = pin_center(page)
        assert abs((y0 - y1) - 150) < 2, (y0, y1)
        in_frame(page).evaluate("scrollTo(0, 1100)")
        expect(page.locator(".cmt-pin")).to_be_hidden()
        in_frame(page).evaluate("scrollTo(0, 0)")
        expect(page.locator(".cmt-pin")).to_be_visible()

    @check("frame: pins follow DOM changes in the app (debounced) and hide when the anchor is removed")
    def _():
        _x, y0 = pin_center(page)
        in_frame(page).evaluate("document.getElementById('home-text').style.height = '160px'")  # pushes the box down
        want = fl(page).locator("#home-box").bounding_box()["y"] + 40
        assert want - y0 > 50, (want, y0)
        page.wait_for_function("w => { const r = document.querySelector('.cmt-pin').getBoundingClientRect(); return Math.abs(r.top + r.height / 2 - w) < 2 }", arg=want, timeout=3000)
        in_frame(page).evaluate("document.getElementById('home-text').style.height = ''")
        in_frame(page).evaluate("document.getElementById('home-box').id = 'home-box-gone'")
        expect(page.locator(".cmt-pin")).to_have_count(0, timeout=3000)
        in_frame(page).evaluate("document.getElementById('home-box-gone').id = 'home-box'")
        expect(page.locator(".cmt-pin")).to_have_count(1, timeout=3000)

    @check("frame: client-side navigation switches the screen id and its pins, and back restores them")
    def _():
        page.get_by_role("button", name="Browse").click()
        fl(page).locator("#go-orders").click()
        at_screen(page, "path:/orders")
        expect(page.locator(".cmt-pin")).to_have_count(0)
        expect(page.get_by_role("tab", name="Orders")).to_have_attribute("aria-selected", "true")
        assert in_frame(page).evaluate("window.clicks") == 1
        page.get_by_role("button", name="Comment", exact=True).click()
        fl(page).locator("#orders-text").click()
        save_comment(page, "Orders comment")
        expect(page.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, open")
        page.keyboard.press("Escape")
        in_frame(page).evaluate("history.back()")
        at_screen(page, "path:/")
        expect(page.locator(".cmt-pin")).to_have_count(1)
        expect(page.get_by_role("tab", name="Home")).to_have_attribute("aria-selected", "true")
        assert sorted(c["screen"] for c in page.evaluate("cmt.exportJSON().comments")) == ["path:/", "path:/orders"]

    @check("frame: a tab loads another page and a panel item jumps back to its page")
    def _():
        page.get_by_role("tab", name="Orders").click()
        at_screen(page, "path:/orders")
        expect(fl(page).locator("#orders-title")).to_be_visible()
        expect(page.locator(".cmt-pin")).to_have_count(1)
        open_panel(page)
        page.locator('[aria-label="Filter"] button').nth(2).click()
        page.locator(".cmt-item", has_text="Box comment").click()
        at_screen(page, "path:/")
        expect(page.locator(".cmt-pop")).to_contain_text("Box comment")
        expect(page.locator(".cmt-pin")).to_have_count(1)
        page.get_by_role("button", name="Close", exact=True).first.click()
        page.keyboard.press("Escape")

    @check("frame: a page reload restores the pins from the proxy store")
    def _():
        page.reload()
        page.wait_for_selector("#cmt-root[data-mode]", state="attached")
        expect(fl(page).locator("#home-title")).to_be_visible(timeout=EXPECT_TIMEOUT)
        at_screen(page, "path:/")
        expect(page.locator(".cmt-pin")).to_have_count(1, timeout=EXPECT_TIMEOUT)
        expect(page.locator(".cmt-pin")).to_have_attribute("aria-label", "Comment 1, open")
        stored = json.loads(hreq(proxy.port, "GET", "/__review/api/comments?project=frame-fix", {"Cookie": cookie_for(proxy)})[2])["comments"]
        assert len(stored) == 2

    @check("frame: auto-login put the token in the shared origin storage before the app loaded")
    def _():
        expect(fl(page).locator("#token")).to_have_text(APP_TOKEN)
        assert in_frame(page).evaluate("localStorage.getItem('app_token')") == APP_TOKEN
        assert "app_session=" + APP_TOKEN in in_frame(page).evaluate("document.cookie")
        assert len(api_srv.calls) == 1 and api_srv.calls[0] == {"username": LOGIN_USER, "password": LOGIN_PASS}, api_srv.calls  # one login, cached
        status, _h, body = hreq(proxy.port, "GET", "/__review/session")
        assert status == 403 and APP_TOKEN.encode() not in body
        status, h, body = hreq(proxy.port, "GET", "/__review/session", {"Cookie": cookie_for(proxy)})
        assert status == 200 and h["cache-control"] == "no-store" and json.loads(body)["store"][0] == {"type": "localStorage", "key": "app_token", "value": APP_TOKEN}
        assert len(api_srv.calls) == 1

    @check("frame: a cross-origin iframe shows the banner, and page comments still work")
    def _():
        p = ctx.new_page()
        p.goto(f"{proxy.base}/__review/cross.html")
        p.wait_for_selector("#cmt-root[data-mode]", state="attached")
        expect(p.locator(".cmt-banner")).to_contain_text("another origin", timeout=EXPECT_TIMEOUT)
        expect(p.locator(".cmt-banner")).to_contain_text("Page comments still work")
        p.get_by_role("button", name="Page comment").click()
        save_comment(p, "Whole page comment")
        expect(p.locator(".cmt-pin")).to_have_count(1)
        assert p.evaluate("cmt.exportJSON().comments[0].path") == "" and p.evaluate("cmt.screen()") == "home"
        p.reload()
        p.wait_for_selector("#cmt-root[data-mode]", state="attached")
        expect(p.locator(".cmt-pin")).to_have_count(1, timeout=EXPECT_TIMEOUT)
        expect(p.locator(".cmt-banner")).to_be_visible(timeout=EXPECT_TIMEOUT)
        p.close()

    @check("frame: a javascript: or off-origin screen id from a comment or the URL hash never loads in the iframe")
    def _():
        ck = cookie_for(proxy)
        bad = ["path:javascript:window.top.__pwn=1", "path://evil.example/x", "path:/\\evil.example/x", "path:data:text/html,<script>top.__pwn=1</script>",
               "path:blob:http://127.0.0.1/x"]
        for i, sid in enumerate(bad):
            body = {"project": "frame-fix", "type": "comment", "id": f"xss0000{i}", "text": f"entry {i}", "author": "Eve", "screen": sid, "version": "v1", "where": f"xss entry {i}"}
            assert comments_api(proxy, ck, "POST", "?project=frame-fix", body)[0] == 201
        p = ctx.new_page()
        try:
            p.goto(f"{proxy.base}/__review/")
            expect(fl(p).locator("#home-title")).to_be_visible(timeout=EXPECT_TIMEOUT)
            open_panel(p)
            for i in range(len(bad)):
                p.locator(".cmt-item", has_text=f"xss entry {i}").click()
                p.wait_for_timeout(300)
                assert p.evaluate("window.__pwn") is None, bad[i]
                src = p.evaluate("document.getElementById('cmt-frame').getAttribute('src')") or ""
                assert src.startswith(("/", f"{proxy.base}/")) and not src.startswith("//"), (bad[i], src)
                assert in_frame(p).evaluate("location.origin") == proxy.base
            p.evaluate("location.hash = '#screen=path:javascript:window.top.__h=1'")
            p.wait_for_timeout(400)
            assert p.evaluate("window.__h") is None
            assert in_frame(p).evaluate("location.origin") == proxy.base
        finally:
            p.close()
            for i in range(len(bad)):
                comments_api(proxy, ck, "DELETE", f"?project=frame-fix&id=xss0000{i}&author=Eve")

    @check("frame: a hash route is part of the screen id, so pins do not show on another hash view")
    def _():
        p = ctx.new_page()
        try:
            p.goto(f"{proxy.base}/__review/")
            expect(fl(p).locator("#home-title")).to_be_visible(timeout=EXPECT_TIMEOUT)
            in_frame(p).evaluate("location.href = '/hashapp#/a'")
            at_screen(p, "path:/hashapp#/a")
            fl(p).locator("#ha-text").click()
            save_comment(p, "Hash A comment")
            p.keyboard.press("Escape")
            expect(p.locator(".cmt-pin")).to_have_count(1)
            in_frame(p).evaluate("location.hash = '#/b'")
            at_screen(p, "path:/hashapp#/b")
            expect(p.locator(".cmt-pin")).to_have_count(0)
            in_frame(p).evaluate("history.back()")
            at_screen(p, "path:/hashapp#/a")
            expect(p.locator(".cmt-pin")).to_have_count(1)
            assert p.evaluate("cmt.exportJSON().comments.filter(c => c.text === 'Hash A comment')[0].screen") == "path:/hashapp#/a"
        finally:
            p.close()

    @check("frame: shared mode keeps a pin number after the newest comment is deleted, before and after a reload")
    def _():
        p = ctx.new_page()
        labels = lambda: sorted(p.locator(".cmt-pin").evaluate_all("els=>els.map(e=>e.getAttribute('aria-label').split(',')[0])"))
        try:
            p.goto(f"{proxy.base}/__review/num.html")
            expect(fl(p).locator("#home-title")).to_be_visible(timeout=EXPECT_TIMEOUT)
            for sel, text in (("#home-title", "One"), ("#home-text", "Two")):
                fl(p).locator(sel).click()
                save_comment(p, text)
                p.keyboard.press("Escape")
            assert labels() == ["Comment 1", "Comment 2"], labels()
            p.locator('.cmt-pin[aria-label^="Comment 2,"]').click()  # delete the newest
            p.locator(".cmt-pop").get_by_role("button", name="Delete").first.click()
            expect(p.locator(".cmt-pin")).to_have_count(1)
            expect(p.locator(".cmt-status")).to_have_text("Synced", timeout=EXPECT_TIMEOUT)
            fl(p).locator("#home-box").click()
            save_comment(p, "Three")
            p.keyboard.press("Escape")
            assert labels() == ["Comment 1", "Comment 3"], labels()  # the browser and the server agree on the number
            expect(p.locator(".cmt-status")).to_have_text("Synced", timeout=EXPECT_TIMEOUT)
            p.reload()
            p.wait_for_selector("#cmt-root[data-mode]", state="attached")
            expect(p.locator(".cmt-pin")).to_have_count(2, timeout=EXPECT_TIMEOUT)
            assert labels() == ["Comment 1", "Comment 3"], labels()
        finally:
            p.close()
    ctx.close()


@check("frame template: layer block is identical to index.html, config declares frame mode, inject.py keeps it current")
def frame_template_test():
    assert LAYER.findall(FRAME_TEMPLATE) == LAYER.findall(TEMPLATE)
    cfg = json.loads(re.search(r'id="cmt-config">(.*?)</script>', FRAME_TEMPLATE, re.S).group(1))
    assert cfg["apiBase"] == "/__review/api/comments" and cfg["frame"]["screens"][0]["src"]
    assert 'id="cmt-frame"' in FRAME_TEMPLATE
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "index.html"
        f.write_text(FRAME_TEMPLATE, encoding="utf-8")
        out = subprocess.run([sys.executable, str(SKILL / "scripts" / "inject.py"), str(f)], capture_output=True, text=True)
        assert out.returncode == 0 and "already current" in out.stdout, out


def run_proxy(browser, tmp):
    review_dir = tmp / "review"
    review_dir.mkdir()
    (review_dir / "index.html").write_text(frame_page("frame-fix", [{"id": "home", "title": "Home", "src": "/"}]), encoding="utf-8")
    app, api_srv = serve(AppHandler), serve(ApiHandler)
    session = tmp / "session.json"
    session.write_text(json.dumps({
        "login": {"route": "/api", "method": "POST", "path": "/api/v1/auth/token", "encoding": "form",
                  "fields": {"username": "$REVIEW_LOGIN_USER", "password": "$REVIEW_LOGIN_PASS"}},
        "tokenField": "access_token",
        "store": [{"type": "localStorage", "key": "app_token", "value": "{token}"}, {"type": "cookie", "key": "app_session", "value": "{token}"}]}), encoding="utf-8")
    routes = [f"/=http://127.0.0.1:{app.server_address[1]}", f"/api=http://127.0.0.1:{api_srv.server_address[1]}"]

    @check("proxy: auto-login config fails fast when an environment variable is missing, without printing values")
    def _():
        p = Proxy(tmp, "nologin", review_dir, routes, extra=["--session-config", str(session)], env={"REVIEW_LOGIN_USER": LOGIN_USER}).start(expect_exit=True)
        assert p.proc.wait(timeout=10) != 0
        err = p.err.read_text()
        assert "REVIEW_LOGIN_PASS" in err and LOGIN_USER not in err and REVIEW_TOKEN not in p.out.read_text() + err
        assert LOGIN_PASS not in session.read_text()  # the file holds variable names only

    @check("proxy: auto-login config refuses a literal credential value and never prints it")
    def _():
        literal = tmp / "literal.json"
        literal.write_text(json.dumps({"login": {"route": "/api", "method": "POST", "path": "/x", "encoding": "form", "fields": {"username": "$REVIEW_LOGIN_USER", "password": "hunter2-literal"}},
                                       "tokenField": "access_token", "store": []}), encoding="utf-8")
        p = Proxy(tmp, "literal", review_dir, routes, extra=["--session-config", str(literal)], env={"REVIEW_LOGIN_USER": LOGIN_USER}).start(expect_exit=True)
        assert p.proc.wait(timeout=10) != 0
        err = p.err.read_text()
        assert "password" in err and "hunter2-literal" not in err + p.out.read_text()

    env = {"REVIEW_LOGIN_USER": LOGIN_USER, "REVIEW_LOGIN_PASS": LOGIN_PASS}
    proxy = Proxy(tmp, "main", review_dir, routes, extra=["--session-config", str(session)], env=env).start()
    try:
        run_proxy_http(tmp, app, api_srv, proxy, review_dir)
        run_proxy_frame(browser, tmp, proxy, app, api_srv, review_dir)

        @check("frame: the wrapper renews the app login after the app token expires, when the window gets focus")
        def _():
            api_srv.expires = 1
            p2 = Proxy(tmp, "renew", review_dir, routes, extra=["--session-config", str(session)], env=env).start()
            c = browser.new_context()
            try:
                page = c.new_page()
                page.goto(f"{p2.base}/__review/?t={REVIEW_TOKEN}")
                page.wait_for_function("localStorage.getItem('app_token')", timeout=6000)
                assert page.evaluate("localStorage.getItem('app_token')") == APP_TOKEN
                api_srv.suffix = "-renewed"
                time.sleep(1.3)  # the proxy cache lives min(10 minutes, expires_in) = 1 second
                page.evaluate("dispatchEvent(new Event('focus'))")
                page.wait_for_function("t => localStorage.getItem('app_token') === t", arg=APP_TOKEN + "-renewed", timeout=6000)
            finally:
                api_srv.expires, api_srv.suffix = 3600, ""
                c.close()
                p2.stop()

        @check("proxy: credentials, tokens and cookies never appear in the proxy output")
        def _():
            out, err = proxy.out.read_text(), proxy.err.read_text()
            assert out.strip() == proxy.link() and len(out.splitlines()) == 1 and REVIEW_TOKEN in out
            secrets_ = [LOGIN_PASS, LOGIN_USER, APP_TOKEN, cookie_for(proxy).split("=", 1)[1]]
            assert not any(s in err for s in secrets_ + [REVIEW_TOKEN]), err
            assert not any(s in out for s in secrets_), out
            for f in tmp.rglob("*"):  # every file the run wrote: logs, stores, configs, pages. Only a .out file holds the share link
                if f.is_file():
                    data = f.read_bytes()
                    for s in secrets_ + ([] if f.suffix == ".out" else [REVIEW_TOKEN]):
                        assert s.encode() not in data, (f.name, "holds a secret")
    finally:
        proxy.stop()
    run_proxy_comments(tmp, review_dir)
    run_proxy_misc(tmp, review_dir)
    app.shutdown()
    api_srv.shutdown()


# ---- deploy.sh account guard ----
WHOAMI_TWO = """ ⛅️ wrangler 4.0.0
Getting User settings...
👋 You are logged in with an OAuth Token, associated with the email test@example.com.
┌──────────────────┬──────────────────────────────────┐
│ Account Name     │ Account ID                       │
├──────────────────┼──────────────────────────────────┤
│ First account    │ {a} │
│ Second account   │ {b} │
└──────────────────┴──────────────────────────────────┘
"""
STUB_NPM = """#!/usr/bin/env bash
# Stand-in for: npm exec --yes wrangler@latest -- <wrangler args>
shift 4
echo "$*" >> "$STUB_LOG"
case "$1" in
  whoami) cat "$STUB_WHOAMI" ;;
  kv) [[ "$2 $3" == "namespace list" ]] && echo '[{"id":"00000000000000000000000000000001","title":"guard-test-comments"}]' ;;
  deploy) echo "Deployed https://guard-test.example.workers.dev" ;;
esac
exit 0
"""


def run_deploy_guard(tmp):
    bin_dir, proto = tmp / "stubbin", tmp / "proto"
    bin_dir.mkdir()
    proto.mkdir()
    (proto / "index.html").write_text(fixture(), encoding="utf-8")
    (bin_dir / "npm").write_text(STUB_NPM, encoding="utf-8")
    (bin_dir / "npm").chmod(0o755)
    A, B = "a" * 32, "b" * 32

    def deploy(whoami, extra_env=None):
        n = len(list(tmp.glob("stub-*.log")))
        (tmp / "whoami.txt").write_text(whoami, encoding="utf-8")
        log = tmp / f"stub-{n}.log"
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "STUB_WHOAMI": str(tmp / "whoami.txt"), "STUB_LOG": str(log), "BUILD_DIR": str(tmp / f"build-{n}")}
        env.pop("CLOUDFLARE_ACCOUNT_ID", None)
        env.update(extra_env or {})
        log.touch()
        r = subprocess.run(["bash", str(SKILL / "scripts" / "deploy.sh"), str(proto), "guard-test"], env=env, capture_output=True, text=True, timeout=60)
        return r, log.read_text()

    @check("deploy.sh: more than one account without CLOUDFLARE_ACCOUNT_ID stops and lists the accounts")
    def _():
        r, calls = deploy(WHOAMI_TWO.format(a=A, b=B))
        assert r.returncode == 3 and r.stdout == "", (r.returncode, r.stdout, r.stderr)
        assert A in r.stderr and B in r.stderr and "CLOUDFLARE_ACCOUNT_ID" in r.stderr, r.stderr
        assert "deploy" not in calls and "kv" not in calls, calls  # nothing was created or deployed

    @check("deploy.sh: more than one account with CLOUDFLARE_ACCOUNT_ID goes on, and one account needs no variable")
    def _():
        r, calls = deploy(WHOAMI_TWO.format(a=A, b=B), {"CLOUDFLARE_ACCOUNT_ID": B})
        assert r.returncode == 0 and re.fullmatch(r"https://guard-test\.example\.workers\.dev/\?k=[A-Za-z0-9_-]+\n", r.stdout), (r.stdout, r.stderr)
        assert "deploy" in calls
        one = WHOAMI_TWO.format(a=A, b=B).replace(f"│ Second account   │ {B} │\n", "")
        r, _c = deploy(one)
        assert r.returncode == 0 and ".workers.dev/?k=" in r.stdout, (r.stdout, r.stderr)

    @check("deploy.sh: not logged in still stops with exit code 2")
    def _():
        r, calls = deploy("You are not authenticated. Please run `wrangler login`.\n")
        assert r.returncode == 2 and "wrangler login" in r.stderr and "deploy" not in calls, (r.returncode, r.stderr)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="prototype-review-test-"))
    served = tmp / "static"
    served.mkdir()
    (served / "index.html").write_text(fixture(), encoding="utf-8")
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(Quiet, directory=str(served))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    proc = None
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except Exception:  # noqa: BLE001 - bundled browser missing or wrong version
                browser = p.chromium.launch(headless=True, executable_path="/usr/bin/chromium")
            run_local(browser, base, served)
            run_blocked(browser, base)
            run_proxy(browser, tmp)
            run_deploy_guard(tmp)
            try:
                proc, shared_base = start_wrangler(tmp)
                run_shared(browser, shared_base)
            except Exception as e:  # noqa: BLE001
                results.append(("shared: wrangler dev starts", e))
                print(f"FAIL  shared: wrangler dev starts: {str(e)[:600]}")
            browser.close()
    finally:
        if proc:
            stop(proc)
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [n for n, e in results if e]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
