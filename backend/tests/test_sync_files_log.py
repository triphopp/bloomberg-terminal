"""sync.files: a skip that lasts is logged once, not on every push (~20 s)."""
import logging

from sync import files


def test_skipped_pages_are_logged_when_the_set_changes(monkeypatch, caplog):
    monkeypatch.setattr(files, "_last_skipped", frozenset())
    a = [{"slug": "page-a", "why": "both devices changed the page"}]
    b = a + [{"slug": "page-b", "why": "remote changed too — pull first"}]

    with caplog.at_level(logging.INFO, logger=files.logger.name):
        for _ in range(5):
            files._log_skipped(a)
        assert len(caplog.records) == 1
        assert "page-a (both devices changed the page)" in caplog.records[0].getMessage()

        files._log_skipped(b)
        assert len(caplog.records) == 2

        files._log_skipped([])
        files._log_skipped([])
        assert len(caplog.records) == 3
        assert "no longer skipped" in caplog.records[2].getMessage()

    # Nothing skipped from the start: nothing logged.
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=files.logger.name):
        files._log_skipped([])
    assert caplog.records == []
