#!/usr/bin/env bash
# setup.sh — set up this checkout on a machine in one go.
#
#   bash scripts/setup.sh            install what is missing, then ask for API keys
#   bash scripts/setup.sh --check    report only: install nothing, ask nothing
#   bash scripts/setup.sh --keys     only the API-key step
#
# Steps (each one skips itself when already done, so it is safe to run again,
# e.g. after a `git pull`):
#   1. tools      git · Node >= 20.9 · Python >= 3.11 · Rust (rustup)
#                 macOS: Homebrew + Xcode Command Line Tools · Windows: winget
#   2. python     backend/requirements.txt — macOS/Linux into .venv/ at the repo
#                 root (Homebrew's Python refuses system-wide pip), Windows into
#                 the Python on PATH (the one ceres.exe starts)
#   3. node       npm install
#   4. rust       the backend's Rust kernels, backend/native/bt_native (rebuilt when its source changed)
#                 + the live-quote + news-feed sidecar ceres-stream, backend/native/ceres_stream (same)
#   5. env files  .env.local + backend/.env from their templates (npm run doctor:fix)
#   6. API keys   asked one by one, typed hidden, written to backend/.env only
#   7. frontend   npm run build (asked; the Windows launcher serves the build)
#
# Nothing is installed without a yes (--yes answers yes to everything except
# the key prompts). Keys are never printed, logged or sent anywhere by this
# script; backend/.env is gitignored and left readable by you only.
#
# Flags: --yes  --check  --keys  --no-keys  --all-keys (re-ask keys already set)
#        --no-rust  --no-build  --system-python (macOS/Linux: no .venv)

set -o pipefail   # no -u: macOS bash 3.2 calls an empty array unbound

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

YES=0 CHECK=0 KEYS_ONLY=0 NO_KEYS=0 ALL_KEYS=0 NO_RUST=0 NO_BUILD=0 SYSTEM_PY=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y) YES=1 ;;
    --check) CHECK=1 ;;
    --keys) KEYS_ONLY=1 ;;
    --no-keys) NO_KEYS=1 ;;
    --all-keys) ALL_KEYS=1 ;;
    --no-rust) NO_RUST=1 ;;
    --no-build) NO_BUILD=1 ;;
    --system-python) SYSTEM_PY=1 ;;
    -h|--help) sed -n '2,27p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $arg (see --help)"; exit 2 ;;
  esac
done

if [ -t 1 ]; then
  B=$'\033[1m' G=$'\033[32m' Y=$'\033[33m' R=$'\033[31m' C=$'\033[36m' N=$'\033[0m'
else
  B="" G="" Y="" R="" C="" N=""
fi
step() { printf '\n%s== %s ==%s\n' "$B" "$1" "$N"; }
ok()   { printf '  %s[ok]%s %s\n' "$G" "$N" "$1"; }
warn() { printf '  %s[!!]%s %s\n' "$Y" "$N" "$1"; WARNINGS+=("$1"); }
fail() { printf '  %s[xx]%s %s\n' "$R" "$N" "$1"; FAILURES+=("$1"); }
info() { printf '       %s\n' "$1"; }
WARNINGS=() FAILURES=()

INTERACTIVE=0
[ -t 0 ] && INTERACTIVE=1
[ "${SETUP_ASSUME_TTY:-}" = 1 ] && INTERACTIVE=1   # tests: answers piped on stdin

# confirm "question" -> 0 on yes. --yes says yes; --check and no terminal say no.
confirm() {
  [ "$CHECK" = 1 ] && return 1
  [ "$YES" = 1 ] && return 0
  [ "$INTERACTIVE" = 1 ] || return 1
  local reply
  read -r -p "  $1 [y/N] " reply
  [[ "$reply" =~ ^[Yy] ]]
}

# run_install "what" cmd... — asks, runs, reports.
run_install() {
  local what="$1"; shift
  if [ "$CHECK" = 1 ]; then warn "$what missing — would run: $*"; return 1; fi
  if confirm "Install $what?  ($*)"; then
    if "$@"; then ok "$what installed"; return 0; fi
    fail "$what: install command failed ($*)"; return 1
  fi
  warn "$what not installed (skipped)"; return 1
}

