# bbkit — bug bounty toolkit + local AI analyst brain

Cross-platform, dependency-free (Python 3 stdlib) toolkit for authorized bug bounty work:
it installs the right recon tools on your machine, runs a scope-guarded recon pipeline,
and hands the results to a **local LLM analyst** that explains what to verify next and
writes an actionable feedback report (`AI-FEEDBACK.md`).

```
scope file ──▶ bb recon ──▶ subs.txt / live.txt / urls.txt / nuclei.txt
                                   │
                                   ▼
                         bb ai (local LLM + follow-up tool calls)
                                   │
                                   ▼
                          AI-FEEDBACK.md  + summary.md
```

## Standalone apps (GitHub Releases)

Every release at **https://github.com/dedeboy/bugbounty-kit/releases** is built by GitHub Actions:

| Asset | Platform | What it is |
|---|---|---|
| `bbkit.exe` + `bb.exe` + `bbkit-windows-portable.zip` | Windows x64 | Graphical mobile-style console app + CLI |
| `bbkit-macos-x86_64.tar.gz` | macOS (Intel + Apple Silicon via Rosetta) | `bbkit.app` + `bb` CLI (unsigned — right-click → Open) |
| `bbkit-linux-x86_64.tar.gz` | Linux x64 | `bbkit` GUI launcher + `bb` CLI |
| `bbkit-android-arm64-debug.apk` | Android arm64 | standalone app with native graphical mobile UI (Kivy): Dashboard, Recon, AI & Models, Console; downloads tools + llama.cpp + model on first run |
| `bbkit-portable-source.zip` | any | Python sources + scripts (iOS/iSH, installers) |

**How the standalone app works:** on Android the APK opens a native graphical mobile UI
(rounded cards, bottom navigation, vector icons, live log drawer) that talks to the embedded
bbkit toolkit directly — no browser required. On desktop, `bbkit` serves the same mobile-first
graphical console at `127.0.0.1` and opens your default browser. From the UI:

1. **Dashboard** → set your scope, `Install all tools` (Go release binaries / pip / system packages).
2. **AI & Models** → `Download llama.cpp runtime` → pick a model (Qwen2.5-Coder 1.5B/3B/7B GGUF,
   1.1–4.7 GB) → `Start local server` → `Analyze`/`Hunt`. Everything runs locally on your device.
3. **Recon** → run the pipeline or `Run recon + AI (hunt)`; feedback lands in `AI-FEEDBACK.md`.
4. **Console** → any `bb` command (`doctor`, `install …`, `recon …`, `ai …`).

Android notes: the APK targets SDK 28 so downloaded tool binaries and `llama-server` can execute
from the app's private storage. First launch needs Wi-Fi for the ~89 MB llama.cpp runtime and the
GGUF model. Android 14+ may show a "built for older Android" warning — expected for sideloaded
tooling apps. iOS: Apple does not allow installing unsigned `.ipa` from GitHub; see
[`ios/README.md`](ios/README.md) for iSH, remote-console and Xcode options.

## Platforms

| Platform | Status | Notes |
|---|---|---|
| Linux (Debian/Ubuntu/Fedora/Arch/Alpine) | full | `apt`/`dnf`/`pacman`/`apk`, `go`, `pip`, `cargo`, GitHub releases |
| macOS | full | `brew`, `go`, `pip`, `cargo`, GitHub releases |
| Windows | full | `winget`/`scoop`/`choco`, `go`, `pip`, GitHub releases; launcher is `bb.cmd` |
| Android (Termux) | full | `scripts/bootstrap-termux.sh` (`pkg`, `go`, `pip`) |
| iOS (iSH) | partial | Python + curl work; Go tools are not available — run heavy scans on a Linux host/VPS |
| WSL | full | detected and reported as `wsl` |

## Install

### Linux / macOS / Termux
```bash
bash scripts/install.sh          # creates ~/.bbkit/bin/bb and adds it to PATH
# Termux one-shot:
bash scripts/bootstrap-termux.sh
```
Open a new shell (or export the two lines printed by the installer), then:
```bash
bb doctor
```

### Windows (PowerShell)
```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
bb doctor
```

### Without the launcher
```bash
python3 -m bbkit --help          # from the repo root
# or: pipx install . / pip install -e .
```

## Quick start

```bash
# 1. Define what you are authorized to test (wildcards, apex, IPs, one per line)
cat > ~/.bbkit/scope.txt <<'EOF'
*.example.com
example.com
EOF

bb scope check api.example.com              # IN SCOPE / OUT OF SCOPE

# 2. Install tools (platform-aware strategy: go / pip venv / cargo / system pkg / GitHub release)
bb list
bb install --all                            # or: bb install subfinder httpx nuclei
bb update                                   # updates managed tools + nuclei templates

# 3. Recon (dry-run first to see exact commands)
bb recon example.com --dry-run
bb recon example.com --stages all --out runs/example

# 4. AI analyst — reads the run, may run scoped follow-up tools, writes AI-FEEDBACK.md
bb ai runs/example
bb ai runs/example --offline                # deterministic analyzer, no LLM needed

# 5. One command: recon + AI feedback
bb hunt example.com --with-nuclei
```

