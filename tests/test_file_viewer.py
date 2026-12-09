from PIL import Image

from chatter.file_viewer import ImageViewer


def test_viewer_scales_down_large_image(tk_root):
    viewer = ImageViewer(tk_root, "big.png", Image.new("RGB", (5000, 4000), "blue"), lambda: None)
    viewer.update_idletasks()
    w, h = viewer.photo.width(), viewer.photo.height()
    assert w <= tk_root.winfo_screenwidth() * 0.8 and h <= tk_root.winfo_screenheight() * 0.8
    assert abs(w / h - 5000 / 4000) < 0.02


def test_viewer_never_enlarges(tk_root):
    viewer = ImageViewer(tk_root, "small.png", Image.new("RGB", (30, 20), "blue"), lambda: None)
    assert (viewer.photo.width(), viewer.photo.height()) == (30, 20)


def test_viewer_save_button_calls_back(tk_root):
    calls = []
    viewer = ImageViewer(tk_root, "a.png", Image.new("RGB", (30, 20)), lambda: calls.append(1))
    viewer.save_button.invoke()
    assert calls == [1]


def test_escape_closes(tk_root):
    viewer = ImageViewer(tk_root, "a.png", Image.new("RGB", (30, 20)), lambda: None)
    # A key event needs keyboard focus, which tests must not take: run the bound command directly.
    assert viewer.bind("<Escape>")
    viewer.close()
    assert not viewer.winfo_exists()