# version_ge "20.11.1" "20.9" -> 0 when the first is at least the second.
version_ge() {
  local IFS=.
  local -a a=($1) b=($2)
  for i in 0 1 2; do
    local x=${a[i]:-0} y=${b[i]:-0}
    x=${x%%[!0-9]*} y=${y%%[!0-9]*}
    (( 10#${x:-0} > 10#${y:-0} )) && return 0
    (( 10#${x:-0} < 10#${y:-0} )) && return 1
  done
  return 0
}

case "$(uname -s)" in
  Darwin) OS=mac ;;
  Linux) OS=linux ;;
  MINGW*|MSYS*|CYGWIN*) OS=windows ;;
  *) OS=other ;;
esac

NODE_MIN=20.9
PY_MIN=3.11

# ── 1. tools ──────────────────────────────────────────────────────────────────
have() { command -v "$1" >/dev/null 2>&1; }

find_python() {
  local cmd order="python3 python py"
  # Windows: `python` is what ceres.exe starts; python3 may be the Store stub.
  [ "$OS" = windows ] && order="python py python3"
  for cmd in $order; do
    if have "$cmd" && "$cmd" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      echo "$cmd"; return 0
    fi
  done
  return 1
}

load_cargo_env() {
  # rustup puts cargo in ~/.cargo/bin; a shell opened before the install lacks it.
  [ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"
  if [ "$OS" = windows ] && [ -d "$USERPROFILE/.cargo/bin" ]; then
    PATH="$(cygpath -u "$USERPROFILE")/.cargo/bin:$PATH"
  fi
  return 0
}

install_brew() {
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || return 1
  for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    [ -x "$b" ] && eval "$("$b" shellenv)" && return 0
  done
  return 1
}

pkg_install() {  # pkg_install <what> <brew> <apt> <dnf> <winget id>
  local what="$1" brew="$2" apt="$3" dnf="$4" wg="$5"
  case "$OS" in
    mac)
      if ! have brew; then
        run_install "Homebrew (needed for $what)" install_brew || return 1
      fi
      run_install "$what" brew install $brew ;;
    linux)
      if have apt-get; then run_install "$what" sudo apt-get install -y $apt
      elif have dnf; then run_install "$what" sudo dnf install -y $dnf
      else warn "$what missing — install it with your package manager"; return 1; fi ;;
    windows)
      if have winget; then
        run_install "$what" winget install -e --id "$wg" --accept-source-agreements --accept-package-agreements \
          && WINDOWS_REOPEN=1
      else warn "$what missing — install it from its website (no winget here)"; return 1; fi ;;
    *) warn "$what missing — install it by hand"; return 1 ;;
  esac
}

check_tools() {
  step "1/7 tools ($OS)"
  WINDOWS_REOPEN=0

  have git && ok "git $(git --version | awk '{print $3}')" || fail "git missing"

  if [ "$OS" = mac ]; then
    if xcode-select -p >/dev/null 2>&1; then ok "Xcode Command Line Tools"
    else run_install "Xcode Command Line Tools (compilers for Rust/Python wheels)" xcode-select --install \
      && info "finish the dialog that opened, then run this script again"; fi
  fi

  local v
  if have node && v=$(node -p 'process.versions.node' 2>/dev/null) && version_ge "$v" "$NODE_MIN"; then
    ok "node $v · npm $(npm -v 2>/dev/null)"
  else
    [ -n "${v:-}" ] && warn "node $v is older than $NODE_MIN (Next 16)"
    pkg_install "Node.js LTS" node nodejs nodejs OpenJS.NodeJS.LTS
    [ "$OS" = linux ] && have apt-get && info "Ubuntu/Debian's nodejs is often too old: https://nodejs.org/en/download (NodeSource / nvm)"
  fi

  if PY=$(find_python); then
    ok "python $("$PY" -c 'import platform; print(platform.python_version())') ($PY)"
  else
    pkg_install "Python 3.12" python@3.12 "python3 python3-venv python3-pip" "python3 python3-pip" Python.Python.3.12
    PY=$(find_python) || PY=""
  fi

  if [ "$NO_RUST" = 0 ]; then
    load_cargo_env
    if have cargo; then ok "rust $(rustc --version 2>/dev/null | awk '{print $2}') (cargo)"
    else
      case "$OS" in
        windows) pkg_install "Rust (rustup)" "" "" "" Rustlang.Rustup
                 info "Rust on Windows also needs the MSVC build tools; rustup-init offers them on first run" ;;
        *) run_install "Rust (rustup, into ~/.cargo)" sh -c "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal" ;;
      esac
      load_cargo_env
      have cargo && ok "rust ready"
    fi
  fi

  # Optional: the monthly fund fact sheet (backend/fact_sheet) is typeset by XeLaTeX with
  # Laksaman (TLWG, Thai) + Times New Roman. Not installed here — a TeX distribution is
  # gigabytes; without it the fact sheet is skipped and everything else runs.
  if have xelatex; then
    if have kpsewhich && kpsewhich Laksaman.otf >/dev/null 2>&1; then ok "xelatex + Laksaman (fact sheet)"
    else warn "xelatex found but not the Laksaman font — install the TeX package fonts-tlwg (MiKTeX: on first use; TeX Live: tlmgr install fonts-tlwg)"; fi
  else
    info "xelatex not found — the monthly fact sheet is off (optional: MiKTeX on Windows, MacTeX on macOS, texlive-xetex on Linux)"
  fi

  if [ "$WINDOWS_REOPEN" = 1 ]; then
    warn "Windows: close this terminal, open a new Git Bash (so PATH has the new tools) and run this script again"
  fi
}

