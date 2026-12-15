# Skills catalog — what's here and how to use it

## How any of this triggers

1. **Skills** activate automatically when your request matches a skill's
   `description` (the agent reads them and picks). You can also just name one:
   "use knip", "run the live-qa skill", "orchestrate". Nothing to import.
2. **Commands** are typed with a slash: `/pr-review <PR-URL>`.
3. **Templates** are files you copy into a project (not auto-applied).
4. **External tools** (GSD, caveman, ponytail, firstmate, no-mistakes, jev-review, treehouse, gnhf,
   skills CLI, MCP servers) install separately — see
   [external-deps.md](external-deps.md),
   [how-it-fits-together.md](how-it-fits-together.md), and
   [jev/](jev/) for the Jev Review loop.

## Skills (31)

### Orchestration (agentic core)

| Skill | Layer | Adds | Triggers on |
|---|---|---|---|
| `task-intake` | Task start | Short chat summary linking to a complete brief, diagram, analogy, source notes, and at most 3 questions | "new task", "I got assigned", "where do I start" |
| `orchestrate` | Native Subagents | Lean native orchestrator: zero-touch code ban, self-contained briefs (implementation + read-only), strictly delegates to host workers, verifies on disk. Cap of 3 parallel writers; no tmux or model routing. | "$orchestrate", "orchestrate", "delegate to subagents", "orchestrate this", "use workers" |
| `herdr` | Multi-Pane Workspaces | Agent-native terminal multiplexer: workspaces, tabs, panes, and agent lifecycle management (idle, working, blocked, done). | "herdr", running inside Herdr (HERDR_ENV=1), inspecting/controlling Herdr agents or panes |
| `tmux-delegation` | Out-of-Process Panes | Multi-harness tmux delegation (Codex, Claude Code, Pi, OpenCode, cursor-agent): pane allocation, reliable multiline buffer injection, completion detection, disk audit. | "tmux delegation", delegating tasks to agents running in tmux panes across multiple harnesses |
| `multi-harness` | Cross-Harness Delegation | Delegate bounded subtasks to other local harnesses (Pi, OpenCode, Codex CLI, Claude Code CLI, DHS) with prompt isolation and output contracts. | cross-harness requests, comparing harnesses, external-only runtimes |
| `overnight-task` | Long Runs / Autonomous | Autonomous execution protocol, state machines, and templates for unsupervised multi-hour workflows (gnhf). | overnight tasks, long-running batch jobs, autonomous milestone completion |

### Documents & media

| Skill | Adds | Triggers on |
|---|---|---|
| `pdf` | Inspect / summarize / split / merge / convert PDFs | "work with this PDF", "summarize the PDF" |
| `excel-xlsx` | Build `.xlsx` from tables/CSV/JSON | "make a spreadsheet", "export to Excel" |
| `word-docx` | Build `.docx` from a title + body | "write a Word doc", "make a .docx" |
| `diagram-render` | Network/infra/flow diagrams → PNG (SVG+sharp) — quick, static | "draw the topology", "render this diagram" |
| `drawio-skill` | NL → editable `.drawio` diagrams (presets, 10k+ shapes, AI/LLM logos, PNG/SVG/PDF export) — when you want an *editable* diagram, not just a PNG. Needs draw.io desktop CLI. Vendored, MIT. | "make an architecture/ER/UML diagram", "diagram I can edit" |
| `explain-concept` | Router for explanations: picks a `file:line` trail, a rendered diagram, an editable draw.io file, or a narrated video | "explain this", "how does X work" |
| `explainer-video` | Narrated faceless explainer video via HyperFrames + TTS → `renders/video.mp4`. Needs node/ffmpeg; Deepgram key optional | "make a video explaining", "explainer video" |
| `mockup-review` | Single-file clickable STATIC UI prototype with a built-in comment layer (screens, threads, versions, export), hosted on Cloudflare Workers with a shared KV comment API. For reviewers outside your org when artifacts cannot be shared. Needs node and a Cloudflare account to deploy. | "prototype for a client", "share a mockup for feedback", "clickable prototype with comments", "artifact cannot be shared" |
| `live-app-review` | Review a RUNNING local app with outside reviewers: one `review.json` and `review.py up` start the apps and a token-gated proxy, detached from the agent shell, and turn Tailscale Funnel on and off. The proxy serves the real app plus a wrapper with the same comment layer, pinned to real elements. It adds auto-login, mocks, read-only mode, expiry, demo reset, and an app version on comments. `review.py verify` checks the link like a reviewer. Needs python3 and Tailscale (the human approves Funnel). | "review a running app", "share my local app for feedback", "expose localhost for review" |
| `tex-render` | LaTeX math → PNG/SVG (MathJax) | "render this equation as an image" |
| `image-finalize` | Two-stage image gen (draft → polish) | "generate an image", "refine this image" |
| `voice-studio` | Expressive local speech synthesis and audio playback via VoiceStudio + ROCm GPU. Supports 18 non-verbal tokens (`[laughter]`, `[breathing]`, `[sigh]`), background async playback (`vsay -b`), and custom voice profiles. | "voice synthesis", "tts", "speech", "say aloud", "voice response" |

### Code quality

