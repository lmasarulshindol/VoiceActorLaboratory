"""Small windows must expose every section by scrolling the main page."""
from types import SimpleNamespace
import pytest


def inside_root(w, root):
    assert w.winfo_ismapped()
    assert w.winfo_height() > 1
    assert root.winfo_rooty() <= w.winfo_rooty()
    assert w.winfo_rooty() + w.winfo_height() <= root.winfo_rooty() + root.winfo_height()


@pytest.mark.parametrize("geometry", ["520x480", "640x480", "1024x600", "1280x650"])
def test_whole_page_scrolls(widget, geometry):
    b = widget
    b.root.deiconify()
    b.root.geometry(geometry + "+0+0")
    b.root.update()
    for expanded in (False, True, False):
        b._controls_canvas.yview_moveto(0)
        if bool(b._settings_frame.winfo_ismapped()) != expanded:
            b._toggle_settings()
        b.root.update()
        inside_root(b.performance.panic, b.root)
        inside_root(b._layout_footer, b.root)
        b._controls_canvas.yview_moveto(1)
        b.root.update()
        assert b._controls_canvas.yview()[1] == pytest.approx(1)
        inside_root(b._slot_canvas, b.root)
        assert b._slot_canvas.winfo_height() >= 40
        b._slot_canvas.yview_moveto(1)
        b.root.update()
        assert b._slot_canvas.yview()[1] == pytest.approx(1)
        b._reveal_control(SimpleNamespace(widget=b._settings_toggle))
        b.root.update()
        inside_root(b._settings_toggle, b.root)
        inside_root(b.performance.panic, b.root)


def test_horizontal_scroll_and_wheel_at_narrow_width(widget):
    b = widget
    b.root.deiconify()
    b.root.geometry("520x500+0+0")
    b.root.update()
    assert b._controls_horizontal.winfo_ismapped()
    b._controls_canvas.xview_moveto(1)
    b.root.update()
    assert b._controls_canvas.xview()[1] == pytest.approx(1)
    b._controls_canvas.yview_moveto(0)
    b._scroll_controls(SimpleNamespace(widget=b._controls_inner, delta=-120))
    assert b._controls_canvas.yview()[0] > 0
    b.root.geometry("1280x800+0+0")
    b.root.update()
    assert not b._controls_horizontal.winfo_ismapped()
    b._controls_canvas.yview_moveto(1)
    b.root.update()
    inside_root(b._slot_canvas, b.root)
    inside_root(b.performance.panic, b.root)
