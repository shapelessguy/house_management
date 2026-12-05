import pytest

from cyanmanager.core.models import Display, Rect, WindowState
from cyanmanager.core.placement import place

A = Display("a", "DP-1", "A", Rect(0, 0, 1920, 1080), work_area=Rect(0, 0, 1920, 1040))
B = Display("b", "HDMI", "B", Rect(1920, 0, 2560, 1440))


def test_keep_scales_to_the_new_display():
    p = place(Rect(480, 260, 960, 520), A, B, "keep")
    assert p.rect == Rect(1920 + 640, 360, 1280, 720) and p.state == WindowState.NORMAL


def test_halves_use_the_work_area():
    assert place(Rect(0, 0, 10, 10), B, A, "left").rect == Rect(0, 0, 960, 1040)
    assert place(Rect(0, 0, 10, 10), B, A, "right").rect == Rect(960, 0, 960, 1040)


def test_maximize_moves_first_only_to_another_display():
    assert place(Rect(100, 100, 800, 600), A, B, "maximize").rect == Rect(1920, 100, 800, 600)
    assert place(Rect(100, 100, 800, 600), A, A, "maximize").rect is None


def test_center_shrinks_to_fit():
    assert place(Rect(0, 0, 3000, 500), B, A, "center").rect == Rect(0, 270, 1920, 500)


def test_unknown_mode():
    with pytest.raises(ValueError):
        place(Rect(0, 0, 1, 1), A, B, "sideways")