The `bb recon` pipeline refuses targets outside the scope file (`--force` overrides only if
you are certain you are authorized). Without a scope file it prints a warning and proceeds.

### Scope file rules
- one entry per line; `#` comments; URLs are normalised to hostnames
- `example.com` matches **only** the apex; `*.example.com` matches every subdomain but not the apex — list both if needed
- invalid entries are ignored and reported by `bb scope show`

## Commands

| Command | Purpose |
|---|---|
| `bb doctor [--json]` | platform, package managers, helpers, tool coverage, shadowed binaries, AI brain status |
| `bb list [--category C] [--installed] [--missing] [--json]` | tool catalog + install state |
| `bb install <tools...> [--category C] [--all] [--dry-run]` | install with the best method for this platform |
| `bb update [tools...] [--dry-run]` | update bbkit-managed tools + nuclei templates |
| `bb scope path \| show \| check <target>` | manage / validate the scope file |
| `bb recon <target> [--out D] [--stages subs,http,urls,nuclei\|all] [--with-nuclei] [--deep] [--dry-run] [--force]` | recon pipeline |
| `bb hunt <target> [recon flags] [--offline] [--no-actions] [--model M] [--base-url U]` | recon + AI analyst |
| `bb ai <run-dir> [--offline] [--no-actions] [--max-steps N] [--model M] [--base-url U] [--print]` | AI review of an existing run |
| `bb ai-check [--model M] [--base-url U]` | test the local LLM endpoint and list models |
| `bb app [--port 8787] [--host 127.0.0.1] [--no-browser]` | open the web console (same UI as the standalone apps) |
| `bb models list \| download <id> \| runtime \| start [id] \| stop \| status` | manage the local GGUF model + llama.cpp runtime |
| `bb report <run-dir>` | regenerate `summary.md` |
| `bb run <tool> [args...]` | run an installed tool through the toolkit |
| `bb env` | print PATH / AI environment exports |

## The AI brain (local LLM)

The brain talks to **any OpenAI-compatible server you run locally** — Ollama, llama.cpp
(`llama-server`), LM Studio, vLLM, etc. Nothing is sent to a hosted API; the model runs on
your machine and you choose which open-weight model to load (e.g. Qwen2.5-Coder,
Llama 3.x, Mistral Small, DeepSeek-Coder).

```bash
# Option A: Ollama
ollama serve
ollama pull qwen2.5-coder:7b
export BBKIT_AI_BASE_URL="http://127.0.0.1:11434/v1"
export BBKIT_AI_MODEL="qwen2.5-coder:7b"

# Option B: llama.cpp server (any GGUF)
llama-server -m ~/models/qwen2.5-coder-7b-q4_k_m.gguf --port 8080

# Option C: LM Studio (start the local server, default port 1234)
export BBKIT_AI_BASE_URL="http://127.0.0.1:1234/v1"
export BBKIT_AI_MODEL="<model-name-from-lm-studio>"

bb ai-check          # verifies connection and lists models
```

Environment variables: `BBKIT_AI_BASE_URL`, `BBKIT_AI_MODEL`, `BBKIT_AI_API_KEY` (default
`local`), `BBKIT_AI_TIMEOUT` (default 180s), `BBKIT_AI_TEMPERATURE` (default 0.2).
If the server is unreachable, `bb ai` / `bb hunt` automatically fall back to the offline
deterministic analyzer, so the pipeline never breaks.

### Managed local model (one click in the app)

`bb models` (and the **AI & Models** tab) downloads the llama.cpp server runtime for your
platform from GitHub releases and a GGUF model from Hugging Face, then runs
`llama-server --host 127.0.0.1 --port 8080` in the background and points the brain at it:

```bash
bb models list
bb models runtime                 # llama-server for linux/win/macos/android-arm64
bb models download qwen2.5-coder-1.5b
bb models start qwen2.5-coder-1.5b
bb ai runs/example                # auto-detects the running local server
bb models stop
```

Models: `qwen2.5-coder-1.5b` (1.1 GB, default), `qwen2.5-coder-3b` (2.1 GB),
`qwen2.5-coder-7b` (4.7 GB). Files live under `~/.bbkit/models` and `~/.bbkit/llama`.

### How the agent loop works
1. `bb ai` builds a context pack from the run: counts, tool status, samples of
   `subs.txt` / `live.txt` / `urls.txt` / `nuclei.txt`, pre-extracted interesting URLs, scope.
2. The model replies with exactly one JSON object:
   - `{"action":"run","tool":"httpx","args":["-silent","-u","https://api.example.com"],"why":"..."}`
   - `{"action":"final","answer":"<markdown feedback>"`
