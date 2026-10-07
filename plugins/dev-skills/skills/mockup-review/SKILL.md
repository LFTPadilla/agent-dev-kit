---
name: mockup-review
tags: ['skill']
description: 'Builds a clickable single-file STATIC UI prototype (a mockup) with a built-in comment layer, hosts it on Cloudflare Workers with a KV comment API, and collects stakeholder feedback from people outside your organization. Use when claude.ai artifacts cannot be shared outside the org and the page does not need a real backend. Triggers on: "prototype for a client", "share a mockup for feedback", "clickable prototype with comments", "prototype outside the org", "artifact cannot be shared", "review link for a prototype", "deploy a mockup to Cloudflare". For a running local app, use live-app-review instead.'
---

# Mockup Review

Ship one `index.html` that reviewers can click through and comment on.
The page has a Pastel-like comment layer built in. Cloudflare Workers hosts it.
See also: `live-app-review` reviews a RUNNING local app. One `review.json` and `review.py up` start the apps and a token-gated proxy. The proxy adds mocks, read-only rules, expiry, a demo reset, and an app version on comments. Both skills share the comment layer in this skill.

## When to use

1. A stakeholder in another company must see a UI prototype and give feedback.
2. A claude.ai artifact cannot be shared with that person.
3. You want comments pinned to page elements, not screenshots in an email.

Do not use it when:

1. The reviewer is inside your org. Publish a normal artifact instead.
2. The page needs a real backend, real data, or real logins. Use `live-app-review`. The Worker serves a static page only.
3. The prototype must stay private from anyone who holds the link. See "Rules".

## What the skill ships

| Path | Purpose |
|---|---|
| `assets/layer/layer.html` | The ONE canonical copy of the comment layer. Both skills build their templates from it. Edit the layer here only |
| `assets/template/index.html` | Skeleton page with screens area, `cmt-config`, and the layer (built from `assets/layer/layer.html`) |
| `assets/worker/worker.js` | Worker. It serves the page and the `/api/comments` API on KV |
| `assets/worker/wrangler.jsonc.template` | Worker config. `deploy.sh` renders it |
| `scripts/deploy.sh` | Builds and deploys. Prints the share link. Stops when the login has more than one account and `CLOUDFLARE_ACCOUNT_ID` is not set |
| `scripts/pull-comments.sh` | Prints all comments of a deployed prototype as Markdown |
| `scripts/inject.py` | Copies the canonical layer into a page. `--check` only compares. It also builds the `live-app-review` wrapper |
| `scripts/test_layer.py` | Headless test of the layer drift check, the layer, the Worker, and the deploy guard |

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
4. Test the layer, the Worker, and the deploy guard once: `uv run --with playwright python SKILL/scripts/test_layer.py`.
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
3. Upgrade an old prototype to the current layer: `python3 SKILL/scripts/inject.py prototype/index.html`.
4. Deploy again with the same worker name. Set `REVIEW_KEY` to the old key. Otherwise the script makes a new key and old links stop working.
5. Resolved threads and replies stay in KV across deploys.

### 7. Tear down

1. Pull the comments first. Step 5 shows how.
2. Delete the Worker: `npx wrangler delete my-review-name --force`.
3. Delete the KV namespace: `npx wrangler kv namespace delete --namespace-id <id>`. The deploy script prints the exact command.
4. Open the old link. Confirm it no longer loads.

### Change the layer

1. Edit `assets/layer/layer.html` only. Never edit the layer inside a template.
2. Build both templates: `python3 SKILL/scripts/inject.py SKILL/assets/template/index.html` and the same for `live-app-review/assets/template/review-frame.html`.
3. Run both test scripts. Each one fails when its template layer differs from `assets/layer/layer.html`.

## Comment layer reference

| Action | How |
|---|---|
| Toggle Browse and Comment mode | `C` |
| Close popover, then panel | `Esc` |
| Previous or next comment | `[` and `]` |
| Open a given screen | Add `#screen=<id>` to the link |
| Filter, version, export, import | Panel button "Comments (n)" |

