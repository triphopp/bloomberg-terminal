"""dev_server.KernelWatch: a new build of the Rust kernels reloads the backend
once, whoever built it, and never while it is still being written."""
import dev_server

OLD = (("bt_native.pyd", 1, 100),)
NEW = (("bt_native.pyd", 2, 120),)


def watch(*readings):
    """A watch whose reads give `readings` in order (the first at start)."""
    left = iter(readings)
    return dev_server.KernelWatch(read=lambda: next(left))


def names(paths):
    return [p.name for p in paths]


def test_the_same_build_never_reloads():
    w = watch(OLD, OLD, OLD)
    assert w.changed() == [] and w.changed() == []


def test_a_new_build_reloads_once_when_it_has_settled():
    half = (("bt_native.pyd", 2, 40),)
    w = watch(OLD, (), half, NEW, NEW, NEW)
    assert w.changed() == []                    # uninstalled by pip
    assert w.changed() == []                    # being written
    assert w.changed() == []                    # new, seen for the first time
    assert names(w.changed()) == ["bt_native.pyd"]
    assert w.changed() == []                    # already running it


def test_the_first_build_on_a_machine_reloads():
    w = watch((), (), NEW, NEW)
    assert w.changed() == [] and w.changed() == []
    assert names(w.changed()) == ["bt_native.pyd"]


def test_a_build_removed_does_not_reload():
    w = watch(OLD, (), (), OLD, OLD)
    assert [w.changed() for _ in range(4)] == [[], [], [], []]
