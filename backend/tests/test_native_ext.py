"""native_ext.load: when a Rust kernel is used and when numpy runs instead.

No build needed: the crate is faked, the source hash is computed over a
temporary src/ folder.
"""
import types

import pytest

import native_ext


def fake_crate(source_hash, **kernels):
    crate = types.SimpleNamespace(SOURCE_HASH=source_hash)
    for name, version in kernels.items():
        setattr(crate, name, types.SimpleNamespace(KERNEL_VERSION=version))
    return crate


def use(monkeypatch, crate, src_dir):
    def import_crate():
        if crate is None:
            raise ImportError("bt_native")
        return crate
    monkeypatch.setattr(native_ext, "_import_crate", import_crate)
    monkeypatch.setattr(native_ext, "SOURCES", src_dir)


def write_sources(folder, files):
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return folder


def test_hash_ignores_line_endings_and_sees_edits_and_new_files(tmp_path):
    lf = write_sources(tmp_path / "lf", {"lib.rs": b"a\nb\n", "iv.rs": b"x\n"})
    crlf = write_sources(tmp_path / "crlf", {"lib.rs": b"a\r\nb\r\n", "iv.rs": b"x\r\n"})
    edited = write_sources(tmp_path / "edited", {"lib.rs": b"a\nc\n", "iv.rs": b"x\n"})
    added = write_sources(tmp_path / "added", {"lib.rs": b"a\nb\n", "iv.rs": b"x\n", "risk.rs": b""})
    assert native_ext.source_hash(lf) == native_ext.source_hash(crlf)
    assert native_ext.source_hash(lf) != native_ext.source_hash(edited)
    assert native_ext.source_hash(lf) != native_ext.source_hash(added)
    assert native_ext.source_hash(tmp_path / "missing") is None


def test_a_current_build_is_used(monkeypatch, tmp_path):
    src = write_sources(tmp_path / "src", {"lib.rs": b"x"})
    use(monkeypatch, fake_crate(native_ext.source_hash(src), iv=2), src)
    module, status = native_ext.load("iv", 2)
    assert status == "rust" and module.KERNEL_VERSION == 2


def test_numpy_runs_when_the_build_is_missing_wrong_or_stale(monkeypatch, tmp_path):
    src = write_sources(tmp_path / "src", {"lib.rs": b"x"})
    current = native_ext.source_hash(src)

    use(monkeypatch, None, src)
    assert native_ext.load("iv", 2) == (None, f"not installed ({native_ext.REBUILD_HINT})")

    use(monkeypatch, fake_crate(current, iv=1), src)
    module, status = native_ext.load("iv", 2)
    assert module is None and "version 1 != 2" in status

    use(monkeypatch, fake_crate(current, iv=2), src)
    module, status = native_ext.load("risk", 1)
    assert module is None and "no 'risk' kernel" in status

    use(monkeypatch, fake_crate("0" * 16, iv=2), src)
    module, status = native_ext.load("iv", 2)
    assert module is None and "older source" in status


def test_without_sources_the_hash_is_not_checked(monkeypatch, tmp_path):
    # An installed wheel used outside the repo has no src/ to compare with.
    use(monkeypatch, fake_crate("anything", iv=2), tmp_path / "no-src")
    assert native_ext.load("iv", 2)[1] == "rust"


def per_kernel_crate(hashes, **kernels):
    crate = fake_crate("whole-hash-not-used", **kernels)
    crate.KERNEL_SOURCE_HASHES = hashes
    return crate


def test_an_edit_to_one_kernel_leaves_the_others_on_rust(monkeypatch, tmp_path):
    src = write_sources(tmp_path / "src", {"lib.rs": b"x", "iv.rs": b"iv\n", "gex.rs": b"gex\n"})
    built = {k: native_ext.kernel_hash(k, src) for k in ("iv", "gex")}
    use(monkeypatch, per_kernel_crate(built, iv=2, gex=1), src)
    assert native_ext.load("iv", 2)[1] == native_ext.load("gex", 1)[1] == "rust"

    (src / "lib.rs").write_bytes(b"lib edited")          # registers kernels only
    assert native_ext.load("iv", 2)[1] == "rust"

    (src / "gex.rs").write_bytes(b"gex edited\n")
    assert native_ext.load("iv", 2)[1] == "rust"
    module, status = native_ext.load("gex", 1)
    assert module is None and "older source" in status and "gex.rs" in status


def test_the_kernel_hash_ignores_line_endings_and_acct_covers_bt_core(tmp_path):
    lf = write_sources(tmp_path / "lf", {"acct.rs": b"a\nb\n"})
    crlf = write_sources(tmp_path / "crlf", {"acct.rs": b"a\r\nb\r\n"})
    core = write_sources(tmp_path / "core", {"nav.rs": b"n\n"})
    assert native_ext.kernel_hash("acct", lf) == native_ext.kernel_hash("acct", crlf)
    with_core = native_ext.kernel_hash("acct", lf, core)
    assert with_core != native_ext.kernel_hash("acct", lf)
    (core / "nav.rs").write_bytes(b"n edited\n")
    assert native_ext.kernel_hash("acct", lf, core) != with_core
    assert native_ext.kernel_hash("missing", lf) is None