3. Every `run` action is validated before execution:
   - tool must be in the follow-up allowlist (`httpx, nuclei, katana, gau, waybackurls, subfinder, assetfinder, dnsx, tlsx`)
   - hostnames/URLs in args must be inside scope; paths must stay inside the run directory
   - flags that redirect output or reconfigure the tool are rejected (`-o`, `-config`, `-update-templates`, …)
   - action budget (`--max-steps`, default 6); every action + output is logged to `ai/trace.jsonl`
   - `--no-actions` gives a static review with no tool execution
4. Final feedback is saved to `<run-dir>/AI-FEEDBACK.md` (with an evidence/actions footer)
   and the model/action metadata is recorded in `meta.json` under `"ai"`.

The system prompt is a professional bug-bounty analyst brief: authorized scope only,
evidence-first, no fabricated findings, confidence labels, manual verification steps, and a
"how to turn this into a paid report" section in the offline analyzer. It does not include
jailbreak instructions — the brain is a scoped tool-using analyst, not an unrestricted model.

### Offline analyzer
No LLM required. It summarises counts, nuclei severities, fingerprinted tech, groups URLs
into leads (parameters, auth/admin, API/docs, sensitive files, uploads, redirects, JS,
debug), lists manual checks per lead and the report-writing checklist. Same output file
`AI-FEEDBACK.md`.

## Tool catalog

`bb list` shows the full catalog (name, category, state). Categories:

- **recon**: subfinder, assetfinder, amass, dnsx, tlsx, cdncheck, alterx, uncover
- **probe**: httpx, httprobe
- **urls**: katana, gau, waybackurls, waymore, hakrawler, urlfinder, qsreplace, unfurl, gf, meg
- **fuzz**: ffuf, gobuster, feroxbuster, dirsearch, dirb
- **vuln**: nuclei, dalfox, sqlmap, arjun, wafw00f, nikto, whatweb, interactsh-client, notify, trufflehog, gitleaks
- **network**: nmap, masscan, naabu
- **utils**: jq

### How installation works
`bb install` picks the first usable method for the current platform:

1. **go** — `GOBIN=~/.bbkit/bin go install <pkg>` (most ProjectDiscovery/tomnomnom tools)
2. **pip** — installs into a managed venv at `~/.bbkit/venv` (sqlmap, dirsearch, arjun, wafw00f, waymore)
3. **cargo** — `CARGO_INSTALL_ROOT=~/.bbkit/cargo cargo install <crate>` (feroxbuster)
4. **system** — `apt`/`dnf`/`pacman`/`apk`/`pkg`/`brew`/`winget`/`scoop`/`choco` (nmap, jq, nikto, …); non-root Linux uses `sudo -n`
5. **release** — GitHub release asset matching OS/arch, extracted to `~/.bbkit/bin`

All bbkit-managed binaries land in `~/.bbkit/bin`, `~/.bbkit/venv/bin` or `~/.bbkit/cargo/bin`,
which the toolkit searches **before** `PATH`. A known shadowing case is handled: the Python
`httpx` CLI (shipped by some Python packages) is detected and ignored so `bb install httpx`
installs ProjectDiscovery's real binary. `bb doctor` reports shadowed binaries.

## Run directory layout

```
runs/example-20260101-120000/
├── meta.json        # target, scope, platform, steps, counts, ai metadata
├── summary.md       # deterministic recon summary
├── AI-FEEDBACK.md   # AI (or offline) analyst feedback
├── subs.txt         # subdomains
├── live.txt         # httpx results
├── live_urls.txt    # clean URL list extracted from live.txt
├── wayback.txt / gau.txt / katana.txt / urls.txt
├── nuclei.txt
├── logs/            # per-tool stdout/stderr
└── ai/              # trace.jsonl + step-N-<tool>.txt outputs
```

## Development

```bash
python3 -m unittest discover -s tests -v     # 31 tests, no network required
python3 -m bbkit doctor --json
```

Layout: `bbkit/{cli,platform,catalog,installer,runner,scope,recon,report,brain,ai,doctor,models,webui,util}.py`,
`android/` + `ios/` (Kivy graphical mobile app), `app_entry.py` (PyInstaller/standalone entry),
`scripts/` (installers, APK build, iSH setup, icon). `.github/workflows/release.yml` builds
the Windows `.exe`, macOS/Linux binaries and the Android APK and attaches them to the release.
The test suite (55 tests) includes a fake OpenAI-compatible server, a fake tool shim and a
local HTTP run of the web console API (recon, install, AI, scope, console, models).

## Legal / responsible use

Only test targets you are explicitly authorized to test through a bug bounty program's
published scope and rules. Stay inside scope, never access other users' data, avoid DoS and
destructive tests, and report privately. The toolkit's scope guard helps prevent accidents
but does not replace your own judgement — automation cannot authorize testing for you.
