#!/usr/bin/env python3
"""Token-gated review proxy for a RUNNING web app. Python 3.9+, standard library only.

Usage:
  REVIEW_TOKEN=<optional> review-proxy.py --port 8787 --review-dir DIR \\
      --route /=http://127.0.0.1:3000 --route /api=http://127.0.0.1:8000 \\
      [--session-config FILE] [--comments-file FILE] [--public-host HOST]

Routes (the proxy listens on 127.0.0.1 only):
  /__review/               static files from --review-dir (the wrapper page)
  /__review/api/comments   comments API, same contract as assets/worker/worker.js, stored in a JSON file
  /__review/session        optional server-side auto-login (see --session-config)
  everything else          reverse proxy to the upstream with the longest matching --route prefix

Every request needs the session cookie. A request with ?t=<token> sets the cookie and redirects without t.
The share link goes to stdout once. It is never written to a file or a log.
"""
import argparse
import copy
import hashlib
import hmac
import http.client
import http.server
import json
import math
import mimetypes
import os
import re
import secrets
import select
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

PREFIX = "/__review"
COOKIE = "review_session"
COOKIE_AGE = 7 * 24 * 3600
SESSION_TTL = 600
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "trailers", "transfer-encoding", "upgrade"}
DROP_IN = HOP | {"host", "content-length", "expect", "forwarded", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-real-ip"}
DROP_OUT = HOP | {"server", "date", "referrer-policy", "x-robots-tag"}

# ---- Comments store: same limits and rules as assets/worker/worker.js ----
MAX = dict(text=4000, author=80, where=200, path=1000, screen=64, version=20, comments=500, replies=100, body=200000)
ID = re.compile(r"[a-z0-9]{4,40}")
PROJECT = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
COMMENT_FIELDS = ["project", "type", "id", "n", "screen", "version", "path", "fx", "fy", "pageX", "pageY", "where", "text", "author", "createdAt", "resolved", "replies"]
REPLY_FIELDS = ["project", "type", "commentId", "id", "text", "author", "createdAt"]
PATCH_FIELDS = ["project", "id", "replyId", "text", "resolved", "author"]
DELETE_PARAMS = ["project", "id", "replyId", "author"]


class Fail(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def exact(keys, allowed):
    extra = [k for k in keys if k not in allowed]
    if extra:
        raise Fail(400, "unknown field: " + extra[0])


def text(v, name, limit, required=True):
    if not isinstance(v, str):
        raise Fail(400, name + " must be a string")
    if required and not v.strip():
        raise Fail(400, name + " is required")
    if len(v) > limit:
        raise Fail(400, f"{name} is longer than {limit} characters")
    return v


def num(b, name):
    if name not in b:
        return 0
    v = b[name]
    try:
        ok = not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
    except OverflowError:  # an integer too large for a float: the Worker reads it as Infinity
        ok = False
    if not ok:
        raise Fail(400, name + " must be a number")
    return v


def ident(v, name):
    if not isinstance(v, str) or not ID.fullmatch(v):
        raise Fail(400, name + " must be 4 to 40 lowercase letters or digits")
    return v


def when(b):
    if "createdAt" not in b:
        d = datetime.now(timezone.utc)
    else:
        v = b["createdAt"]
        try:
            d = datetime.fromisoformat(v.replace("Z", "+00:00"))
            d = d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
        except (AttributeError, ValueError, OverflowError):
            raise Fail(400, "createdAt must be an ISO date") from None
    return d.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def dflt(b, k, d):  # JavaScript "b[k] ?? d"
    return d if b.get(k) is None else b[k]


def make_reply(r):
    if not isinstance(r, dict):
        raise Fail(400, "reply must be an object")
    exact(r.keys(), [k for k in REPLY_FIELDS if k not in ("project", "type", "commentId")])
    return {"id": ident(r.get("id"), "reply id"), "author": text(r.get("author"), "author", MAX["author"]),
            "text": text(r.get("text"), "text", MAX["text"]), "createdAt": when(r)}


def group(c):
    return (c["screen"], c["version"])


def next_n(lst, c, hw):  # hw: highest number ever used per screen and version, so a delete never frees a number
    return max(hw.get("|".join(group(c)), 0), max((x.get("n", 0) for x in lst if group(x) == group(c)), default=0)) + 1


def backfill(lst, hw):  # old comments without n get the next free number once, in creation order
    for c in sorted(lst, key=lambda x: (x["createdAt"], x["id"])):
        if not c.get("n"):
            c["n"] = next_n(lst, c, hw)
            hw["|".join(group(c))] = c["n"]


def find(lst, cid):
    for c in lst:
        if c["id"] == cid:
            return c
    raise Fail(404, "comment not found")


def create(lst, b, hw):
    if b.get("type") == "reply":
        exact(b.keys(), REPLY_FIELDS)
        c = find(lst, ident(b.get("commentId"), "commentId"))
        r = make_reply({k: b[k] for k in ("id", "author", "text", "createdAt") if k in b})
        if len(c["replies"]) >= MAX["replies"]:
            raise Fail(422, "reply limit reached")
        if any(x["id"] == r["id"] for x in c["replies"]):
            raise Fail(409, "reply exists")
        c["replies"].append(r)
        return
    if b.get("type") != "comment":
        raise Fail(400, "type must be comment or reply")
    exact(b.keys(), COMMENT_FIELDS)
    if len(lst) >= MAX["comments"]:
        raise Fail(422, "comment limit reached")
    reps = b.get("replies")
    if reps is not None and (not isinstance(reps, list) or len(reps) > MAX["replies"]):
        raise Fail(400, "invalid replies")
    if "n" in b:
        num(b, "n")  # accepted and ignored: the server numbers comments
    c = {
        "id": ident(b.get("id"), "id"),
        "screen": text(dflt(b, "screen", "main"), "screen", MAX["screen"]),
        "version": text(dflt(b, "version", "v1"), "version", MAX["version"]),
        "path": text(dflt(b, "path", ""), "path", MAX["path"], False),
        "fx": num(b, "fx"), "fy": num(b, "fy"), "pageX": num(b, "pageX"), "pageY": num(b, "pageY"),
        "where": text(dflt(b, "where", ""), "where", MAX["where"], False),
        "text": text(b.get("text"), "text", MAX["text"]),
        "author": text(b.get("author"), "author", MAX["author"]),
        "createdAt": when(b),
        "resolved": b.get("resolved") is True,
        "replies": [make_reply(r) for r in (reps or [])],
    }
    if any(x["id"] == c["id"] for x in lst):
        raise Fail(409, "comment exists")
    c["n"] = hw["|".join(group(c))] = next_n(lst, c, hw)
    lst.append(c)


def target(lst, b):  # only the author can change or delete text. Authors are typed names: this stops mistakes, not attackers
    c = find(lst, ident(b.get("id"), "id"))
    if "replyId" not in b:
        return c, c
    for r in c["replies"]:
        if r["id"] == b["replyId"]:
            return c, r
    raise Fail(404, "reply not found")


def edit(lst, b):
    exact(b.keys(), PATCH_FIELDS)
    c, item = target(lst, b)
    if "text" not in b and "resolved" not in b:
        raise Fail(400, "nothing to change")
    if "text" in b:
        if item["author"] != text(b.get("author"), "author", MAX["author"]):
            raise Fail(403, "only the author can edit")
        item["text"] = text(b["text"], "text", MAX["text"])
    if "resolved" in b:
        if not isinstance(b["resolved"], bool) or item is not c:
            raise Fail(400, "resolved must be a boolean on a comment")
        c["resolved"] = b["resolved"]


def remove(lst, q):
    c, item = target(lst, q)
    if item["author"] != q.get("author", ""):
        raise Fail(403, "only the author can delete")
    if item is c:
        lst.remove(c)
    else:
        c["replies"].remove(item)


class Store:
    # ponytail: one global lock and one JSON file. Fine for a few reviewers and 500 comments per project.
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.data = {}
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                sys.exit(f"{self.path}: expected a JSON object of project to comment list")

    def persist(self, data):  # atomic: write a temp file in the same folder, then rename
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def handle(self, method, query, raw):
        try:
            return self._handle(method, query, raw)
        except Fail as e:
            return e.status, {"error": str(e)}
        except OSError:
            return 500, {"error": "server error"}

    def _handle(self, method, query, raw):
        if method not in ("GET", "POST", "PATCH", "DELETE"):
            raise Fail(405, "method not allowed")
        pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
        q = dict(pairs)
        body = None
        if method in ("POST", "PATCH"):
            if len(raw) > MAX["body"]:
                raise Fail(413, "payload too large")
            try:
                body = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, RecursionError):  # RecursionError: JSON nested too deep
                raise Fail(400, "invalid JSON") from None
            if not isinstance(body, dict):
                raise Fail(400, "body must be an object")
        else:
            exact([k for k, _ in pairs], ["project"] if method == "GET" else DELETE_PARAMS)
        project = body.get("project") if body is not None else q.get("project")
        if not isinstance(project, str) or not PROJECT.fullmatch(project):
            raise Fail(400, "invalid project")
        with self.lock:
            lst = copy.deepcopy(self.data.get(project, []))
            hw = dict(self.data.get("n:" + project, {}))  # "n:" cannot be a project name
            backfill(lst, hw)
            if method == "GET":
                return 200, {"comments": lst}
            status = 200
            if method == "POST":
                create(lst, body, hw)
                status = 201
            elif method == "PATCH":
                edit(lst, body)
            else:
                remove(lst, q)
            data = dict(self.data, **{project: lst, "n:" + project: hw})
            self.persist(data)
            self.data = data
            return status, {"ok": True}


# ---- Upstreams and auto-login ----
class Upstream:
    def __init__(self, url):
        u = urllib.parse.urlsplit(url)
        if u.scheme != "http" or not u.hostname or u.path not in ("", "/") or u.query or u.username:
            sys.exit(f"upstream must look like http://127.0.0.1:3000 (http only, no path): {url}")
        self.host, self.port = u.hostname, u.port or 80
        self.netloc = u.netloc
        self.origin = f"http://{u.netloc}"


class Router:
    def __init__(self, routes):
        self.routes = {}
        for r in routes:
            prefix, sep, url = r.partition("=")
            if not sep or not prefix.startswith("/"):
                sys.exit(f"--route must look like /prefix=http://host:port, got: {prefix}")
            prefix = prefix.rstrip("/") or "/"
            if prefix == PREFIX or prefix.startswith(PREFIX + "/"):
                sys.exit(f"{PREFIX} is reserved for the review pages")
            self.routes[prefix] = Upstream(url)
        if "/" not in self.routes:
            sys.exit("a default route is required: --route /=http://127.0.0.1:3000")

    def pick(self, path):  # longest prefix wins. The prefix must end at a path segment
        for prefix in sorted(self.routes, key=len, reverse=True):
            if prefix == "/" or path == prefix or path.startswith(prefix + "/"):
                return self.routes[prefix]


def resolve_env(node, missing):  # strings that start with $ come from the environment
    if isinstance(node, str) and node.startswith("$"):
        v = os.environ.get(node[1:], "")
        if not v:
            missing.append(node[1:])
        return v
    if isinstance(node, dict):
        return {k: resolve_env(v, missing) for k, v in node.items()}
    if isinstance(node, list):
        return [resolve_env(v, missing) for v in node]
    return node


class Session:
    """Logs in to the app on the server. The credentials stay in memory. They are never written or printed."""

    def __init__(self, path, router):
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            sys.exit(f"--session-config: {e}")
        fields = raw.get("login", {}).get("fields") if isinstance(raw, dict) and isinstance(raw.get("login"), dict) else None
        literal = sorted(k for k, v in fields.items() if not (isinstance(v, str) and v.startswith("$"))) if isinstance(fields, dict) else []
        if literal:  # credentials must not sit in a file: only the field names are printed
            sys.exit("--session-config: every login.fields value must be a $VARIABLE name. Literal values found for: " + ", ".join(literal))
        missing = []
        cfg = resolve_env(raw, missing)
        if missing:
            sys.exit("--session-config needs these environment variables: " + ", ".join(sorted(set(missing))))
        try:
            self.login = cfg["login"]
            self.token_field = cfg["tokenField"]
            self.store = cfg["store"]
            assert self.login["path"].startswith("/") and isinstance(self.login["fields"], dict)
            self.login.setdefault("method", "POST")
            self.login.setdefault("route", "/")
            assert self.login["encoding"] in ("form", "json") and isinstance(self.token_field, str)
            assert isinstance(self.store, list) and all(
                s["type"] in ("localStorage", "sessionStorage", "cookie") and isinstance(s["key"], str) and isinstance(s["value"], str) for s in self.store)
        except (KeyError, TypeError, AssertionError):
            sys.exit("--session-config: expected login{route,method,path,encoding,fields}, tokenField and store[{type,key,value}]")
        self.router = router
        self.lock = threading.Lock()
        self.cache = None

    def get(self):
        with self.lock:
            if self.cache and self.cache[0] > time.time():
                return self.cache[1]
            payload, ttl = self.do_login()
            self.cache = (time.time() + ttl, payload)
            return payload

    def do_login(self):
        lg, up = self.login, self.router.pick(self.login["route"])
        if lg["encoding"] == "form":
            body, ctype = urllib.parse.urlencode(lg["fields"]).encode(), "application/x-www-form-urlencoded"
        else:
            body, ctype = json.dumps(lg["fields"]).encode(), "application/json"
        conn = http.client.HTTPConnection(up.host, up.port, timeout=15)
        try:
            conn.request(lg["method"], lg["path"], body=body, headers={"Content-Type": ctype, "Accept": "application/json"})
            resp = conn.getresponse()
            data = resp.read(1 << 20)
        except (OSError, http.client.HTTPException) as e:
            raise Fail(502, "login failed") from e
        finally:
            conn.close()
        if not 200 <= resp.status < 300:
            print(f"review-proxy: auto-login answered HTTP {resp.status}", file=sys.stderr)
            raise Fail(502, "login failed")
        try:
            j = json.loads(data)
            token = j
            for part in self.token_field.split("."):
                token = token[part]
            assert isinstance(token, str) and token
        except (ValueError, KeyError, TypeError, AssertionError):
            print("review-proxy: auto-login answer has no token", file=sys.stderr)
            raise Fail(502, "login failed") from None
        ttl = SESSION_TTL
        if isinstance(j.get("expires_in"), int) and j["expires_in"] > 0:
            ttl = min(ttl, j["expires_in"])
        store = [{"type": s["type"], "key": s["key"].replace("{token}", token), "value": s["value"].replace("{token}", token)} for s in self.store]
        return {"store": store}, ttl


# ---- Frame headers ----
def frame_fix(name, v):  # let the wrapper page frame the app: X-Frame-Options DENY becomes SAMEORIGIN. Nothing else changes
    return "SAMEORIGIN" if name.lower() == "x-frame-options" and v.strip().upper() == "DENY" else v


def relay(a, b):  # copy bytes both ways until one side closes. Used for WebSocket
    socks = [a, b]
    try:
        while True:
            ready, _, _ = select.select(socks, [], [], 600)
            if not ready:
                return
            for s in ready:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except OSError:
        return


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        print("review-proxy: connection error", file=sys.stderr)  # no details: they could hold headers


class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 30  # seconds without a byte from the client. Closes slow or silent connections, also before the token gate
    protocol_version = "HTTP/1.1"
    server_version = "review-proxy"
    sys_version = ""

    def log_message(self, *args):  # request lines can hold the token, so nothing is logged
        pass

    def version_string(self):
        return self.server_version

    def end_headers(self):
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Robots-Tag", "noindex")
        super().end_headers()

    # -- small helpers --
    def reply(self, status, body=b"", ctype="text/html; charset=utf-8", extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def reply_json(self, status, obj):
        self.reply(status, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def drain(self):  # read a small unsent body, so closing the socket does not reset the connection before the client reads the answer
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if 0 < n <= 65536:
            self.rfile.read(n)
        self.close_connection = True

    def bad_request(self):
        self.close_connection = True
        self.reply(400, b"Bad request")

    def forbidden(self):
        self.drain()
        self.reply(403, b"<!doctype html><title>Forbidden</title><p>This review link is missing or no longer valid. Ask for a new link.</p>")

    def read_body(self, limit=None):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or (limit is not None and n > limit):
            raise ValueError
        return self.rfile.read(n)

    # -- gate --
    def cookie_ok(self):
        want = self.server.cookie_value.encode()
        for line in self.headers.get_all("Cookie") or []:
            for part in line.split(";"):
                k, _, v = part.strip().partition("=")
                if k == COOKIE and hmac.compare_digest(v.encode(), want):
                    return True
        return False

    def handle_any(self):
        if not self.path.startswith("/"):  # absolute-form request lines ("GET http://other/") would make an open proxy
            self.drain()
            return self.reply(400, b"Bad request")
        path, _, query = self.path.partition("?")
        tokens = [v for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True) if k == "t"]
        if any(hmac.compare_digest(v.encode(), self.server.token.encode()) for v in tokens):
            rest = "&".join(p for p in query.split("&") if urllib.parse.unquote_plus(p.split("=", 1)[0]) != "t")  # same decoding as the token test
            cookie = f"{COOKIE}={self.server.cookie_value}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age={COOKIE_AGE}"
            return self.reply(302, extra=[("Location", "/" + path.lstrip("/\\") + ("?" + rest if rest else "")), ("Set-Cookie", cookie)])
        if not self.cookie_ok():
            return self.forbidden()
        if path == PREFIX:
            return self.reply(302, extra=[("Location", PREFIX + "/" + ("?" + query if query else ""))])
        if path.startswith(PREFIX + "/"):
            sub = path[len(PREFIX) + 1:]
            if sub == "api/comments":
                return self.comments_api(query)
            if sub == "session":
                return self.session()
            return self.static(sub)
        return self.forward(path)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_any

    # -- /__review/ --
    def static(self, sub):
        if self.command not in ("GET", "HEAD"):
            return self.reply(405, b"Method not allowed")
        rel = urllib.parse.unquote(sub)
        if rel == "" or rel.endswith("/"):
            rel += "index.html"
        root = self.server.review_dir
        f = None
        try:
            if "\0" not in rel and "\\" not in rel:
                f = (root / rel).resolve()  # follows symlinks and removes ".."
        except (OSError, ValueError):
            pass
        inside = f is not None and root in f.parents and not any(p.startswith(".") for p in f.relative_to(root).parts)
        if not inside or not f.is_file() or f == self.server.comments_file:
            return self.reply(404, b"Not found")
        self.reply(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")

    def comments_api(self, query):
        try:
            if self.headers.get("Transfer-Encoding"):
                raise OverflowError
            raw = self.read_body(MAX["body"])
        except OverflowError:
            self.close_connection = True
            return self.reply_json(411, {"error": "length required"})
        except ValueError:
            self.close_connection = True
            return self.reply_json(413, {"error": "payload too large"})
        status, obj = self.server.store.handle(self.command, query, raw)
        self.reply_json(status, obj)

    def session(self):
        sess = self.server.session
        if self.command != "GET" or sess is None:
            return self.reply_json(404, {"error": "not found"})
        try:
            self.reply_json(200, sess.get())
        except Fail as e:
            self.reply_json(e.status, {"error": str(e)})

    # -- reverse proxy --
    def forward(self, path):
        up = self.server.router.pick(path)
        if (self.headers.get("Upgrade") or "").lower() == "websocket":
            return self.tunnel(up)
        conn_tokens = {t.strip().lower() for t in (self.headers.get("Connection") or "").split(",")}
        headers = {}
        for k, v in self.headers.items():
            lk = k.lower()
            if lk in DROP_IN or lk in conn_tokens:
                continue
            if lk == "cookie":
                v = "; ".join(p.strip() for p in v.split(";") if p.strip().split("=", 1)[0] != COOKIE)
                if not v:
                    continue
            headers[k] = headers[k] + (", " if lk != "cookie" else "; ") + v if k in headers else v
        headers.update({"Host": up.netloc, "Connection": "close", "X-Forwarded-Proto": self.server.proto,
                        "X-Forwarded-Host": self.headers.get("Host", ""), "X-Forwarded-For": self.client_address[0]})
        body, chunked = None, False
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            headers["Transfer-Encoding"], body, chunked = "chunked", self.chunks(), True
        else:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n < 0:
                    raise ValueError
            except ValueError:
                return self.bad_request()
            if n:
                headers["Content-Length"], body = str(n), self.sized(n)
            elif self.command in ("POST", "PUT", "PATCH"):
                headers["Content-Length"] = "0"
        conn = http.client.HTTPConnection(up.host, up.port, timeout=120)
        try:
            try:
                conn.request(self.command, self.path, body=body, headers=headers, encode_chunked=chunked)
                resp = conn.getresponse()
            except ValueError:  # a malformed chunk size in the request body
                return self.bad_request()
            except (OSError, http.client.HTTPException):
                self.close_connection = True
                return self.reply(502, b"<!doctype html><title>Bad gateway</title><p>The app did not answer.</p>")
            self.pass_response(resp, up)
        finally:
            conn.close()

    def sized(self, n):  # stream a request body of known length
        while n > 0:
            data = self.rfile.read(min(n, 65536))
            if not data:
                return
            n -= len(data)
            yield data

    def chunks(self):  # decode a chunked request body. The upstream call encodes it again
        while True:
            size = int(self.rfile.readline(1024).split(b";")[0].strip() or b"0", 16)
            if size < 0:
                raise ValueError
            if size == 0:
                while self.rfile.readline(65536) not in (b"\r\n", b"\n", b""):
                    pass
                return
            yield self.rfile.read(size)
            self.rfile.readline(8)

    def pass_response(self, resp, up):
        conn_tokens = {t.strip().lower() for t in (resp.getheader("Connection") or "").split(",")}
        self.send_response(resp.status, resp.reason)
        sized = False
        for k, v in resp.msg.items():
            lk = k.lower()
            if lk in DROP_OUT or lk in conn_tokens:
                continue
            if lk == "location" and v.startswith(up.origin):
                v = v[len(up.origin):] or "/"
            sized = sized or lk == "content-length"
            self.send_header(k, frame_fix(k, v))
        bodyless = self.command == "HEAD" or resp.status in (204, 304) or resp.status < 200
        stream_chunked = not sized and not bodyless and self.request_version != "HTTP/1.0"
        if stream_chunked:
            self.send_header("Transfer-Encoding", "chunked")
        elif not sized and not bodyless:
            self.close_connection = True
        self.end_headers()
        if bodyless:
            return
        try:
            while True:
                data = resp.read1(65536)
                if not data:
                    break
                self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) if stream_chunked else data)
            if stream_chunked:
                self.wfile.write(b"0\r\n\r\n")
        except (OSError, http.client.HTTPException):
            self.close_connection = True

    def tunnel(self, up):  # WebSocket: send the handshake upstream, then copy bytes both ways
        self.close_connection = True
        clean = lambda v: re.sub(r"[\r\n]+", " ", v)
        lines = [f"{self.command} {self.path} HTTP/1.1", f"Host: {up.netloc}"]
        for k, v in self.headers.items():
            if k.lower() in ("host", "cookie", "forwarded", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"):
                continue
            lines.append(f"{k}: {clean(v)}")
        cookie = "; ".join(p.strip() for line in self.headers.get_all("Cookie") or [] for p in line.split(";") if p.strip().split("=", 1)[0] != COOKIE)
        if cookie:
            lines.append("Cookie: " + clean(cookie))
        lines += [f"X-Forwarded-Proto: {self.server.proto}", f"X-Forwarded-Host: {clean(self.headers.get('Host', ''))}", f"X-Forwarded-For: {self.client_address[0]}"]
        try:
            s = socket.create_connection((up.host, up.port), timeout=10)
        except OSError:
            return self.reply(502, b"Bad gateway")
        try:
            s.settimeout(None)
            s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace"))
            relay(self.connection, s)
        except OSError:
            pass
        finally:
            s.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Token-gated review proxy for a running web app.")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--review-dir", required=True, help="folder with the wrapper page (index.html)")
    ap.add_argument("--route", action="append", default=[], metavar="PREFIX=URL", help="repeatable. A default /=URL is required")
    ap.add_argument("--session-config", help="JSON file that describes the server-side auto-login")
    ap.add_argument("--comments-file", help="default: <review-dir>.comments.json, next to the review folder")
    ap.add_argument("--idle-timeout", type=float, default=30, help="seconds to wait for a client that sends nothing (default 30)")
    ap.add_argument("--public-host", help="public host name for the share link, for example my-pc.tail1234.ts.net")
    a = ap.parse_args(argv)

    review_dir = Path(a.review_dir).resolve()
    if not review_dir.is_dir():
        sys.exit(f"--review-dir is not a folder: {a.review_dir}")
    router = Router(a.route)
    session = Session(a.session_config, router) if a.session_config else None  # fails fast on missing env vars
    comments = Path(a.comments_file).resolve() if a.comments_file else review_dir.parent / (review_dir.name + ".comments.json")
    token = os.environ.get("REVIEW_TOKEN") or secrets.token_urlsafe(24)
    if not re.fullmatch(r"[A-Za-z0-9_.~-]{16,200}", token):
        sys.exit("REVIEW_TOKEN must have 16 to 200 characters from A-Z a-z 0-9 _ . ~ -")
    host = None
    if a.public_host:
        host = re.sub(r"^https?://", "", a.public_host).rstrip("/")
        if not re.fullmatch(r"[A-Za-z0-9.-]+(:\d+)?", host):
            sys.exit("--public-host must be a host name")

    Handler.timeout = a.idle_timeout
    srv = Server(("127.0.0.1", a.port), Handler)
    srv.token, srv.router, srv.session, srv.review_dir, srv.comments_file = token, router, session, review_dir, comments
    srv.cookie_value = hmac.new(token.encode(), b"review-session-v1", hashlib.sha256).hexdigest()
    srv.proto = "https" if host else "http"
    srv.store = Store(comments)
    link = f"https://{host}{PREFIX}/?t={token}" if host else f"http://127.0.0.1:{srv.server_address[1]}{PREFIX}/?t={token}"
    print(f"review-proxy: listening on 127.0.0.1:{srv.server_address[1]}, comments in {comments}", file=sys.stderr)
    print(link, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