| Skill | Adds | Triggers on |
|---|---|---|
| `knip` | Find dead code / unused exports / unused deps (TS/JS) | "clean up bloat", "find unused code", before a refactor |
| `improve` | Senior-advisor audit (read-only) → writes prioritized implementation plans for *other* agents to execute. Pairs your most-capable model (audit) with cheaper executors. | "audit this codebase", "where should this project go", "write a plan for X" |
| `agent-native-scaffold` | Audit, scaffold or refactor any repository to the ANRS-1.0 Agent-Native specification (Hub AGENTS.md, O(1) REGISTRY.yaml, shallow trees). | "make this repo agent-native", "organize codebase for AI", "scaffold agent-native" |
| `git-essentials` | Git command/workflow reference | git workflow questions |

### Languages & frameworks

| Skill | Adds | Triggers on |
|---|---|---|
| `java-development` | Repository-first Java workflow: wrapper/JDK/toolchain discovery, focused-to-broad Maven or Gradle verification, JUnit/integration-test discipline, debugging, quality/security gates, and a read-only detector. | Java, Maven, Gradle, JUnit, Mockito, Testcontainers, Spring Boot, JVM toolchains, Java build/test failures |

### Security

| Skill | Adds | Triggers on |
|---|---|---|
| `semgrep` | Deterministic SAST scan (rule packs) | "security scan", before an auth/payment PR |
| `security-checklist` | Pattern→severity→fix review at trust boundaries (LLM complement to semgrep) | reviewing auth/payments/input/uploads |

### QA / E2E

| Skill | Adds | Triggers on |
|---|---|---|
| `playwright-stability` | Anti-flaky checklist + real-user storageState auth | flaky tests, hardening a suite, "stop mocking the session" |
| `live-qa` | Drive the running app like a user via Playwright MCP; report console/network/visual issues | "QA this feature live", "walk the flow as a user" |
| `stagehand` | Self-healing natural-language browser steps for volatile flows | selectors keep breaking on a changing UI |

### Search & writing

| Skill | Adds | Triggers on |
|---|---|---|
| `find-skills` | Discover/install skills for a need | "is there a skill for X" |
| `web-browse` | Real-browser navigation/scrape for dynamic sites | "browse to", "extract from this site" |
| `human-writing-style` | Direct, human prose (bans filler/AI-isms) | writing docs/messages |

### Optional Design & 3D (Anti-Slop & Interactive UI)

| Skill | Adds | Triggers on / Install |
|---|---|---|
| `hallmark` | Anti-AI-slop design skill for greenfield pages, audits, redesigns, and DNA extraction | `npx skills add nutlope/hallmark` · "build landing page", "redesign", "study" |
| `taste-skill` | Anti-slop frontend framework for AI agents with good design taste | `npx skills add Leonxlnx/taste-skill` · "design taste", "anti-slop frontend" |
| `impeccable` | 64 patterns exposing AI slop and production defects with 59 detector rules | `npx skills add pbakaus/impeccable` · "impeccable critique", "audit UI slop" |
| `3d-web-experience` | WebGL / Three.js 3D interactive web experiences | `npx skills add sickn33/antigravity-awesome-skills@3d-web-experience` · "3D canvas", "Three.js" |
| `lightweight-3d-effects` | Lightweight CSS 3D transforms, particle physics, and shader effects | `npx skills add freshtechbro/claudedesignskills@lightweight-3d-effects` · "3D tilt", "particles" |


## Commands

| Command | Adds |
|---|---|
| `/pr-review <PR-URL> [...]` | Multi-lens PR self-review (correctness/security/perf/quality + ponytail advisory) with a pre-report gate, false-positive skip-list, and adversarial verification of every BLOCKER/HIGH/MEDIUM. Read-only. Complements external **no-mistakes** as a ship gate. |

## Templates (copy into a project)

| Template | Adds |
|---|---|
| `templates/lefthook.yml` | Fast git gate: secrets+typecheck+lint on commit, knip+semgrep on push. `npx lefthook install`. |
| `templates/playwright/auth.setup.ts` | Login once as a real user → reuse session (storageState). |

## Related (not skills in this plugin)

| Piece | Role |
|---|---|
| `overnight-task-kit/` | Local overnight protocol + templates; prefer **gnhf** as the runner |
| Agent Tutor Orchestrator profile | Pure orchestrator: `tutor-install` + `tutor-doctor`; see [agent-tutor-orchestrator.md](agent-tutor-orchestrator.md) |
| vercel-labs/skills + addyosmani/agent-skills | External skill distribution / lifecycle packs — [external-deps.md](external-deps.md) |

## A typical session

1. Plan with GSD (`/gsd:plan-phase` → execute → verify), optionally coordinated via `orchestrate`.
2. Use a bounded Codex lane and learning checkpoint for unfamiliar or consequential concepts.
3. Isolate parallel agents with treehouse when fan-out is needed.
4. `/knip` + `/semgrep` (or the lefthook gate) before committing.
5. `/live-qa` to walk the flow like a user on the running app.
6. `/pr-review <url>` and/or no-mistakes before merge.
7. Overnight / long loops via gnhf + `overnight-task-kit/` protocol when appropriate.
8. Sentry MCP to triage anything that breaks in prod.
