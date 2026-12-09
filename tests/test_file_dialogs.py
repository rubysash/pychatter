from PIL import Image

from chatter.file_dialogs import FILES_ERROR, FilesDialog, ScreenshotDialog


def _files_dialog(tk_root, saved):
    return FilesDialog(tk_root, 25, 5, lambda mb, daily: saved.append((mb, daily)))


def test_files_dialog_saves_values(tk_root):
    saved = []
    dialog = _files_dialog(tk_root, saved)
    assert (dialog.mb_spinbox.get(), dialog.daily_spinbox.get()) == ("25", "5")
    dialog.mb_spinbox.set("50")
    dialog.daily_spinbox.set("3")
    assert dialog.save() is True
    assert saved == [(50, 3)]
    assert not dialog.winfo_exists()


def test_files_dialog_rejects_bad_values(tk_root):
    saved = []
    dialog = _files_dialog(tk_root, saved)
    try:
        for mb, daily in (("-1", "3"), ("abc", "3"), ("50", "1001"), ("100001", "3"), ("", "3")):
            dialog.mb_spinbox.set(mb)
            dialog.daily_spinbox.set(daily)
            dialog.error_label.configure(text="")
            assert dialog.save() is False
            assert dialog.error_label.cget("text") == FILES_ERROR
        assert saved == []
        assert dialog.winfo_exists()
    finally:
        dialog.destroy()


def test_files_dialog_return_saves_and_escape_closes(tk_root):
    saved = []
    dialog = _files_dialog(tk_root, saved)
    assert dialog._on_return() == "break"  # generated keys don't reach off-screen windows
    assert saved == [(25, 5)]
    assert not dialog.winfo_exists()
    dialog = _files_dialog(tk_root, saved)
    dialog._on_escape()
    assert not dialog.winfo_exists()
    assert saved == [(25, 5)]


def test_screenshot_dialog_send_and_cancel(tk_root):
    sent = []
    image = Image.new("RGB", (1000, 500), "red")
    dialog = ScreenshotDialog(tk_root, "Ann", image, lambda: sent.append(1))
    assert dialog.title() == "Send screenshot"
    assert dialog.question_label.cget("text") == "Send this screenshot to Ann?"
    assert dialog.preview.width() <= 320 and dialog.preview.height() <= 320
    dialog.send_button.invoke()
    assert sent == [1]
    assert not dialog.winfo_exists()

    dialog = ScreenshotDialog(tk_root, "Ann", image, lambda: sent.append(2))
    dialog.cancel_button.invoke()
    assert sent == [1]
    assert not dialog.winfo_exists()

    dialog = ScreenshotDialog(tk_root, "Ann", image, lambda: sent.append(3))
    assert dialog._on_return() == "break"
    assert sent == [1, 3]
    assert not dialog.winfo_exists()
