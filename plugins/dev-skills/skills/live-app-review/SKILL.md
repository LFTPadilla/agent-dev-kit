---
name: live-app-review
tags: ['skill']
description: 'Reviews a RUNNING local web app with outside stakeholders. One review.json describes the apps, mocks, read-only rules, expiry, and demo reset. review.py starts the apps and a token-gated proxy, detached from the agent shell, and turns Tailscale Funnel on and off. Comments pin to real elements. Triggers on: "review a running app", "share my local app for feedback", "expose localhost for review", "review proxy", "tailscale funnel review link", "comments on the real app", "client reviews my dev build", "review.json", "review.py up". For a static mockup on Cloudflare, use mockup-review instead.'
---

# Live App Review

Let a reviewer use your real app and pin comments on real elements.
The app runs on your machine. `review-proxy.py` sits in front of it. Tailscale Funnel exposes the proxy.
`review.py` starts and stops all of it from one `review.json`.
See also: `mockup-review` builds a static single-file mockup and hosts it on Cloudflare Workers.

## When to use

1. A reviewer must see real screens, a real API, or a real login.
2. The reviewer is outside your org, so a claude.ai artifact cannot reach them.
3. You want comments pinned to real elements of the running app.

Do not use it when:

1. A static mockup is enough. Use `mockup-review`. It needs no running stack.
2. You cannot run a production build of the app, or the app calls absolute URLs on other hosts.
3. The human does not approve public exposure of the app. Funnel is public on the internet.

## What the skill ships

In this file, `SKILL` means the folder that holds this `SKILL.md`.

| Path | Purpose |
|---|---|
| `scripts/review.py` | The command line. `up`, `down`, `status`, `logs`, `preflight`, `verify`, `link`. Python 3 standard library only |
| `scripts/review-proxy.py` | Token-gated reverse proxy. It serves the wrapper, the comments API, mocks, read-only rules, reset, and the expiry page |
| `scripts/review_verify.py` | Helper for `review.py verify`. It drives headless Chromium |
| `assets/template/review-frame.html` | Wrapper page. The proxy renders it from `review.json`. The comment layer in it is built from `mockup-review/assets/layer/layer.html` |
| `tests/fixtures/` | A fixture app, a reset command, a fake `tailscale`, and a complete example `review.json` |
| `scripts/test_*.py` | Tests. `test_e2e.py` runs the whole stack |

The comment layer has ONE canonical copy: `../mockup-review/assets/layer/layer.html`. Do not edit the layer inside the wrapper.
To upgrade it, run `python3 SKILL/../mockup-review/scripts/inject.py SKILL/assets/template/review-frame.html`.

## Workflow

```text
reviewer ──► Funnel (HTTPS) ──► review-proxy.py 127.0.0.1:8787 ──┬─ /__review/  wrapper, comments, meta, reset
                                  expiry, token gate, cookie      ├─ mocks      answered by the proxy
                                  mocks, read-only                ├─ /api   ──► API app
                                                                  └─ /      ──► web app
review.py up ──► starts the apps, the proxy, Funnel, and a watchdog. Each one runs in its own session.
```

### 1. Prepare the app

1. Use a production build, not a dev server. A dev server checks Host and Origin, pushes hot reload over WebSocket, and can expose debug pages.
2. Make the app call its API with relative URLs, for example `/api/...`. The iframe and the wrapper must share one origin.
3. Seed the app with fictional data. Create a reviewer account with the lowest rights that the review needs.
4. Write one `review.json` in a review folder. The next section shows an example. The folder is the folder that holds `review.json`.

### 2. Write review.json

Relative paths in `review.json` resolve against the review folder. `review.py` rejects unknown keys with exit code 2.

