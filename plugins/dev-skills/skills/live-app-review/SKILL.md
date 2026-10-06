---
name: live-app-review
tags: ['skill']
description: 'Reviews a RUNNING local web app with outside stakeholders. A token-gated reverse proxy serves the real app and a wrapper page with a comment layer. The human exposes the proxy with Tailscale Funnel. Comments pin to real elements. Optional auto-login. Triggers on: "review a running app", "share my local app for feedback", "expose localhost for review", "review proxy", "tailscale funnel review link", "comments on the real app", "client reviews my dev build". For a static mockup on Cloudflare, use mockup-review instead.'
---

# Live App Review

Let a reviewer use your real app and pin comments on real elements.
The app runs on your machine. `review-proxy.py` sits in front of it. Tailscale Funnel exposes the proxy.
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

| Path | Purpose |
|---|---|
| `assets/template/review-frame.html` | Wrapper page. Full-window iframe, the comment layer in frame mode, optional auto-login bootstrap. The layer is built from `mockup-review/assets/layer/layer.html` |
| `scripts/review-proxy.py` | Token-gated reverse proxy. It also serves the wrapper and the comments API. Python 3 standard library only |
| `scripts/test_live_app.py` | Headless test of the proxy, frame mode, auto-login, and the layer drift check |

The comment layer has ONE canonical copy: `../mockup-review/assets/layer/layer.html`. Do not edit the layer inside the wrapper.
To upgrade the layer, run `python3 SKILL/../mockup-review/scripts/inject.py SKILL/assets/template/review-frame.html`.
In the commands below, `SKILL` means the folder that holds this `SKILL.md`.

## Workflow

The reviewer opens one link with a token. The page shows the app inside an iframe and the reviewer pins comments on real elements.

```text
reviewer ──► Funnel (HTTPS) ──► review-proxy.py 127.0.0.1:8787 ──┬─ /__review/  wrapper page + comments API
                                  token gate, cookie              ├─ /api   ──► API server
                                                                  └─ /      ──► app server
```

### 1. Run it

1. Start the app stack. Use a production build, not a dev server. A dev server checks Host and Origin, pushes hot reload over WebSocket, and can expose source maps and debug pages. A production build also loads faster through a tunnel.
2. Make the app call its API with relative URLs, for example `/api/...`. The iframe and the wrapper must share one origin. An app that calls `https://other-host/...` breaks.
3. Seed the app with fictional data. Create a reviewer account with the lowest rights that the review needs.
4. Write the wrapper: `mkdir -p review && cp SKILL/assets/template/review-frame.html review/index.html`.
5. Edit the `cmt-config` block in `review/index.html`.
   1. Set `project`, `title`, `version`, and `reviewNote`.
   2. Keep `apiBase` as `/__review/api/comments`.
   3. List the screens in `frame.screens`. Each entry has `id`, `title`, and `src` (a path in the app). Each entry becomes a tab and a start URL.
6. Optional auto-login. Write `session.json` with variable names only:

   ```json
   {
     "login": { "route": "/api", "method": "POST", "path": "/api/v1/auth/token", "encoding": "form",
                "fields": { "username": "$REVIEW_LOGIN_USER", "password": "$REVIEW_LOGIN_PASS" } },
     "tokenField": "access_token",
     "store": [ { "type": "localStorage", "key": "<the key your app reads>", "value": "{token}" } ]
   }
   ```

   1. `route` picks the upstream. `path` is sent to that upstream as written, with no prefix removed.
   2. `encoding` is `form` or `json`. `store.type` is `localStorage`, `sessionStorage`, or `cookie`.
   3. Every value in `login.fields` must be a `$VARIABLE` name. The proxy stops at start-up when a value is literal or a variable is missing. It prints the field names only. Put a fixed value such as `grant_type` in a variable too.
   4. The proxy renews the login when the app token expires. The wrapper asks again every 4 minutes and when the window gets focus.
