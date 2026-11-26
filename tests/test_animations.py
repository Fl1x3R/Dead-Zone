"""Спільний модуль анімацій (netops/gui/animations.py): криві, tween, перемикач мов."""
import sys

import pytest
from PySide6.QtCore import QVariantAnimation
from PySide6.QtWidgets import QApplication, QWidget

from netops.gui.animations import BlurFadeEffect, LiquidToggle, ease_in, ease_out, smoothstep, tween


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    return app


def test_easing_curves_pin_endpoints_and_midpoint():
    for curve in (ease_out, ease_in, smoothstep):
        assert curve(0.0) == pytest.approx(0.0)
        assert curve(1.0) == pytest.approx(1.0)
    assert smoothstep(0.5) == pytest.approx(0.5)
    assert ease_in(0.5) == pytest.approx(0.5)
    assert ease_out(0.5) > 0.5          # ease_out швидко стартує


def test_tween_returns_configured_unstarted_animation(qapp):
    owner = QWidget()
    values = []
    anim = tween(owner, 300, values.append, end=2.0)
    assert isinstance(anim, QVariantAnimation)
    assert anim.duration() == 300
    assert anim.startValue() == pytest.approx(0.0)
    assert anim.endValue() == pytest.approx(2.0)
    assert anim.state() == QVariantAnimation.State.Stopped
    assert values == []


def test_liquid_toggle_needs_exactly_two_options(qapp):
    with pytest.raises(ValueError):
        LiquidToggle([("uk", "Українська")], "uk")
    with pytest.raises(ValueError):
        LiquidToggle([("uk", "Українська"), ("en", "English"), ("de", "Deutsch")], "uk")


def test_blur_fade_effect_is_off_at_rest(qapp):
    fx = BlurFadeEffect()
    fx.set_state(0.0, 1.0)
    assert not fx.isEnabled()
    fx.set_state(3.0, 0.5)
    assert fx.isEnabled()
