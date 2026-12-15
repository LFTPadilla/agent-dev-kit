# Skill curation for public release

Source: a private skills registry of 45 `shared/` skills. Not all are
publishable — some are coupled to private infrastructure, some are
client/personal. This file tracks the triage so migration stays honest.

**Rule:** before a skill moves into `plugins/dev-skills/skills/`, read it end to
end and strip: absolute paths, host IPs, account IDs, internal system names
(brokers, gateways, bot names), client names, vendored `node_modules`/`.clawhub`.

## Migrated (public, in repo) — 22 skills

### Agentic core

- [x] orchestrate

### Utilities

- [x] git-essentials
- [x] human-writing-style
- [x] pdf
- [x] web-browse
- [x] find-skills
- [x] image-finalize
- [x] excel-xlsx        — scrubbed: absolute paths → relative, creator string → generic
- [x] word-docx         — same scrub as excel
- [x] diagram-render    — scrubbed paths/example hostnames; needs `sharp` (npm install per host)
- [x] explain-concept  — umbrella router: picks diagram, draw.io, video, or a file:line trail
- [x] explainer-video   — narrated faceless explainer video via HyperFrames; needs node/ffmpeg (Deepgram key optional)
- [x] tex-render        — scrubbed; needs mathjax/svg2img/sharp (npm install per host)
- [x] knip
- [x] improve           — vendored (shadcn/improve, MIT)
- [x] drawio-skill      — vendored (Agents365-ai/drawio-skill, MIT)
- [x] semgrep
- [x] security-checklist
- [x] playwright-stability
- [x] live-qa
- [x] mockup-review — single-file prototype + comment layer on Cloudflare Workers; needs node, wrangler, a Cloudflare account
- [x] live-app-review — running-app review: `review.py` supervisor, token-gated proxy with mocks, read-only, expiry and reset, Tailscale Funnel; needs python3, tailscale
- [x] stagehand

### Languages and frameworks

- [x] java-development — repository-first Maven/Gradle/JDK/JUnit workflow contract

## External toolchain (documented, not vendored)

Adopt as day-to-day companions; do not copy into `plugins/dev-skills/`:

1. **no-mistakes** — ship gate alongside `/pr-review`
2. **treehouse** — worktree isolation for parallel agents
3. **gnhf** — preferred overnight runner (`overnight-task-kit/` = protocol)
4. **AXI / TOON** — contracts + agent-facing structured output
5. **vercel-labs/skills** — skill install CLI
6. **addyosmani/agent-skills** — reference lifecycle packs via skills CLI

### Two tiers — curated *into* the repo vs. merely *pinned*

Not every skill this workflow uses is a skill this repo redistributes.

1. **Curated in** — `plugins/dev-skills/skills/`. Read end to end, scrubbed by
   the rule at the top of this file, tracked here, shipped through the
   marketplace, and covered by `skill-provenance.json`. This repo redistributes
   them, so their licenses and attribution are our problem
   ([ATTRIBUTION.md](ATTRIBUTION.md)).
2. **Pinned only** — `skills-lock.json`. 17 third-party design skills installed
   locally and never tracked here; restore with
   `npx skills@1.5.22 experimental_install`, which writes into the gitignored
   `.agents/skills/`. Not reviewed line by line, not scrubbed, not
   redistributed — install-time dependencies, recorded for provenance.

Promoting a pinned skill into tier 1 means doing tier 1 in full: read it, scrub
it, confirm the upstream license permits redistribution, keep that license text
beside it, add an `ATTRIBUTION.md` entry. A skill recorded as
`UNLICENSED-UPSTREAM` is **install-only and never redistributable** — it cannot
be promoted at all until upstream adds a license. No current entry is
`UNLICENSED-UPSTREAM`.

**Not adopted as runtime:** firstmate (compare in
[docs/agent-tutor-vs-firstmate.md](docs/agent-tutor-vs-firstmate.md); Agent Tutor Orchestrator remains the
strict pure-orchestrator alternative, and `orchestrate` covers lean native delegation).

### firstmate — external layer, documented and bootstrapped

Adopted as an optional external layer, never vendored. Reasons:

1. **Third-party copyright.** firstmate is Kun Chen's work (MIT, Copyright (c)
   2026 Kun Chen). Copying its tree here would put its license, notice, and
   update obligations on this repo.
2. **No fork to maintain.** It is an active distro (6966 stars, commits daily,
   no releases and no tags). A fork would drift within days and this repo would
   owe a merge for every upstream change.
3. **Follow upstream directly.** The cloned directory *is* the distro, so
   tracking it is `git pull --ff-only`, or the distro's own `/updatefirstmate`
   skill, pinned to the commit reviewed here
   (`6f0f139962eadaea29487cafead418a0eb2ec6e4`).

What this repo does instead: one row in
[docs/external-deps.md](docs/external-deps.md), one place in the layer map in
[docs/how-it-fits-together.md](docs/how-it-fits-together.md), and one table row
in [ATTRIBUTION.md](ATTRIBUTION.md). No firstmate code, and no reimplementation
of its task-class to model routing rules. Install only where a crew is wanted;
this kit's own runtime choice is unchanged.

## Held back — need a rewrite, not a scrub

These are bound to private platform assumptions (auth flows, gateway cron,
committed WASM), not just decorated with stray paths. Publishing means
re-implementing the capability generically, so they wait.

- ocr-skill            — requires *committed* node_modules (tesseract WASM can't be bundled); doesn't fit a dependency-free repo
- gmail-oauth, google-auth, google-drive, gcalcli-calendar - private-platform Google auth ("connect the user's account", broker token paths)
- reminder             — Discord/Telnyx/cron via the gateway layer
- ssh-exec             — Tailscale-node + clawhub coupling

## Excluded — coupled to private infra (do NOT publish as-is)

acp-triage, agency, agent-constraints, brave-search, broker-browser,
broker-web, firefly, http-stt, http-tts, telnyx-voice-call, vikunja,
discord-admin, discord-channel-factory, discord-csv-handler,
discord-data-showcase, discord-embed-builder, discord-format,
gateway-discord-channel-bind, gateway-user-onboarding

> These reference private brokers, gateways, hosts, or a private platform stack.
> Generalize (remove the coupling) before any could be published.

## Excluded — private / client / redundant

- `SOP-privado-compartido.md`, `COMBAT_REFUSAL.md` — private docs
- tutela-legal — client-specific (legal, Colombia)
- caveman, caveman-commit, caveman-compress, caveman-help, caveman-review —
  already published as the `caveman` plugin; install that instead
- scheduled-reminders — deprecated upstream in favor of `reminder`

## Composition note

Employer-local skills belong in a **private org skills registry** outside this
repo. Compose at install time (symlink / profile overlay). Never name private
orgs or employer paths in this public tree.