```json
{
  "project": "demo-shop",
  "title": "Demo shop review",
  "reviewVersion": "v1",
  "reviewNote": "Sample data only. Do not enter real personal data.",
  "publicHost": null,
  "funnel": { "enabled": false, "port": 443 },
  "proxy": { "port": 8787, "envFile": ".review.env" },
  "apps": [
    { "name": "api", "port": 8000, "command": ["python3", "serve_api.py", "--port", "{port}"],
      "envFile": ".review.env", "health": { "url": "http://127.0.0.1:{port}/health", "timeoutSeconds": 60 } },
    { "name": "web", "port": 3000, "command": ["npm", "run", "start", "--", "--port", "{port}"] }
  ],
  "routes": { "/": "web", "/api": "api" },
  "session": {
    "login": { "route": "/api", "method": "POST", "path": "/api/login", "encoding": "json",
               "fields": { "username": "$REVIEW_LOGIN_USER", "password": "$REVIEW_LOGIN_PASS" } },
    "tokenField": "access_token",
    "store": [ { "type": "localStorage", "key": "app_token", "value": "{token}" } ]
  },
  "readOnly": true,
  "allowWrite": [ { "method": "POST", "path": "/api/orders" } ],
  "mocks": [
    { "method": "GET", "path": "/api/reports/{id}", "by": "id",
      "table": { "1": { "json": { "id": 1, "title": "Sample report" } } },
      "status": 404, "json": { "detail": "no such report" } }
  ],
  "ttl": "7d",
  "appVersion": { "command": ["git", "rev-parse", "--short", "HEAD"] },
  "reset": { "command": ["python3", "reset_demo_data.py"], "timeoutSeconds": 120 },
  "frame": {
    "screens": [
      { "id": "home", "title": "Home", "src": "/", "note": "Start here. Press C to comment." },
      { "id": "orders", "title": "Orders", "src": "/orders", "highlight": "#order-1" }
    ]
  }
}
```

The file `tests/fixtures/review.json` is the full reference. It uses every key except `expiresAt`, because `expiresAt` and `ttl` exclude each other.

| Key | Meaning |
|---|---|
| `project`, `title`, `reviewVersion`, `reviewNote` | Names that the wrapper shows. `reviewVersion` is the review round, not the app version |
| `publicHost` | Public host name. When `null` and Funnel is on, `review.py` reads it from `tailscale status --json` |
| `funnel` | `enabled`, `port` (443, 8443, or 10000), and `mode`. `up --funnel` and `up --no-funnel` override `enabled`. `mode` is `managed` (default) or `external`. See "External Funnel" |
| `proxy` | `port`, `idleTimeout`, `upstreamTimeoutSeconds`, `commentsFile`, `envFile`. The proxy binds `127.0.0.1` only |
| `apps` | One item per app. An item without `command` is external. `review.py` does not start or stop it. The names `proxy`, `watchdog`, and `funnel` are reserved |
| `routes` | Path prefix to an app name or to `http://127.0.0.1:<port>`. The key `/` is required |
| `session` | Auto-login. Every login field is a `$VARIABLE` name (see "Keep credentials in a 0600 env file") |
| `readOnly`, `allowWrite` | Write rules. See "Read-only" |
| `mocks`, `mocksFile` | Answers that the proxy gives itself. See "Mocks" |
| `expiresAt` or `ttl` | End of the review. Set one, not both |
| `appVersion` | A string, or `{"command": [...]}` that prints the version. Shown on comments |
| `reset` | Command that puts the demo data back. See "Reset" |
| `frame.screens` | Tabs. Each has `id`, `title`, `src`, and optional `note` and `highlight` |

In an `argv` list and in an app `env` value, the text `{port}` becomes the app port.
No command runs through a shell.

### 3. Keep credentials in a 0600 env file

1. Write `KEY=VALUE` lines in an env file, for example `.review.env`. Use no quotes and no `$` expansion.
2. Run `chmod 600 .review.env`. `review.py` refuses a file that is not yours, or that has a group or world permission bit. It exits with code 3.
3. Name the file in `proxy.envFile` (the login values for `session`) and in `apps[].envFile` (what an app reads).
4. Every value in `session.login.fields` must be a `$VARIABLE` name. A literal value is a security refusal.
5. `apps[].env` is for non-secret values only. A key that looks like a secret (pass, secret, token, key, credential, auth) is a security refusal.
6. Keep the env file out of git.
7. The proxy never serves a file that `proxy.envFile` or `apps[].envFile` names. Use a leading dot in the name (`.review.env`) anyway.
8. A command is public in `ps`. Put no secret in `command`, `reset.command`, or `appVersion.command`. `review.py` warns about an argument like `--password=...`.
9. The reset and `appVersion` commands do not inherit the `$VARIABLE` values of `session.login.fields`.

### 4. Run it

All commands take `-C <review folder>`. Without it, they use the current folder.

