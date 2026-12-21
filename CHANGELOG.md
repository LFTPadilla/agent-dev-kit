# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `live-app-review` restart after a reboot: `up` records each live review, and `down` or the expiry removes the record. `review.py restore` runs `down` for an expired review or for a review whose last `down` could not turn Funnel off. Else it runs the optional `restore.command` from `review.json`, then `up` with the last Funnel state and the old end time. It never prints the link. The user unit `assets/live-app-review-restore.service` runs it at boot

## [0.15.0] - 2026-12-10

### Added
- `live-app-review` Ask panel: an opt-in `ask` block in `review.json` lets a reviewer ask questions about the app. A read-only `cursor-agent` in ask mode answers from a knowledge folder, inside a bubblewrap jail. The panel uses the vendored deep-chat 2.5.1 (MIT)
- Ask panel features: streamed answers with a collapsible step list, "Select element" to ask about one app element, a stop button that stops the agent at once, optional `links` rules that turn ids into links, and a question log in `.review/ask-log.jsonl`
- `mockup-review` skill: single-file clickable prototype with a built-in comment layer, a Cloudflare Worker comment API, deploy and pull scripts, and a headless layer test
- `live-app-review` skill: reviews a running local app through `review-proxy.py` (token gate, frame mode, optional auto-login) exposed with Tailscale Funnel, with pin numbers that never change. `SKILL.md` documents the `review.json` workflow, every feature, the rules, and troubleshooting. Funnel needs human approval before `review.py up --funnel`, and `review.py` never runs `sudo`
- One canonical comment layer in `mockup-review/assets/layer/layer.css` and `layer.js`. The `live-app-review` proxy serves both files at `/__review/`. `mockup-review/scripts/inject.py` builds the layer into the page at deploy time, so no template holds a copy
- `live-app-review` supervisor `review.py` (`up`, `down`, `status`, `logs`, `preflight`, `verify`, `link`) that reads one `review.json`, starts the apps and the proxy detached from the agent shell, turns Tailscale Funnel on and off, and stops a review at its expiry through a watchdog. The review token is never written to a file
- `live-app-review` proxy features: JSON mocks with path patterns and tables, read-only mode with `allowWrite`, a 410 page after expiry, a 503 "Review paused" page (not a raw 502), `GET /__review/meta`, a rate-limited `POST /__review/reset`, and an `appVersion` field on comments
- `live-app-review` and `mockup-review` layer features in frame mode: read-only toast, per-tab notes and highlights, stale-comment actions, a "Reset demo data" button, and a Desktop, Tablet, Mobile viewport selector
- Tests for `live-app-review`: `test_browser.py` (layer, proxy in a browser, whole stack), `test_proxy.py`, `test_review_cli.py`, and fixtures with a fake `tailscale` and stub apps
- Comment layer: empty-space clicks anchor to the nearest element, a panel list that grows with its text with sticky screen headers, the reviewer name asked once, Enter to save, kept drafts, `#comment=<id>` links, a new-comment count, relative times, and reactions (👍 ✅ 👀 ❤️ 🎉 ❓) with an emoji palette. The proxy and the Worker accept a `react` PATCH
- `review_config.py`: one validator for `review.json`, shared by `review.py` and `review-proxy.py`
- Opt-in Jev Review wiring (`scripts/install-jev-review.sh`) for Hermes and Codex
- `docs/jev/` as the single source of truth for the Jev Review loop, install, and harness map

### Changed
- `review-proxy.py` takes `--config review.json` only. The flags `--review-dir`, `--route`, `--session-config`, `--comments-file`, `--idle-timeout`, `--upstream-timeout`, and `--read-only` are gone
- `review.py` turns Funnel on and off itself and needs the Tailscale operator. Preflight fails with `run "sudo tailscale set --operator=$USER" once.` The `funnel.mode` "external" setting is gone
- `mockup-review/scripts/deploy.sh` pins Wrangler to one version instead of `wrangler@latest`
- `SKILL.md` of both skills is short. The rest moved to `references/`

### Fixed
- A comment edit in shared mode sent a null `replyId` and the server refused it

## [0.14.0] - 2026-11-06

### Added
- `task-intake` skill. It links short chat summaries to complete briefs, source notes, one diagram, one analogy, and at most 3 questions.
- Core philosophy in `AGENTS.md`: verified completion, reversible initiative within authority, and useful results grouped for delivery.
- Conversational replies default to 120 words and short paragraphs. Requested artifacts and code remain complete.

## [0.13.2] - 2026-09-30

### Changed
- Version bump only. It publishes the `agent-native-scaffold` skill update from #34, which the Claude Code plugin cache did not pick up at 0.13.1.

## [0.13.1] - 2026-09-21

### Added
- `validate` checks `REGISTRY.yaml` against the skills on disk: it fails on a missing skill, a stale skill, or a path that points at the wrong directory
- Agent harness availability checker (`scripts/check-agent-harnesses.py`) with its `test:check-agent-harnesses` contract suite
- `docs/browserskill.md` documents driving a local, logged-in Chromium and the local CLI evaluation

### Fixed
- `REGISTRY.yaml` now catalogs all 28 shipped skills; it listed 10 and dropped the other 18
- `REGISTRY.yaml` now lists all 6 shipped profiles; it listed 1
- Public counts unified at 28 skills and 6 profiles, replacing the stale "25 skills" and "profiles-7" claims in the README badge, README tier table, WRITEUP, and docs index

## [0.13.0] - 2026-08-17

### Added
- Editorial kit architecture diagram (HTML source) and refreshed README hero with a real stack diagram, CI, and measured eval results
- Personal Dev Tutor architecture redesigned with an editorial diagram-design overview; the HTML source replaces the D2 diagram
- `validate` verifies profile skill lists resolve and stay in sync across manifests and shell constants
- `validate` guards against re-vendoring third-party skills under `.agents/`
- CI runs every `test:*` contract suite, discovered from package.json, and declares the runner tools they need
- Optional remote-session browser rung for live QA
- CONTRIBUTING.md and SECURITY.md, including private vulnerability reporting
- Social preview image regenerated from the editorial kit diagram
- Codex CLI model delegation fallback

### Fixed
- Personal Dev Tutor contract test now targets the new diagram source, fixing the failing CI contract-tests step
- Bubblewrap sandbox containment assertions now actually execute in CI, with a visible SKIP fallback
- `validate` no longer asserts Pi research prose wording (inertness asserts kept)
- Hermes workhorse link-signal window and override pairing hardened
- Tutor scripts work when invoked with relative paths

### Changed
- Third-party agent skills no longer vendored under `.agents/`; upstream licenses recorded for the 17 pinned skills
- Scripts resolve the user home through one shared helper with a single documented precedence; python3 no longer needed for path canonicalization
- `validate` prints one summary per command
- website/ and its deploy workflow removed from the public repo

### Docs
- README rebuilt around a real stack diagram, CI, and measured evals
- Presentation surface polished: CONTRIBUTING/SECURITY, .gitignore updates, docs-index diagram fixes, profiles-7 badge
- Codex skill installation aligned for CLI and overnight runtimes

### Chore
- Behavior-preserving cleanup series (gnhf 1–162) across validators, tutor scripts, workhorse installers, and test harnesses
- CI actions bumped past the Node 20 deprecation
- Earlier groundwork: initial shareable kit (v0.7.0), evals harness with measured results, vendored drawio and audit-and-plan skills, and completed going-public checklist