7. Run the proxy. Set the credentials in the shell, not in a file:

   ```bash
   REVIEW_LOGIN_USER=<reviewer account> REVIEW_LOGIN_PASS=<its password> \
   python3 SKILL/scripts/review-proxy.py --port 8787 --review-dir review \
     --route /=http://127.0.0.1:3000 --route /api=http://127.0.0.1:8000 \
     --session-config session.json --public-host <your-node>.<tailnet>.ts.net
   ```

   1. The proxy prints one line on stdout: the share link `https://<host>/__review/?t=<token>`. It prints the link once. It never writes the link to a file.
   2. Without `--public-host`, the link is `http://127.0.0.1:<port>/__review/?t=<token>`.
   3. To keep the link out of log files, run the proxy in a terminal that the human can read. Or set `REVIEW_TOKEN` yourself (16 to 200 characters from `A-Z a-z 0-9 _ . ~ -`) and send stdout to `/dev/null`.
   4. Use a new token for each review. A new token makes every old link and cookie invalid.
8. Test on the machine: open the local link. Check the login, the tabs, and one comment. Reload. Confirm the pin returns.
9. Get the human to approve the exposure. Then ask the human to run these commands. Do not run them yourself:

   ```bash
   tailscale serve --bg --https=443 http://127.0.0.1:8787     # optional: tailnet only, to test from another device first
   tailscale funnel --bg --https=443 http://127.0.0.1:8787    # public on the internet
   tailscale funnel status
   ```

   1. Run `tailscale serve --help` and `tailscale funnel --help` first. The syntax changes between versions. Version 1.102.3 takes the target on the `funnel` command. Older versions used `tailscale funnel 443 on`.
   2. Funnel needs HTTPS certificates and the `funnel` node attribute in the tailnet policy. Funnel allows ports 443, 8443, and 10000.
   3. `tailscale funnel status` shows the public host name. Use it for `--public-host`.
10. Verify from outside the tailnet, for example from a phone on mobile data.
    1. `https://<host>/` without the token must answer 403.
    2. The share link must open the app in the wrapper.
11. Send the link. Tell the reviewer to press `C` for Comment mode and to click any element.
12. Collect comments. Open the wrapper and use Copy as Markdown or Download JSON. The proxy also stores comments in `review.comments.json`, next to the `review` folder.
13. Tear down:
    1. Stop the proxy with Ctrl+C.
    2. `tailscale funnel reset`
    3. `tailscale serve reset`
    4. Stop the app stack. Delete `session.json` and the reviewer account.
    5. Keep or delete `review.comments.json` after you pull the comments.

### 2. How frame mode works

1. The layer runs in the wrapper page. It reads and draws inside the same-origin iframe.
2. Hover outlines, click blocking, and the CSS path of an anchor use the iframe document.
3. Pins sit in the wrapper. The layer draws them again on iframe scroll, resize, load, and DOM changes (debounced).
4. The screen id is `path:` plus the iframe pathname, for example `path:/orders`. A hash route that starts with `#/` is part of it, for example `path:/app#/orders`. The poll reads it every 500 ms. It follows full loads and client-side history changes.
5. A tab loads its `src` in the iframe. The tab marks itself selected when the pathname matches its `src`. The `id` in `frame.screens` only picks the first tab (`#screen=<id>`).
6. When the iframe is on another origin, the browser blocks access to its document. A banner says so. Pins cannot attach. The Page comment button still works.
7. The proxy answers `/__review/session` for auto-login. The wrapper writes the values into its storage, then loads the iframe. The iframe shares that storage.

### 3. Proxy rules

1. Every request needs the `review_session` cookie. A request with `?t=<token>` sets the cookie and redirects to the same URL without `t`. Other requests get 403 and never reach the app.
2. The cookie is an HMAC of the token. It is HttpOnly, Secure, SameSite Lax, and lasts 7 days.
3. The proxy adds `Referrer-Policy: no-referrer` and `X-Robots-Tag: noindex` to every response.
4. The proxy sends traffic only to the `--route` upstreams. It refuses absolute-URL request lines and `CONNECT`.
5. The proxy rewrites `X-Frame-Options: DENY` to `SAMEORIGIN`. It changes no other header value. An app with a CSP `frame-ancestors` rule that blocks the proxy origin needs a change in the review build.
6. The proxy tunnels WebSocket upgrades after the token check.
7. The proxy does not log request lines, cookies, tokens, or credentials.
8. The proxy closes a connection that sends nothing for 30 seconds, also before the token check. Change this with `--idle-timeout`.