| Command | What it does |
|---|---|
| `review.py preflight [--funnel]` | Checks the config, env files, ports, and the Tailscale setup. Each failed check prints its fix |
| `review.py up [--funnel \| --no-funnel]` | Runs preflight, starts the apps in order, the proxy, Funnel, and a watchdog when an expiry is set. Prints the status table and the share link once |
| `review.py status [--json]` | Shows each component, its state, and the time left. Exit code 1 when one is not healthy |
| `review.py logs [NAME] [-n N] [-f]` | Shows the log of `proxy`, `watchdog`, or an app. Without NAME it shows all |
| `review.py verify [--local]` | Opens the link like a reviewer. It checks the gate, the cookie, and the headers. Then it loads each tab in headless Chromium and saves one PNG per tab |
| `review.py link` | Prints the share link again |
| `review.py down` | Turns Funnel off, stops the watchdog, the proxy, and the managed apps. It is safe to run twice |

1. Run `review.py preflight --funnel`. Fix every FAIL.
2. Run `review.py up` without Funnel. Open the local link. Check the login, the tabs, and one comment.
3. Get the human to approve the public exposure. Funnel is public on the internet. Never run `up --funnel` without that approval.
4. Run `review.py up --funnel`. The command runs `tailscale funnel --bg`. It never runs `sudo`. It never runs `tailscale serve` and never `funnel reset`.
5. Run `review.py verify`. It resolves the host with DNS over HTTPS, connects to the public IP, and renders each tab.
6. Send the link. Tell the reviewer to press `C` for Comment mode and to click any element.
7. Collect comments. Open the wrapper and use Copy as Markdown or Download JSON. The proxy also stores them in `.review/comments.json`.
8. Run `review.py down`. Delete the reviewer account and the env file.

Exit codes: 0 success, 1 a check failed, 2 usage or invalid config, 3 security refusal, 4 an app or the proxy did not become healthy, 5 a Tailscale command failed, 6 nothing is running.

`review.py` starts every component with `start_new_session`. Each component leads its own session, so it survives the agent shell.
Runtime files live in `<review>/.review/`. The folder has mode 0700 and a `.gitignore` with `*`.

`up` also does these things:

1. Preflight runs the proxy in check mode (`review-proxy.py --config review.json --check`). It finds every config error that the proxy would find, before an app starts.
2. `up` marks the state complete only when every component runs. A state without that mark is stale (an `up` that was killed). The next `up` stops what is left and starts again. SIGTERM and SIGHUP roll back like Ctrl-C.
3. `up --funnel` or `up --no-funnel` on a review that runs with the other Funnel setting exits 1. Run `down` first.
4. When `tailscale funnel off` fails, `down` exits 5 and keeps `state.json` with the Funnel flag and no components. Fix Tailscale and run `down` again. A new `up` refuses to start until Funnel is off.
5. `up` checks `REVIEW_TOKEN` before it starts anything. A bad value exits 2.
6. `down` also stops the children of an app whose leader process died first.

### 5. The share link and the token

1. `review.py up` prints the share link once. The link holds the token that the proxy really uses. No file holds the token. The proxy keeps it in its environment. On Linux, `link` and `verify` read it from there. On other systems set `REVIEW_TOKEN`. `REVIEW_TOKEN` wins when it is set.
2. No log, `state.json`, or message holds the token.
3. Treat the link as a password. Whoever holds it gets the rights of the auto-login account.
4. When `REVIEW_TOKEN` is set, `up` uses it. The token must have 16 to 200 characters from `A-Z a-z 0-9 _ . ~ -`. A bad value exits 2 before anything starts. Use this to move a review and keep the links that you already sent. The cookie is an HMAC of the token, so the same token also keeps old cookies valid.
5. When `REVIEW_TOKEN` is not set, every `up` makes a new token. A new token makes every old link and cookie invalid.
6. Pass `REVIEW_TOKEN` in the environment of the command only. Do not write it into a file, the repo, or `review.json`.

### External Funnel

Use this when something else runs Funnel for you, for example a Funnel that was set up before you used `review.py`.

