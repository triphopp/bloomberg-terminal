"""native_ext.load: when a Rust kernel is used and when numpy runs instead.

No build needed: the crate is faked, the source hash is computed over a
temporary src/ folder.
"""
import types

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