def test_a_kernel_is_stale_only_when_the_core_sources_it_uses_change(tmp_path):
    src = write_sources(tmp_path / "src", {"iv.rs": b"i\n", "book.rs": b"b\n", "gex.rs": b"g\n"})
    core = write_sources(tmp_path / "core", {"nav.rs": b"n\n", "option_model.rs": b"o\n"})

    def hashes():
        return {k: native_ext.kernel_hash(k, src, core) for k in ("iv", "book", "gex")}
    first = hashes()
    (core / "nav.rs").write_bytes(b"n edited\n")
    second = hashes()
    assert [k for k in first if first[k] != second[k]] == ["book"]
    (core / "option_model.rs").write_bytes(b"o edited\n")
    third = hashes()
    assert [k for k in third if third[k] != second[k]] == ["iv", "book"]


def test_report_names_every_kernel_on_numpy_or_stale(monkeypatch, tmp_path):
    src = write_sources(tmp_path / "src", {"lib.rs": b"x", "iv.rs": b"iv\n", "gex.rs": b"gex\n"})
    built = {k: native_ext.kernel_hash(k, src) for k in ("iv", "gex")}
    use(monkeypatch, per_kernel_crate(built, iv=2, gex=1), src)
    monkeypatch.setattr(native_ext, "_loaded", {})
    native_ext.load_logged("iv", 2)
    native_ext.load_logged("gex", 3)                       # wrong version → numpy
    rep = native_ext.report()
    assert rep["installed"] and rep["degraded"] == ["gex"]
    by = {k["kernel"]: k for k in rep["kernels"]}
    assert by["iv"]["engine"] == "rust" and by["gex"]["engine"] == "numpy"

    (src / "iv.rs").write_bytes(b"iv edited\n")           # edited after iv was loaded
    rep = native_ext.report()
    assert rep["degraded"] == ["gex", "iv"]
    assert {k["kernel"]: k for k in rep["kernels"]}["iv"]["rebuild_needed"] is True


def test_a_kernel_without_a_twin_is_given_or_refused_with_the_build_command(monkeypatch, tmp_path):
    src = write_sources(tmp_path / "src", {"lib.rs": b"x", "iv.rs": b"iv\n"})
    monkeypatch.setattr(native_ext, "_loaded", {})
    monkeypatch.setattr(native_ext, "_required", {})
    use(monkeypatch, None, src)
    with pytest.raises(native_ext.NativeUnavailable) as err:
        native_ext.require("iv", 2)
    assert err.value.kernel == "iv" and native_ext.REBUILD_HINT in str(err.value)
    assert native_ext.report()["degraded"] == ["iv"]      # not installed counts too

    use(monkeypatch, per_kernel_crate({"iv": native_ext.kernel_hash("iv", src)}, iv=2), src)
    assert native_ext.require("iv", 2).KERNEL_VERSION == 2


def test_the_app_answers_503_with_the_build_command(monkeypatch):
    import asyncio
    import json

    import main
    exc = native_ext.NativeUnavailable("iv", "not installed")
    handler = main.app.exception_handlers[native_ext.NativeUnavailable]
    answer = asyncio.run(handler(None, exc))
    body = json.loads(bytes(answer.body))
    assert answer.status_code == 503 and body["code"] == "rust_build"
    assert native_ext.REBUILD_HINT in body["detail"]


def test_build_status_covers_every_kernel_in_the_checkout(monkeypatch, tmp_path):
    src = write_sources(tmp_path / "src", {"lib.rs": b"x", "iv.rs": b"iv\n", "gex.rs": b"gex\n"})
    built = {k: native_ext.kernel_hash(k, src) for k in ("iv", "gex")}
    use(monkeypatch, per_kernel_crate(built, iv=2, gex=1), src)
    assert native_ext.build_status() == "rust"

    (src / "sip.rs").write_bytes(b"sip\n")                # a pull added a kernel; iv is still current
    assert native_ext.load("iv", 2)[1] == "rust"
    status = native_ext.build_status()
    assert "build has no sip" in status and "older source" not in status

    (src / "gex.rs").write_bytes(b"gex edited\n")
    status = native_ext.build_status()
    assert "build has no sip" in status and "older source: gex" in status and "iv" not in status.split("(")[0]

    use(monkeypatch, fake_crate("0" * 16, iv=2, gex=1, sip=1), src)       # before per-kernel hashes
    assert "older source" in native_ext.build_status()
    use(monkeypatch, None, src)
    assert native_ext.build_status().startswith("not installed")


def test_the_installed_build_stamps_each_kernel_as_python_hashes_it():
    try:
        crate = native_ext._import_crate()
    except ImportError:
        pytest.skip("bt_native not installed")
    hashes = getattr(crate, "KERNEL_SOURCE_HASHES", None)
    if hashes is None:
        pytest.skip("installed build predates per-kernel hashes")
    names = sorted(p.stem for p in native_ext.SOURCES.glob("*.rs") if p.stem != "lib")
    assert sorted(hashes) == names
    for name in names:
        assert hashes[name] == native_ext.kernel_hash(name), name
