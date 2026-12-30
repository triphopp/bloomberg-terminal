#!/bin/sh
# Runs backend/native/bt_native/build.py with the Python that runs the backend:
# .venv at the repo root (macOS / Linux), else the one on PATH. For the git hooks.
#   sh scripts/native-build.sh --if-needed | --check
cd "$(dirname "$0")/.." || exit 1
if [ -x .venv/bin/python ]; then
  exec .venv/bin/python backend/native/bt_native/build.py "$@"
fi
for py in python python3; do
  if "$py" -c "import fastapi" >/dev/null 2>&1; then
    exec "$py" backend/native/bt_native/build.py "$@"
  fi
done
echo "bt_native not checked: no Python with the backend's packages (bash scripts/setup.sh)"
exit 1
