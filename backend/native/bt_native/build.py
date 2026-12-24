"""Build bt_native and install it into the Python running this script.

    python backend/native/bt_native/build.py

Uses `python -m maturin` (so a maturin whose .exe is not on PATH still works);
installs maturin first when it is missing. Needs a Rust toolchain (rustup).
Restart the backend afterwards: a running process keeps the old build.
"""
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def run(*args):
    print("+", " ".join(args), flush=True)
    subprocess.check_call(args, cwd=HERE)


def main():
    if shutil.which("cargo") is None:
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
    run(sys.executable, "-c", "import bt_native; print('bt_native', bt_native.SOURCE_HASH, 'iv kernel', bt_native.iv.KERNEL_VERSION, 'gex kernel', bt_native.gex.KERNEL_VERSION, 'svi kernel', bt_native.svi.KERNEL_VERSION, 'tape kernel', bt_native.tape.KERNEL_VERSION, 'paths kernel', bt_native.paths.KERNEL_VERSION, 'hmm kernel', bt_native.hmm.KERNEL_VERSION, 'acct kernel', bt_native.acct.KERNEL_VERSION, 'book kernel', bt_native.book.KERNEL_VERSION, 'symsearch kernel', bt_native.symsearch.KERNEL_VERSION, 'sip kernel', bt_native.sip.KERNEL_VERSION, 'evstudy kernel', bt_native.evstudy.KERNEL_VERSION, 'rolling kernel', bt_native.rolling.KERNEL_VERSION, 'signals kernel', bt_native.signals.KERNEL_VERSION, 'rotation kernel', bt_native.rotation.KERNEL_VERSION, 'riskline kernel', bt_native.riskline.KERNEL_VERSION)")


if __name__ == "__main__":
    main()
