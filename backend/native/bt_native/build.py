"""Build bt_native and install it into the Python running this script.

    python backend/native/bt_native/build.py                build and install
    python backend/native/bt_native/build.py --if-needed    only when the installed build is missing or older than the source
    python backend/native/bt_native/build.py --check        report only; exit 1 when a build is needed

`--if-needed` is what runs by itself: `.husky/post-merge` after a pull and
`dev_server.py` when the backend starts. It never builds from a linked git
worktree (one Python holds one build, so another branch's kernels would replace
the ones the main checkout runs), nor with NATIVE_BUILD=off in the environment.

Uses `python -m maturin` (so a maturin whose .exe is not on PATH still works);
installs maturin first when it is missing. Needs a Rust toolchain (rustup).
A backend started by dev_server.py picks the new build up by itself; any other
running process keeps the old one until it is restarted.
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
ROOT = os.path.dirname(BACKEND)
CURRENT = "rust"


def run(*args):
    print("+", " ".join(args), flush=True)
    subprocess.check_call(args, cwd=HERE)


def status():
    """native_ext.build_status() asked in a new process: this one may have
    imported the build it is about to replace."""
    out = subprocess.run([sys.executable, "-c", "import native_ext; print(native_ext.build_status())"],
                         cwd=BACKEND, capture_output=True, text=True)
    if out.returncode != 0:
        return "the check did not run: " + (out.stderr.strip().splitlines() or ["no output"])[-1]
    return out.stdout.strip()


def cargo_env():
    """cargo on PATH, or where rustup puts it (a shell opened before the install lacks it)."""
    if shutil.which("cargo") is None:
        home = os.path.join(os.path.expanduser("~"), ".cargo", "bin")
        if os.path.isdir(home):
            os.environ["PATH"] = home + os.pathsep + os.environ.get("PATH", "")
    return shutil.which("cargo") is not None


class OneAtATime:
    """A lock the system drops when its holder dies: a pull and a backend that is
    starting may both want to build. The second waits, then finds the work done."""

    def __enter__(self):
        os.makedirs(os.path.join(HERE, "target"), exist_ok=True)
        self.file = open(os.path.join(HERE, "target", ".build-lock"), "a+")
        if os.name == "nt":
            import msvcrt
            import time
            self.file.seek(0)
            while True:
                try:
                    msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.5)
        else:
            import fcntl
            fcntl.flock(self.file, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        self.file.close()


def build():
    if not cargo_env():
        sys.exit("cargo not found: install Rust from https://rustup.rs, then run this again.")
    try:
        import maturin  # noqa: F401
    except ImportError:
        run(sys.executable, "-m", "pip", "install", "maturin>=1.5,<2")
    dist = os.path.join(HERE, "dist")
    shutil.rmtree(dist, ignore_errors=True)
    run(sys.executable, "-m", "maturin", "build", "--release", "--out", dist)
    wheel = glob.glob(os.path.join(dist, "*.whl"))[0]
    run(sys.executable, "-m", "pip", "install", "--force-reinstall", "--no-deps", wheel)
    now = status()
    if now != CURRENT:
        sys.exit(f"bt_native was built but is not in use: {now}")
    print("bt_native: built, every kernel current", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--if-needed", action="store_true", help="build only when missing or older than the source")
    mode.add_argument("--check", action="store_true", help="report only; exit 1 when a build is needed")
    args = parser.parse_args()

    if args.check:
        now = status()
        print("bt_native:", "current" if now == CURRENT else now, flush=True)
        sys.exit(0 if now == CURRENT else 1)
    if not args.if_needed:
        with OneAtATime():
            build()
        return

    now = status()
    if now == CURRENT:
        return
    print("bt_native needs a build:", now, flush=True)
    if os.environ.get("NATIVE_BUILD", "").strip().lower() == "off":
        sys.exit("not built: NATIVE_BUILD=off")
    if os.path.isfile(os.path.join(ROOT, ".git")):
        sys.exit("not built: this is a linked git worktree and the build is shared by every checkout of this "
                 "Python. To build it from here on purpose: python backend/native/bt_native/build.py")
    with OneAtATime():
        if status() == CURRENT:   # whoever held the lock built it
            return
        print("building the Rust kernels (about a minute)...", flush=True)
        build()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"bt_native build failed (exit {exc.returncode}): see the output above.")