1. Set `"funnel": { "mode": "external", "port": 443 }` and `publicHost` in `review.json`. `port` is the port that Funnel serves. `enabled` has no effect.
2. `up` never runs `tailscale funnel --bg`. It starts the proxy with the public host and prints the public link. `--funnel` and `--no-funnel` exit 2.
3. `preflight` checks only the public host. It does not check the Tailscale login, operator, or node rights.
4. `verify` runs the public checks. `status` shows `external` in the funnel row.
5. At the expiry time and on `down`, `review.py` runs `tailscale funnel --https=<port> off`. A failed `up` does not run it.
6. When that command fails, `review.py` never says that Funnel is off. For a permission failure (for example `Access denied`), it prints and logs `Run: sudo tailscale funnel --https=443 off`. It exits 5 and keeps a marker in `state.json`. `status` then shows `external (still public)`, prints `Funnel still public, run: sudo tailscale funnel --https=443 off`, and exits 1.
7. Run the `sudo` line yourself. Then run `review.py down`. `review.py` never runs `sudo`.

## Features

### Mocks

A mock is an answer that the proxy gives itself. The app is not called. A mock beats routes and the read-only check.

1. A rule has `method` (default `GET`, or `*`), `path`, and `json` or `table`. It can have `status` (default 200).
2. A `path` segment `{name}` matches exactly one segment. It never matches `.`, `..`, or a value with a slash, also when the value is percent-encoded. Other segments are literal.
3. With `by` and `table`, the value of the named segment picks an entry. A miss gives the rule's own `status` and `json`.
4. The most specific rule wins: more literal segments, then more literal characters, then an exact method, then the earlier rule.
5. `mocksFile` names a JSON file with a rule array. The proxy reads no file named `mocks.json` on its own. Inline rules come first.
6. A mock never matches a path under `/__review`.

### Read-only

1. `readOnly` defaults to `true` with `review.json`. The proxy answers POST, PUT, PATCH, and DELETE to an app with 403 and the header `X-Review-Read-Only: 1`.
2. `allowWrite` lists `{method, path}` pairs that pass. The path uses the same pattern syntax as mocks.
3. The auto-login call and the `/__review/` routes are never blocked. GET, HEAD, OPTIONS, and WebSocket upgrades are never blocked.
4. The layer shows a toast in the wrapper when a request gets that 403: `Read-only review: this change was not sent to the app.`
5. A request with the header `X-HTTP-Method-Override`, `X-HTTP-Method`, or `X-Method-Override`, or with a `_method` query parameter, gets the same 403. The proxy never forwards those headers.
6. The proxy checks the HTTP method only. It cannot check a message inside a WebSocket. Do not enable writes over WebSocket in the app for a review.
7. Set `"readOnly": false` only when the app holds sample data and the reviewers must write.

### Expiry

1. Set `ttl` (for example `7d` or `36h`) or `expiresAt` (ISO 8601). `ttl` counts from the moment of `review.py up`.
2. After that time, the proxy answers every request with 410 and the page "This review has ended".
3. A watchdog runs the `down` logic at the expiry time. It stops the proxy and turns Funnel off. With an external Funnel it tries to turn it off too (see "External Funnel"). A reviewer then sees a connection error, not the 410 page. The 410 page shows only when the watchdog is late or has failed. This is by design: the review must end at the expiry time.
4. When `tailscale funnel off` fails, the watchdog tries again 6 times, 5 seconds apart. It keeps `state.json` with the Funnel flag. Run `review.py down` to finish the job.
5. `status` shows the time left.

### Paused page

When an app refuses a connection or times out before it sends headers, the proxy answers 503 with `Retry-After: 30`.
A browser gets the page "Review paused, try again later". Other clients get JSON `{"detail":"review paused","retryAfterSeconds":30}`.

### App version on comments

1. `GET /__review/meta` answers `version`, `expiresAt`, `readOnly`, and `resetEnabled`.
2. A new comment stores the app version.
3. A comment from an older version is stale. Its pin has a dashed ring, and a tag "from <version>" shows.
4. A stale comment has two buttons. "Still an issue" adds a reply. "Resolved in <version>" adds a reply and resolves the comment.

### Per-tab notes and highlights

1. `note` shows as plain text under the tab bar when that tab is active.
2. `highlight` is a CSS selector. The layer outlines each match in the iframe. The Highlights button turns it on and off, and the layer remembers the choice.

### Reset

