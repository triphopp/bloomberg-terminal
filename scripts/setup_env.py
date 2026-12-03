"""Read / write keys in an env file for scripts/setup.sh — values never printed.

    python scripts/setup_env.py status FILE KEY [KEY ...]   ->  "KEY<TAB>set|empty" per key
    python scripts/setup_env.py write  FILE  < lines "KEY=VALUE"
    python scripts/setup_env.py tidy   FILE                 ->  fix `KEY=   # note` (see tidy)

`write` replaces an active `KEY=` line, else puts the key right under a
commented `# KEY=` template line, else appends it at the end. Every other line,
comment and line ending is kept. The file is replaced atomically and, on
macOS / Linux, left readable by this user only (it holds secrets).
"""
from __future__ import annotations

import os
import re
import sys
import tempfile

KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def active_value(line: str, key: str) -> str | None:
    """The value of `key` if `line` sets it (dotenv rules for an unquoted # comment)."""
    m = re.match(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=(.*)$", line)
    if not m:
        return None
    raw = m.group(1).strip()
    if raw[:1] in ("'", '"'):
        end = raw.find(raw[0], 1)
        return raw[1:end] if end > 0 else raw[1:]
    return re.split(r"\s+#", raw, maxsplit=1)[0].strip() if not raw.startswith("#") else ""


def quote(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_\-./:@+=,]*", value):
        return value
    if "'" not in value:
        return f"'{value}'"  # single quotes: dotenv takes the text as is
    if '"' not in value and "\\" not in value:
        return f'"{value}"'
    raise SystemExit("a value holding both quote kinds cannot be written safely; edit the file by hand")


def read(path: str) -> tuple[list[str], str]:
    if not os.path.exists(path):
        return [], "\n"
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    eol = "\r\n" if "\r\n" in text else "\n"
    return text.splitlines(), eol


def status(path: str, keys: list[str]) -> None:
    lines, _ = read(path)
    for key in keys:
        value = None
        for line in lines:
            v = active_value(line, key)
            if v is not None:
                value = v
        print(f"{key}\t{'set' if value else 'empty'}")


def write(path: str, pairs: list[tuple[str, str]]) -> None:
    lines, eol = read(path)
    for key, value in pairs:
        new = f"{key}={quote(value)}"
        hits = [i for i, line in enumerate(lines) if active_value(line, key) is not None]
        if hits:
            lines[hits[-1]] = new
            continue
        template = [i for i, line in enumerate(lines) if re.match(rf"^\s*#\s*{re.escape(key)}=", line)]
        if template:
            lines.insert(template[0] + 1, new)
        else:
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(new)
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".env.setup-")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(eol.join(lines) + eol)
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


EMPTY_WITH_COMMENT = re.compile(r"^(\s*(?:export\s+)?[A-Z][A-Z0-9_]*\s*=)\s+#\s?(.*)$")


def tidy(path: str) -> int:
    """`KEY=   # note` -> `# note` above `KEY=`. python-dotenv reads the first as
    the value "# note" (a truthy fake key); the template is written that way."""
    lines, eol = read(path)
    out, fixed = [], 0
    for line in lines:
        m = EMPTY_WITH_COMMENT.match(line)
        if m:
            out += [f"# {m.group(2).rstrip()}", m.group(1).rstrip()]
            fixed += 1
        else:
            out.append(line)
    if fixed:
        folder = os.path.dirname(os.path.abspath(path))
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".env.setup-")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(eol.join(out) + eol)
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    return fixed


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("status", "write", "tidy"):
        print(__doc__, file=sys.stderr)
        return 2
    cmd, path = argv[0], argv[1]
    if cmd == "status":
        status(path, argv[2:])
        return 0
    if cmd == "tidy":
        n = tidy(path)
        print(f"tidied {n} empty key(s) carrying an inline comment in {path}" if n else f"{path}: nothing to tidy")
        return 0
    pairs = []
    for raw in sys.stdin.read().splitlines():
        key, sep, value = raw.partition("=")
        if not sep or not KEY_RE.match(key) or not value:
            continue
        pairs.append((key, value.strip()))
    write(path, pairs)
    print(f"wrote {len(pairs)} key(s) to {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