# ── 2. python packages ────────────────────────────────────────────────────────
setup_python() {
  step "2/7 python packages"
  if [ -z "${PY:-}" ]; then fail "no Python >= $PY_MIN — skipped"; return; fi
  if [ "$OS" != windows ] && [ "$SYSTEM_PY" = 0 ]; then
    if [ -x "$ROOT/.venv/bin/python" ]; then
      ok ".venv exists"
    elif [ "$CHECK" = 1 ]; then
      warn ".venv missing — would run: $PY -m venv .venv"
    elif confirm "Create .venv (Python environment for the backend) at the repo root?"; then
      "$PY" -m venv "$ROOT/.venv" && ok ".venv created" || { fail "python -m venv failed (Debian/Ubuntu: apt install python3-venv)"; return; }
    fi
    [ -x "$ROOT/.venv/bin/python" ] && PY="$ROOT/.venv/bin/python"
  fi
  BACKEND_PY="$PY"
  # A pull can add a requirement: ask pip (offline when all is installed) what it would add.
  local missing=""
  if "$PY" -c 'import fastapi, uvicorn, yfinance, scipy, pandas, dotenv' >/dev/null 2>&1; then
    missing=$("$PY" -m pip install --dry-run -r backend/requirements.txt 2>/dev/null | sed -n 's/^Would install //p')
    if [ -z "$missing" ]; then ok "backend/requirements.txt satisfied ($PY)"; return; fi
  else
    missing="the backend's packages (fastapi, pandas, …)"
  fi
  if [ "$CHECK" = 1 ]; then warn "python: would pip install $missing"; return; fi
  if confirm "pip install -r backend/requirements.txt into $PY? (adds: $missing)"; then
    "$PY" -m pip install -q --upgrade pip >/dev/null 2>&1
    if "$PY" -m pip install -r backend/requirements.txt; then ok "python packages installed"
    else fail "pip install failed — see the output above"; fi
  else
    warn "python packages not installed"
  fi
}

# ── 3. node packages ──────────────────────────────────────────────────────────
setup_node() {
  step "3/7 node packages"
  if ! have npm; then fail "npm missing — skipped"; return; fi
  # npm ls exits non-zero when a package is missing or does not match package.json.
  if [ -d node_modules ] && npm ls --depth=0 >/dev/null 2>&1; then
    ok "node_modules matches package.json"; return
  fi
  if [ "$CHECK" = 1 ]; then warn "node: would run npm install (node_modules missing or out of date)"; return; fi
  if confirm "npm install (node_modules is missing or out of date)?"; then
    npm install --no-audit --no-fund && ok "node packages installed" || fail "npm install failed"
  else
    warn "node packages not installed"
  fi
}

# ── 4. rust kernels + sidecar ─────────────────────────────────────────────────
# Every kernel in src/, not one caller's: a build from before a pull still has a current `iv`.
native_status() {
  (cd backend && "$BACKEND_PY" -c 'import native_ext; print(native_ext.build_status())' 2>/dev/null) || echo "unknown (the check did not run)"
}

