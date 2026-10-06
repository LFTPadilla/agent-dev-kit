---
name: prototype-review
tags: ['skill']
description: 'Builds a clickable single-file UI prototype with a built-in comment layer, hosts it on Cloudflare Workers, and collects stakeholder feedback from people outside your organization. Also reviews a RUNNING local web app through a token-gated proxy and Tailscale Funnel, with comments pinned to real elements. Use when claude.ai artifacts cannot be shared outside the org. Triggers on: "prototype for a client", "share a mockup for feedback", "clickable prototype with comments", "prototype outside the org", "artifact cannot be shared", "review link for a prototype", "review a running app", "share my local app for feedback".'
---

# Prototype Review

Ship one `index.html` that reviewers can click through and comment on.
The page has a Pastel-like comment layer built in. Cloudflare Workers hosts it.
To review a running app instead of a mockup, use "Review a running app". The same layer then runs on top of the real app.

## When to use

1. A stakeholder in another company must see a UI prototype and give feedback.
2. A claude.ai artifact cannot be shared with that person.
3. You want comments pinned to page elements, not screenshots in an email.

Do not use it when:

1. The reviewer is inside your org. Publish a normal artifact instead.
2. The page needs a real backend, real data, or real logins. Use "Review a running app" for that. The Worker serves a static page only.
3. The prototype must stay private from anyone who holds the link. See "Rules".

## What the skill ships

| Path | Purpose |
|---|---|
| `assets/template/index.html` | Skeleton page with screens area, `cmt-config`, and the comment layer |
| `assets/template/review-frame.html` | Wrapper page for a running app. Full-window iframe, the same layer in frame mode, optional auto-login bootstrap |
| `assets/worker/worker.js` | Worker. It serves the page and the `/api/comments` API on KV |
| `assets/worker/wrangler.jsonc.template` | Worker config. `deploy.sh` renders it |
| `scripts/deploy.sh` | Builds and deploys. Prints the share link. Stops when the login has more than one account and `CLOUDFLARE_ACCOUNT_ID` is not set |
| `scripts/pull-comments.sh` | Prints all comments of a deployed prototype as Markdown |
| `scripts/inject.py` | Upgrades the comment layer inside an existing prototype or wrapper page |
| `scripts/review-proxy.py` | Token-gated reverse proxy for a running app. It also serves the wrapper and the comments API. Python 3 standard library only |
| `scripts/test_layer.py` | Headless test of the layer, the Worker, the proxy, frame mode and the deploy guard |

In the commands below, `SKILL` means the folder that holds this `SKILL.md`.

## Workflow

### 1. Build

1. Copy the template: `mkdir -p prototype && cp SKILL/assets/template/index.html prototype/index.html`.
2. Write the screens between `<!-- proto:begin -->` and `<!-- proto:end -->`.
3. Write one `<section data-screen="id" data-title="Title">` per screen. With two or more screens, the layer adds a tab bar.
4. Give stable elements an `id`. Comments anchor to the nearest `id`, so they survive edits.
5. Edit the `cmt-config` block: `project` (a slug), `title`, `version`, `reviewNote`.
6. Keep the page self-contained. Use inline CSS and JS. Do not load fonts, images, or scripts from other hosts.
7. Do not edit the block between `<!-- cmt:begin -->` and `<!-- cmt:end -->`.

### 2. Test locally

1. Serve the folder: `python3 -m http.server 8000 --directory prototype`.
2. Open `http://localhost:8000/`. The layer runs in local mode. Comments stay in this browser.
3. Click an element. Write a comment. Reload. Confirm the pin returns.
4. Test the layer, the Worker, the proxy, and the deploy guard once: `uv run --with playwright python SKILL/scripts/test_layer.py`.
5. Run the test headless only. It starts `wrangler dev` on a local KV. It does not touch Cloudflare.

### 3. Deploy

1. Ask the human to log in once: `npx wrangler login`. Do not run this command yourself.
2. Deploy: `bash SKILL/scripts/deploy.sh prototype my-review-name`.
3. When the login has more than one Cloudflare account, set `CLOUDFLARE_ACCOUNT_ID` first. Without it, the script stops with exit code 3 and prints the account list. Ask the human which account to use.
4. The script creates the KV namespace if it is missing. It sets the `REVIEW_KEY` secret. It deploys the Worker.
5. The script prints one line on stdout: `https://my-review-name.<subdomain>.workers.dev/?k=<key>`.
6. To choose the key, set `REVIEW_KEY` first. Use 8 to 128 characters from `A-Z a-z 0-9 _ -`.
7. The script uses `npm exec --yes wrangler@latest --`. It needs Node and Python 3.

#### Temporary deploy, claim, and upgrade