What a click can comment on:

1. A click on an element anchors the comment to that element.
2. `html`, `body`, and a container that fills half of the viewport count as empty space. A click there anchors to the nearest element in that area. The pin sits on the edge of that element.
3. The outline always shows the element that a click would use. A pin on an element follows it on scroll and resize.
4. The wrapper area around a small viewport (frame mode) is not the app. It takes no comment.

More layer features:

1. The reviewer name is asked once, in the first composer. The toolbar then shows "Commenting as <name>". The pencil edits it. Old comments keep their name.
2. `Enter` saves. `Shift+Enter` adds a line. `Ctrl+Enter` also saves.
3. Text that the reviewer did not save stays for the next composer.
4. Times show as relative time. The title shows the full date.
5. A link that ends in `#comment=<id>` opens that comment. The Link button in the thread copies it.
6. The toolbar shows "N new" for comments and replies of other people since the last visit.
7. Every comment and reply takes the reactions 👍 ✅ 👀 ❤️ 🎉 ❓. A chip title lists the names. The 😀 button inserts an emoji at the cursor.
8. The export shows reactions after each item, for example `[👍 2 · ✅ 1]`.

The layer sets `window.cmt` with `exportMarkdown()`, `exportJSON()`, `importJSON(obj)`, `mode()`, and `screen()`.
`mode()` returns `shared` when the comments API answers (`./api/comments`), and `local` otherwise.
Pin numbers are stable. The comment number `n` is set when the comment is created and never changes.
Numbers count per screen and per version. A number is never used twice. The layer and the Worker each remember the highest number used, so a delete leaves a gap, also when it removes the newest comment.
In shared mode the server sets `n` (the Worker). In local mode the browser sets it.
A comment without `n` (from an older layer) gets its number once, in creation order.

In frame mode the layer also shows a Page comment button, tab notes, a viewport selector, and more. See `live-app-review`.
The frame-only UI does not exist in a static mockup. There `window.cmt.meta()` returns `null` and `window.cmt.viewport()` returns `desktop`.

## Rules

1. Use sample data only. Put no real client names, people, emails, or credentials in the page.
2. Treat the review link as a password. The `?k=` key opens the comments to read and write.
3. The page itself is public to anyone who knows the URL. Only the comments need the key. Add Cloudflare Access when the page must stay private.
4. Delete the Worker and the KV namespace after the review.
5. Never print the claim URL in chat, logs, or files you commit. Only the human opens it.
6. Never write the review key into the repo, a doc, or a commit.
7. Do not run `wrangler login`. Ask the human.
8. Do not deploy before the human approves the target Cloudflare account.
9. Keep prototype data fictional even when the human gives you real screenshots.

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
| Pins vanish after an edit of the prototype | The element path changed. Give stable elements an `id`. Raise `version` in `cmt-config` |
| Status says "Not saved" | Browser storage is blocked, for example in a private window. Use Copy as Markdown before you leave |
| A new comment appears late | The page polls every 20 seconds and on window focus. KV can also serve reads up to 60 seconds old |
| Old prototype has no comment markers | Add `<!-- cmt:begin -->` and `<!-- cmt:end -->` around the old layer, then run `inject.py` |

## Known limits

1. One KV key per project holds all comments. The cap is 500 comments and 100 replies per comment.
2. Two writes in the same second can overwrite each other in KV. Plan for a few reviewers.
3. Author names are typed text. Edit and delete rules stop mistakes. They do not stop a determined user.
4. Pins attach by CSS path. Lists that the page builds again on each render can lose their pins. Give stable elements an `id`.
5. In shared mode a new pin shows a number from the browser until the next sync. The server then sets the final number. If two reviewers comment on the same screen and version within one sync (20 seconds), or one reviewer is offline, a pin can get a different number at the sync. After that sync the number does not change.