setup_rust() {
  step "4/7 rust (backend/native: bt_native kernels, ceres-stream sidecar)"
  if [ "$NO_RUST" = 1 ]; then warn "rust skipped (--no-rust): the backend needs its Rust kernels; the Python copies that stand in today are being removed"; return; fi
  setup_bt_native
  setup_stream
}

setup_bt_native() {
  if [ -z "${BACKEND_PY:-}" ]; then fail "no Python — skipped"; return; fi
  local status; status=$(native_status)
  if [ "$status" = rust ]; then ok "bt_native installed and current"; return; fi
  info "now: $status"
  if ! have cargo; then fail "cargo missing — bt_native cannot be built (install Rust, step 1), and the backend needs it"; return; fi
  if confirm "Build the Rust kernels (about a minute the first time)?"; then
    if "$BACKEND_PY" backend/native/bt_native/build.py; then
      status=$(native_status)
      [ "$status" = rust ] && ok "bt_native built — a backend with auto-reload picks it up, else restart it" || fail "bt_native built but not in use: $status"
    else
      fail "bt_native build failed — see the output above"
    fi
  else
    fail "bt_native not built — run: $BACKEND_PY backend/native/bt_native/build.py"
  fi
}

# The live-quote sidecar is optional: without it /api/stream/* use the Python
# backend's own routes. Built when missing or older than its source.
stream_exe() {
  local exe=backend/native/ceres_stream/target/release/ceres-stream
  [ "$OS" = windows ] && exe="$exe.exe"
  printf '%s' "$exe"
}

stream_status() {
  local exe; exe=$(stream_exe)
  [ -f "$exe" ] || { echo "not built"; return; }
  if [ -n "$(find backend/native/ceres_stream/src backend/native/ceres_stream/Cargo.toml               backend/native/ceres_stream/Cargo.lock backend/feed_hosts.json -newer "$exe" 2>/dev/null | head -1)" ]; then
    echo "older than its source"
  else
    echo current
  fi
}

setup_stream() {
  local status; status=$(stream_status)
  if [ "$status" = current ]; then ok "ceres-stream built and current"; return; fi
  info "ceres-stream (live-quote sidecar): $status"
  if ! have cargo; then warn "cargo missing — live quotes come from the Python backend"; return; fi
  if confirm "Build the live-quote sidecar ceres-stream (about a minute the first time)?"; then
    if (cd backend/native/ceres_stream && cargo build --release --quiet); then
      ok "ceres-stream built — tray Restart servers (or rerun npm run dev:all) to use it"
    else
      fail "ceres-stream build failed — live quotes come from the Python backend"
    fi
  else
    warn "ceres-stream not built — live quotes come from the Python backend"
  fi
}

# ── 5. env files ──────────────────────────────────────────────────────────────
setup_env_files() {
  step "5/7 env files (.env.local, backend/.env)"
  if ! have node; then fail "node missing — skipped"; return; fi
  if [ "$CHECK" = 1 ]; then node scripts/env-doctor.mjs; return; fi
  node scripts/env-doctor.mjs --fix
  [ -n "${BACKEND_PY:-${PY:-}}" ] && [ -f backend/.env ] && "${BACKEND_PY:-$PY}" scripts/setup_env.py tidy backend/.env | sed 's/^/       /'
  if [ "$OS" != windows ] && [ -f backend/.env ]; then chmod 600 backend/.env .env.local 2>/dev/null; fi
}