1. `--temporary` needs no login. It deploys a static page without KV. Comments stay in each reviewer's browser.
2. Each claim of a temporary deploy creates a new Cloudflare account under the human's login. After a claim, the login has more than one account. Set `CLOUDFLARE_ACCOUNT_ID` from then on.
3. To upgrade a claimed temporary site to shared mode at the same URL, set `CLOUDFLARE_ACCOUNT_ID` to the ID of the claimed account. Deploy with the same worker name. Do not use `--temporary`.
4. Claim with a browser automation tool:
   1. Read the claim URL from the `deploy.log` file named in the script output. Never print it.
   2. Open the claim URL in the human's logged-in browser.
   3. Login is a human step. Wait for the human.
   4. Click Claim only after the human approves.
   5. Do not paste the claim URL into chat, logs, or files you commit.

### 4. Share

1. Send the link to the reviewer. Keep the `?k=` part. It opens the comment API.
2. A link without `?k=` opens the page in local mode. The status says "Saved on this device". A reviewer then thinks the sync failed.
3. The layer shows a yellow notice when the page comes from a Worker, the API answers 401, and the link has no key or a wrong key. The notice has a Dismiss button.
4. Local comments do not move to the shared store by themselves. On the keyless page, use Download JSON. Open the full link. Use Import JSON.
5. Tell the reviewer: press `C` to switch between Browse and Comment mode. Click anything to comment. Press `Esc` to close.
6. The reviewer types a name once. The browser stores it.
7. The page shows "Synced" when the shared API works. It shows "Offline — saved locally" when the network fails.

### 5. Collect

1. Pull everything as Markdown: `bash SKILL/scripts/pull-comments.sh "<link>"`.
2. Paste the Markdown into Slack or Linear. Resolved threads show `[x]`. Replies are indented.
3. A reviewer can also click Copy as Markdown, or Download JSON, and send you the file.
4. Load a reviewer file with Import JSON in the panel. Import merges by comment id.

### 6. Iterate

1. Change the prototype. Raise `version` in `cmt-config` (for example `v2`).
2. Old comments stay. They show "from v1" in the panel, read-only. Their pins hide.
3. Upgrade an old prototype or wrapper to the current layer: `python3 SKILL/scripts/inject.py prototype/index.html`.
4. Deploy again with the same worker name. Set `REVIEW_KEY` to the old key. Otherwise the script makes a new key and old links stop working.
5. Resolved threads and replies stay in KV across deploys.

### 7. Tear down

1. Pull the comments first. Step 5 shows how.
2. Delete the Worker: `npx wrangler delete my-review-name --force`.
3. Delete the KV namespace: `npx wrangler kv namespace delete --namespace-id <id>`. The deploy script prints the exact command.
4. Open the old link. Confirm it no longer loads.

## Review a running app

Use this flow when the reviewer must see the real app: real screens, real API, a real login.
The app runs on your machine. `review-proxy.py` sits in front of it. Tailscale Funnel exposes the proxy.
The reviewer opens one link with a token. The page shows the app inside an iframe and the reviewer pins comments on real elements.

```text
reviewer ──► Funnel (HTTPS) ──► review-proxy.py 127.0.0.1:8787 ──┬─ /__review/  wrapper page + comments API
                                  token gate, cookie              ├─ /api   ──► API server
                                                                  └─ /      ──► app server
```

### Run it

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

### How frame mode works

1. The layer runs in the wrapper page. It reads and draws inside the same-origin iframe.
2. Hover outlines, click blocking, and the CSS path of an anchor use the iframe document.
3. Pins sit in the wrapper. The layer draws them again on iframe scroll, resize, load, and DOM changes (debounced).
4. The screen id is `path:` plus the iframe pathname, for example `path:/orders`. A hash route that starts with `#/` is part of it, for example `path:/app#/orders`. The poll reads it every 500 ms. It follows full loads and client-side history changes.
5. A tab loads its `src` in the iframe. The tab marks itself selected when the pathname matches its `src`. The `id` in `frame.screens` only picks the first tab (`#screen=<id>`).
6. When the iframe is on another origin, the browser blocks access to its document. A banner says so. Pins cannot attach. The Page comment button still works.
7. The proxy answers `/__review/session` for auto-login. The wrapper writes the values into its storage, then loads the iframe. The iframe shares that storage.

### Proxy rules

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
| Open a given screen | Add `#screen=<id>` to the link |
| Filter, version, export, import | Panel button "Comments (n)" |
| Comment on the whole page (frame mode) | Bar button "Page comment" |

The layer sets `window.cmt` with `exportMarkdown()`, `exportJSON()`, `importJSON(obj)`, `mode()`, and `screen()`.
`mode()` returns `shared` when the comments API answers (`./api/comments`, or `apiBase` in frame mode), and `local` otherwise.
Pin numbers are stable. The comment number `n` is set when the comment is created and never changes.
Numbers count per screen and per version. A number is never used twice. The layer, the Worker, and the proxy each remember the highest number used, so a delete leaves a gap, also when it removes the newest comment.
In shared mode the server sets `n` (Worker and proxy). In local mode the browser sets it.
A comment without `n` (from an older layer) gets its number once, in creation order.

## Rules

