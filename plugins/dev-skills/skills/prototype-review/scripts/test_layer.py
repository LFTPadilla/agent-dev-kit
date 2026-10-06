#!/usr/bin/env python3
"""Headless test of the review layer: local mode, then shared mode on a local `wrangler dev`.

Run: uv run --with playwright python scripts/test_layer.py
Needs: node (npm exec wrangler), curl, and Chromium (bundled, else /usr/bin/chromium).
Everything runs in a temp dir. It never logs in to Cloudflare and never deploys.
"""
import functools
import http.server
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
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
    ctx_a.close()
    ctx_b.close()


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