# ── 6. API keys ───────────────────────────────────────────────────────────────
# KEY|group|what it unlocks|where to get it
KEYS=(
  "FRED_API_KEY|required|macro, rates, credit (TAIL, BOND, CAL)|https://fred.stlouisfed.org/docs/api/api_key.html"
  "DEEPSEEK_API_KEY|recommended|ASK — the question box in every view|https://platform.deepseek.com/api_keys"
  "TAVILY_API_KEY|recommended|ASK web search (free 1,000/month)|https://app.tavily.com"
  "BRAVE_API_KEY|recommended|ASK web search, second engine (free plan)|https://api-dashboard.search.brave.com"
  "EIA_API_KEY|recommended|TAIL oil balance (without it: DEMO_KEY, 10 calls/h)|https://www.eia.gov/opendata/register.php"
  "ANTHROPIC_API_KEY|optional|ASK with Claude|https://console.anthropic.com/"
  "OPENAI_API_KEY|optional|ASK with OpenAI|https://platform.openai.com/api-keys"
  "GEMINI_API_KEY|optional|ASK with Gemini|https://aistudio.google.com/apikey"
  "OPENROUTER_API_KEY|optional|ASK through OpenRouter|https://openrouter.ai/keys"
  "GROQ_API_KEY|optional|ASK with Groq|https://console.groq.com/keys"
  "FISCAL_AI_API_KEY|optional|Fiscal.ai fundamentals (free trial)|https://docs.fiscal.ai/docs/guides/free-trial"
  "ALPHA_VANTAGE_API_KEY|optional|market data fallback|https://www.alphavantage.co/support/#api-key"
  "WEBULL_APP_KEY|optional|MKT → STRUCTURE → DEPTH (Webull TH OpenAPI)|Webull Thailand website → OpenAPI"
  "WEBULL_APP_SECRET|optional|pairs with WEBULL_APP_KEY — same on every machine|Webull Thailand website → OpenAPI"
  "GOOGLE_CALENDAR_CLIENT_ID|optional|CAL → GOOGLE (steps in backend/.env.example)|https://console.cloud.google.com"
  "GOOGLE_CALENDAR_CLIENT_SECRET|optional|pairs with the client id|https://console.cloud.google.com"
  "SEC2_API_KEY|optional|SEC Thailand fund / bond / One Report|https://secopendata.sec.or.th/"
  "BOT_IR_TOKEN|optional|Bank of Thailand interest rates|https://apportal.bot.or.th/"
  "BOT_FX_TOKEN|optional|Bank of Thailand exchange rates|https://apportal.bot.or.th/"
  "BOT_STATS_TOKEN|optional|Bank of Thailand statistics|https://apportal.bot.or.th/"
  "BOT_API_TOKEN|optional|Bank of Thailand bond auctions|https://apportal.bot.or.th/"
  "BINANCE_API_KEY|optional|crypto order footprint (read-only key)|https://www.binance.com/en/my/settings/api-management"
  "ALPACA_API_KEY_ID|optional|US stock trades / quotes from the SIP (order flow, dark-pool prints)|https://app.alpaca.markets → Paper → API Keys"
  "ALPACA_API_SECRET_KEY|optional|pairs with ALPACA_API_KEY_ID|https://app.alpaca.markets → Paper → API Keys"
)

warn_required() {
  local entry k g
  for entry in "${KEYS[@]}"; do
    IFS='|' read -r k g _ _ <<<"$entry"
    [ "$g" = required ] && [ "$(state_of "$k")" != set ] && warn "$k (required) is empty — bash scripts/setup.sh --keys"
  done
  return 0
}

state_of() { printf '%s\n' "$STATES" | awk -F'\t' -v k="$1" '$1 == k { s = $2 } END { print (s ? s : "empty") }'; }

