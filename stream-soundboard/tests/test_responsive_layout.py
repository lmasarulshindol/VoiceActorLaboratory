"""Regression coverage for laptop-sized windows and expanded controls."""

import pytest


def inside_root(widget, root):
    assert widget.winfo_ismapped()
    assert widget.winfo_height() > 1
    assert root.winfo_rooty() <= widget.winfo_rooty()
    assert widget.winfo_rooty() + widget.winfo_height() <= (
        root.winfo_rooty() + root.winfo_height()
    )


@pytest.mark.parametrize("geometry", ["640x480", "1024x600", "1280x650"])
def test_sound_list_and_stop_remain_visible(widget, geometry):
    b = widget
    b.root.deiconify()
    b.root.geometry(geometry + "+0+0")
    b.root.update()
    for expanded in (False, True, False):
        if bool(b._settings_frame.winfo_ismapped()) != expanded:
            b._toggle_settings()
        b.root.update()
        inside_root(b.performance.panic, b.root)
        inside_root(b._slot_canvas, b.root)
        assert b._slot_canvas.winfo_height() >= 40
        assert b._controls_canvas.winfo_height() > 1
        if expanded:
            assert b._controls_canvas.yview()[1] < 1
            b._controls_canvas.yview_moveto(1)
            b.root.update()
            assert b._controls_canvas.yview()[1] == pytest.approx(1)
            inside_root(b.performance.panic, b.root)
            inside_root(b._slot_canvas, b.root)


def test_horizontal_scroll_at_narrow_width_and_resize(widget):
    b = widget
    b.root.deiconify()
    b.root.geometry("520x500+0+0")
    b.root.update()
    assert b._controls_horizontal.winfo_ismapped()
    assert b._slot_horizontal.winfo_ismapped()
    for canvas in (b._controls_canvas, b._slot_canvas):
        canvas.xview_moveto(1)
        b.root.update()
        assert canvas.xview()[1] == pytest.approx(1)
    b.root.geometry("1280x800+0+0")
    b.root.update()
    inside_root(b.performance.panic, b.root)
    inside_root(b._slot_canvas, b.root)
    assert b._slot_canvas.winfo_height() >= 40
    assert not b._slot_horizontal.winfo_ismapped()