1. Use sample data only. Put no real client names, people, emails, or credentials in the page.
2. Treat the review link as a password. The `?k=` key opens the comments to read and write.
3. The page itself is public to anyone who knows the URL. Only the comments need the key. Add Cloudflare Access when the page must stay private.
4. Delete the Worker and the KV namespace after the review.
5. Never print the claim URL in chat, logs, or files you commit. Only the human opens it.
6. Never write the review key or the proxy token into the repo, a doc, or a commit.
7. Do not run `wrangler login`. Ask the human.
8. Do not deploy before the human approves the target Cloudflare account.
9. Keep prototype data fictional even when the human gives you real screenshots.
10. A running app behind the proxy is live. Whoever holds the link gets the rights of the auto-login account. Use a reviewer account with minimal rights and seed data.
11. Do not run `tailscale serve` or `tailscale funnel` yourself. The human approves and runs them.
12. Never write login credentials into a file. Pass them as environment variables at run time.
13. The auto-login token goes into the reviewer's browser storage (`localStorage`, `sessionStorage`, or a cookie that scripts can read). It stays there until the reviewer clears it. Script in the app and anyone who holds the link can read it through `/__review/session`. Use a short-lived token and a reviewer account with minimal rights.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Pastel or another proxy cannot load the page | Cloudflare bot checks block proxies on `workers.dev`. Use the built-in layer. Do not use the proxy |
| BrowserSkill cannot upload the local file | The extension needs "Allow access to file URLs". Turn it on in the extension settings |
| `deploy.sh` says Wrangler is not logged in | The human runs `npx wrangler login`, then you run the script again |
| The human cannot log in now | Run `bash SKILL/scripts/deploy.sh prototype my-review-name --temporary`. It runs `wrangler deploy --temporary` |
| After `--temporary`, comments are not shared | The static version has no KV. Each reviewer keeps comments in their own browser. Ask for Download JSON |
| The temporary deploy disappears | The human must open the claim URL within 60 minutes. The URL is in the `deploy.log` file named in the output. Do not print it |
| Panel says "Review key rejected" | The key changed. Send the current link |
| Yellow notice "This link has no review key" | The link has no `?k=`. Comments stay on this device. Send the full link. To move comments: Download JSON, open the full link, Import JSON |
| `deploy.sh` exits with code 3 and lists accounts | The Wrangler login has more than one account. Ask the human which one. Set `CLOUDFLARE_ACCOUNT_ID` and run again |
| Claimed a temporary site and now deploys go to the wrong account | The claim made a new account. Set `CLOUDFLARE_ACCOUNT_ID` to that account and deploy with the same worker name |
| Proxy link shows a 403 page | The link has no valid `?t=`, or the proxy runs with a new token. Send the current link |
| Banner "This app runs on another origin" | The iframe `src` is on another host. Serve the app through the proxy and use paths in `frame.screens` |
| The iframe is blank or says it refused to connect | The app sends a framing rule that blocks the proxy origin (for example `X-Frame-Options: ALLOW-FROM`, or a CSP `frame-ancestors` list). The proxy only turns `DENY` into `SAMEORIGIN`. Remove the rule in the app for the review build |
| The app shows its login page inside the iframe | The `store` key in `session.json` does not match the key the app reads. Check the app code |
| Hot reload or WebSocket fails | The proxy tunnels WebSocket upgrades, but a dev server often rejects the proxy Host or Origin. Use a production build |
| Pins vanish after a deploy of the app | The element path changed. Give stable elements an `id`. Raise `version` in `cmt-config` |
| Status says "Not saved" | Browser storage is blocked, for example in a private window. Use Copy as Markdown before you leave |
| A new comment appears late | The page polls every 20 seconds and on window focus. KV can also serve reads up to 60 seconds old |
| Old prototype has no comment markers | Add `<!-- cmt:begin -->` and `<!-- cmt:end -->` around the old layer, then run `inject.py` |

## Known limits

1. One KV key per project holds all comments. The cap is 500 comments and 100 replies per comment. The proxy uses one JSON file and one lock with the same caps.
2. Two writes in the same second can overwrite each other in KV. Plan for a few reviewers.
3. Author names are typed text. Edit and delete rules stop mistakes. They do not stop a determined user.
4. Frame mode needs one origin. The app must call its API with relative URLs.
5. Pins attach by CSS path. Lists that the app builds again on each render can lose their pins. Give stable elements an `id`.
6. A screen id is `path:` plus the pathname and a `#/` hash route, cut to 64 characters. Query strings and other hashes do not change the screen. Two paths that share their first 59 characters share one screen.
7. The proxy talks to upstreams over plain HTTP on the same machine. It does not support `https://` upstreams.
8. The proxy keeps the browser `Origin` header. An API that checks `Origin` against its own host can reject calls.
9. The proxy uses the default `Host` of the upstream. Sites that need a custom `Host` need a change in `review-proxy.py`.
10. In shared mode a new pin shows a number from the browser until the next sync. The server then sets the final number. If two reviewers comment on the same screen and version within one sync (20 seconds), or one reviewer is offline, a pin can get a different number at the sync. After that sync the number does not change.
11. The proxy has no cap on open connections. It only closes silent ones after the idle timeout.
