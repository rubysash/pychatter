import sqlite3

import pychatter


def test_save_connection_shows_database_error_dialog(monkeypatch):
    def boom(*args):
        raise sqlite3.OperationalError("disk I/O error")

    shown = []
    monkeypatch.setattr(pychatter.store, "save_connection", boom)
    monkeypatch.setattr(pychatter.messagebox, "showerror", lambda *a: shown.append(a))
    pychatter.save_connection("1.2.3.4", 6443, "#FF7B72")  # must not raise
    assert shown == [("Database Error", "Failed to save connection: disk I/O error")]