1. Set `reset.command` (an argv list). The wrapper then shows a "Reset demo data" button.
2. The button asks first. The command runs once for the whole proxy, at most once every 30 seconds.
3. **Reset is visible to every reviewer.** It puts the shared app data back to its start state. Comments stay. Tell all reviewers before you use it.
4. The command runs without a shell, with the proxy environment minus `REVIEW_TOKEN` and the `$VARIABLE` values of `session.login.fields`. Its output goes to `.review/reset.log`.
5. Request data never reaches the command.

### Viewport selector

The toolbar has Desktop, Tablet (834 by 1112), and Mobile (390 by 844) buttons. The iframe resizes and pins move with their elements. The layer remembers the choice.

## How frame mode works

1. The layer runs in the wrapper page. It reads and draws inside the same-origin iframe.
2. Pins sit in the wrapper. The layer draws them again on iframe scroll, resize, load, and DOM changes.
3. The screen id is `path:` plus the iframe pathname. A hash route that starts with `#/` is part of it.
4. A tab loads its `src`. The `id` only picks the first tab (`#screen=<id>`).
5. When the iframe is on another origin, the browser blocks access. A banner says so. The Page comment button still works.
6. The proxy answers `/__review/session` for auto-login. The wrapper writes the values into its storage, then loads the iframe.

## Proxy rules

1. The proxy checks the expiry first. Then it checks the cookie. Every request needs the `review_session` cookie. A request with `?t=<token>` sets the cookie and redirects to the same URL without `t`. Other requests get 403.
2. The cookie is an HMAC of the token. It is HttpOnly, Secure, SameSite Lax, and lasts 7 days.
3. The proxy adds `Referrer-Policy: no-referrer` and `X-Robots-Tag: noindex` to every response.
4. The proxy sends traffic only to the `routes` upstreams. It refuses absolute-URL request lines and `CONNECT`.
5. The proxy rewrites `X-Frame-Options: DENY` to `SAMEORIGIN`. It changes no other header value.
6. The proxy tunnels a WebSocket upgrade after the token check, and only when the app answers HTTP 101. Any other answer is a normal response and closes the connection. An open tunnel closes at the expiry time.
7. The proxy does not log request lines, cookies, tokens, or credentials.
8. The proxy closes a connection that sends nothing for 30 seconds. Change this with `proxy.idleTimeout`.

## Manual mode (no review.json)

`review-proxy.py` still works alone with the older flags: `--review-dir`, `--route`, `--session-config`, `--public-host`, `--comments-file`, `--port`, `--idle-timeout`.
Without `--config`, read-only is off, and there are no mocks, no expiry, and no reset.
Use `review-proxy.py --help` for the full list. You then start the apps and run Funnel yourself.

## Comment layer reference

| Action | How |
|---|---|
| Toggle Browse and Comment mode | `C` |
| Close popover, then panel | `Esc` |
| Previous or next comment | `[` and `]` |
| Open a given tab | Add `#screen=<id>` to the link |
| Filter, version, export, import | Panel button "Comments (n)" |
| Comment on the whole page | Bar button "Page comment" |

The layer sets `window.cmt` with `exportMarkdown()`, `exportJSON()`, `importJSON(obj)`, `mode()`, `screen()`, `meta()`, and `viewport()`.
`mode()` returns `shared` when the comments API answers, and `local` otherwise.
Pin numbers are stable. The proxy sets the number when it stores a comment. A number is never used twice.

## Rules