## Comment layer reference

| Action | How |
|---|---|
| Toggle Browse and Comment mode | `C` |
| Close popover, then panel | `Esc` |
| Previous or next comment | `[` and `]` |
| Open a given tab | Add `#screen=<id>` to the link |
| Filter, version, export, import | Panel button "Comments (n)" |
| Comment on the whole page | Bar button "Page comment" |

The layer sets `window.cmt` with `exportMarkdown()`, `exportJSON()`, `importJSON(obj)`, `mode()`, and `screen()`.
`mode()` returns `shared` when the comments API (`apiBase`) answers, and `local` otherwise.
Pin numbers are stable. The proxy sets the number `n` when it stores a comment. Numbers count per screen and per version. A number is never used twice, so a delete leaves a gap.

## Rules

1. Use sample data only. Seed the app with fictional data. Put no real client names, people, emails, or credentials in the app.
2. Treat the review link as a password. Whoever holds the link gets the rights of the auto-login account. Use a reviewer account with minimal rights.
3. Never write the proxy token into the repo, a doc, or a commit.
4. Do not run `tailscale serve` or `tailscale funnel` yourself. The human approves and runs them.
5. Never write login credentials into a file. Pass them as environment variables at run time.
6. The auto-login token goes into the reviewer's browser storage (`localStorage`, `sessionStorage`, or a cookie that scripts can read). It stays there until the reviewer clears it. Script in the app and anyone who holds the link can read it through `/__review/session`. Use a short-lived token and a reviewer account with minimal rights.
7. Use a new token for each review. Tear down after the review.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Proxy link shows a 403 page | The link has no valid `?t=`, or the proxy runs with a new token. Send the current link |
| Banner "This app runs on another origin" | The iframe `src` is on another host. Serve the app through the proxy and use paths in `frame.screens` |
| The iframe is blank or says it refused to connect | The app sends a framing rule that blocks the proxy origin (for example `X-Frame-Options: ALLOW-FROM`, or a CSP `frame-ancestors` list). The proxy only turns `DENY` into `SAMEORIGIN`. Remove the rule in the app for the review build |
| The app shows its login page inside the iframe | The `store` key in `session.json` does not match the key the app reads. Check the app code |
| Hot reload or WebSocket fails | The proxy tunnels WebSocket upgrades, but a dev server often rejects the proxy Host or Origin. Use a production build |
| Pins vanish after a deploy of the app | The element path changed. Give stable elements an `id`. Raise `version` in `cmt-config` |
| Status says "Not saved" | Browser storage is blocked, for example in a private window. Use Copy as Markdown before you leave |
| A new comment appears late | The page polls every 20 seconds and on window focus |

## Known limits

1. The proxy stores comments in one JSON file with one lock. The cap is 500 comments and 100 replies per comment.
2. Author names are typed text. Edit and delete rules stop mistakes. They do not stop a determined user.
3. Frame mode needs one origin. The app must call its API with relative URLs.
4. Pins attach by CSS path. Lists that the app builds again on each render can lose their pins. Give stable elements an `id`.
5. A screen id is `path:` plus the pathname and a `#/` hash route, cut to 64 characters. Query strings and other hashes do not change the screen. Two paths that share their first 59 characters share one screen.
6. The proxy talks to upstreams over plain HTTP on the same machine. It does not support `https://` upstreams.
7. The proxy keeps the browser `Origin` header. An API that checks `Origin` against its own host can reject calls.
8. The proxy uses the default `Host` of the upstream. Sites that need a custom `Host` need a change in `review-proxy.py`.
9. A new pin shows a number from the browser until the next sync. The proxy then sets the final number. If two reviewers comment on the same screen and version within one sync (20 seconds), or one reviewer is offline, a pin can get a different number at the sync. After that sync the number does not change.
10. The proxy has no cap on open connections. It only closes silent ones after the idle timeout.