setup_keys() {
  step "6/7 API keys → backend/.env"
  local envpy="${BACKEND_PY:-${PY:-}}"
  if [ -z "$envpy" ]; then fail "no Python — cannot read backend/.env"; return; fi
  if [ ! -f backend/.env ]; then
    if [ "$CHECK" = 1 ] || ! have node; then warn "backend/.env missing"; return; fi
    node scripts/env-doctor.mjs --fix >/dev/null; "$envpy" scripts/setup_env.py tidy backend/.env >/dev/null
  fi

  local names=() entry
  for entry in "${KEYS[@]}"; do names+=("${entry%%|*}"); done
  # "KEY<TAB>set|empty" lines, looked up by state_of (bash 3.2 has no assoc arrays).
  STATES=$("$envpy" scripts/setup_env.py status backend/.env "${names[@]}")
  local k

  local set_count=0 total=${#KEYS[@]}
  for k in "${names[@]}"; do [ "$(state_of "$k")" = set ] && set_count=$((set_count + 1)); done
  ok "$set_count of $total known keys are set"

  if [ "$NO_KEYS" = 1 ] || [ "$CHECK" = 1 ]; then warn_required; return; fi
  if [ "$INTERACTIVE" = 0 ]; then
    info "no terminal — keys not asked (edit backend/.env, or run: bash scripts/setup.sh --keys)"
    warn_required; return
  fi

  echo "  Paste each key and press Enter (typing is hidden). Enter alone = skip."
  local ask_optional=0
  local pending="" group what url value want
  for group in required recommended optional; do
    if [ "$group" = optional ]; then
      confirm "Also go through the optional keys (other ASK models, Webull, Google Calendar, Thai sources …)?" && ask_optional=1
      [ "$ask_optional" = 1 ] || break
    fi
    for entry in "${KEYS[@]}"; do
      IFS='|' read -r k g what url <<<"$entry"
      [ "$g" = "$group" ] || continue
      if [ "$(state_of "$k")" = set ] && [ "$ALL_KEYS" = 0 ]; then continue; fi
      printf '\n  %s%s%s  (%s) — %s\n  get it: %s\n' "$C" "$k" "$N" "$g" "$what" "$url"
      [ "$(state_of "$k")" = set ] && info "already set; typing a new one replaces it"
      value=""
      IFS= read -r -s -p "  $k: " value; echo
      value="${value#"${value%%[![:space:]]*}"}"; value="${value%"${value##*[![:space:]]}"}"
      if [ -n "$value" ]; then
        pending+="$k=$value"$'\n'
        printf '  %s[ok]%s %s taken (%d characters)\n' "$G" "$N" "$k" "${#value}"
      fi
    done
  done
  value=""
  if [ -n "$pending" ]; then
    printf '%s' "$pending" | "$envpy" scripts/setup_env.py write backend/.env | sed 's/^/       /'
    pending=""
    [ "$OS" != windows ] && chmod 600 backend/.env
    info "a running backend reads backend/.env at start-up: restart it (ASK keys are read per question)"
  else
    info "no key changed"
  fi
  STATES=$("$envpy" scripts/setup_env.py status backend/.env "${names[@]}")
  warn_required
}

# ── 7. frontend build ─────────────────────────────────────────────────────────
setup_build() {
  step "7/7 frontend build"
  if [ "$NO_BUILD" = 1 ]; then info "skipped (--no-build)"; return; fi
  if [ -f .next/BUILD_ID ] && [ .next/BUILD_ID -nt package-lock.json ]; then
    ok ".next build exists (npm run build again after pulling UI changes)"
    return
  fi
  local why="ceres.exe serves this build (next start, ~110 MB instead of ~1.2 GB for next dev)"
  [ "$OS" = windows ] || why="only needed for 'npm start'; 'npm run dev' / 'ceres start' do not use it"
  info "$why"
  if confirm "npm run build now (2–4 minutes)?"; then
    npm run build && ok "frontend built" || fail "npm run build failed"
  else
    info "skipped"
  fi
}

# ── run ───────────────────────────────────────────────────────────────────────
printf '%sceres — setup%s  (%s)\n' "$B" "$N" "$ROOT"
[ "$CHECK" = 1 ] && echo "  --check: report only, nothing is installed or written"

if [ "$KEYS_ONLY" = 1 ]; then
  BACKEND_PY=""
  [ -x "$ROOT/.venv/bin/python" ] && BACKEND_PY="$ROOT/.venv/bin/python"
  PY=$(find_python) || PY=""
  BACKEND_PY=${BACKEND_PY:-$PY}
  setup_keys
else
  check_tools
  BACKEND_PY="${PY:-}"
  setup_python
  setup_node
  setup_rust
  setup_env_files
  setup_keys
  setup_build
fi

step "summary"
if [ "${#FAILURES[@]}" -eq 0 ] && [ "${#WARNINGS[@]}" -eq 0 ]; then
  ok "everything is in place"
else
  for f in "${FAILURES[@]}"; do printf '  %s[xx]%s %s\n' "$R" "$N" "$f"; done
  for w in "${WARNINGS[@]}"; do printf '  %s[!!]%s %s\n' "$Y" "$N" "$w"; done
fi
echo
echo "  Start it:"
case "$OS" in
  windows) echo "    start.bat                      (tray launcher, both servers, logs in logs\\)" ;;
  *)
    [ -x "$ROOT/.venv/bin/python" ] && echo "    source .venv/bin/activate      (the backend's Python, for npm scripts)"
    echo "    npm run dev:no-ollama          (backend :9317 + frontend :9318 in this terminal)"
    echo "    bash scripts/install.sh        (once: adds 'ceres start|stop|status|logs')" ;;
esac
echo "    open http://ceres.localhost:9318"
[ "${#FAILURES[@]}" -eq 0 ]