1. Use sample data only. Put no real client names, people, emails, or credentials in the app.
2. Keep `readOnly` on, unless the review needs writes. Add only the needed pairs to `allowWrite`.
3. Set an expiry (`ttl` or `expiresAt`) for every review that uses Funnel.
4. Get the human to approve before `up --funnel`. Funnel is public on the internet.
5. Credentials go only in an env file with mode 0600, or in the shell environment. Never write them in `review.json`.
6. Never write the token into the repo, a doc, or a commit.
7. Tell every reviewer before you press Reset. It changes the data for all of them.
8. The auto-login token goes into the reviewer's browser storage. Use a short-lived token and a reviewer account with minimal rights.
9. Run `review.py down` after the review. Delete the reviewer account.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `up` exits 5 and prints `Run once: sudo tailscale set --operator=$USER` | Your user is not the Tailscale operator. Run that line once yourself. Then run `review.py up` again. `review.py` never runs `sudo` |
| `preflight` says `Funnel is off for this node` | Turn on HTTPS and add the `funnel` node attribute in the tailnet policy |
| `preflight` says `port <n> is in use` | Stop that process or change `proxy.port` or the app `port`. If an old review holds the port, run `review.py down` |
| Apps or proxy die after some time, for example under memory pressure | A process that belongs to the agent shell is killed with it. Use `review.py up`. It starts each component in its own session. Check with `review.py status`, and restart with `up` |
| `status` says `stale: run review.py down` | The processes died and the state file is left. Run `review.py down`, then `up` |
| `up` exits 4 | An app or the proxy was not healthy. `review.py` prints the last log lines. Run `review.py logs <name>` |
| `up` exits 3 | An env file has group or world permissions, or a secret is in `review.json`. Run `chmod 600 <file>`. Move the value to the env file |
| `up` exits 2 | `review.json` is invalid. The message names the key |
| Reviewer sees "This review has ended" | The expiry time passed and the proxy still runs (the watchdog is late or failed). Run `down`, set a new `ttl`, and run `up` again for a new link |
| Reviewer sees a connection error after the expiry time | The watchdog stopped the proxy and turned Funnel off. This is expected. Set a new `ttl` and run `up` again for a new link |
| `down` exits 5 and says `Funnel may still be on` | `tailscale funnel off` failed. Run `tailscale funnel status`, fix the cause, and run `review.py down` again |
| `down` exits 5 and says `Funnel is still public. Run: sudo tailscale funnel --https=443 off` | The review uses an external Funnel and you have no permission to turn it off. Run the `sudo` line, then run `review.py down` |
| `up` exits 2 and says `REVIEW_TOKEN must have 16 to 200 characters` | The token format is wrong. Use a token from `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`, or unset `REVIEW_TOKEN` |
| Reviewer sees "Review paused" | An app is down. Run `review.py status` and `review.py logs <name>` |
| No read-only toast, but the write fails | The app saved `window.fetch` before the layer wrapped it. The 403 still reaches the app. Check the app's error message |
| Banner "This app runs on another origin" | The iframe `src` is on another host. Use paths in `frame.screens` |
| The iframe is blank or says it refused to connect | The app sends `X-Frame-Options: ALLOW-FROM` or a CSP `frame-ancestors` list. The proxy only turns `DENY` into `SAMEORIGIN`. Remove the rule in the review build |
| The app shows its login page inside the iframe | The `store` key in `session` does not match the key the app reads |
| Pins vanish after a deploy of the app | The element path changed. Give stable elements an `id`. Raise `reviewVersion` |
| `verify` row says `Chromium not found` | Set `CHROMIUM` to the browser path |

## Known limits

1. The proxy stores comments in one JSON file with one lock. The cap is 500 comments and 100 replies per comment.
2. Author names are typed text. Edit and delete rules stop mistakes. They do not stop a determined user.
3. Frame mode needs one origin. The app must call its API with relative URLs.
4. Pins attach by CSS path. Lists that the app builds again on each render can lose their pins.
5. A screen id is `path:` plus the pathname and a `#/` hash route, cut to 64 characters.
6. The proxy talks to upstreams over plain HTTP on the same machine. It does not support `https://` upstreams.
7. The proxy keeps the browser `Origin` header. An API that checks `Origin` against its own host can reject calls.
8. The proxy uses the default `Host` of the upstream.
9. A new pin shows a number from the browser until the next sync (20 seconds). Then the proxy sets the final number.
10. The proxy has no cap on open connections. It only closes silent ones after the idle timeout.
11. The read-only toast needs the app to call `fetch` or `XMLHttpRequest` after the iframe loads.
12. Public `verify` connects to a real TLS port. Only the DNS step and `verify --local` have automatic tests.

## Tests

Run from the repository root:

```bash
uv run --with playwright python plugins/dev-skills/skills/live-app-review/scripts/test_live_app.py
uv run --with playwright python plugins/dev-skills/skills/live-app-review/scripts/test_layer_frame.py
uv run --with playwright python plugins/dev-skills/skills/live-app-review/scripts/test_e2e.py
python3 plugins/dev-skills/skills/live-app-review/scripts/test_proxy.py
python3 plugins/dev-skills/skills/live-app-review/scripts/test_review_cli.py
```

The tests use a fake `tailscale`. They never touch a real tailnet, Docker, or Cloudflare.
