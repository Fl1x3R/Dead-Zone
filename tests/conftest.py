"""Спільні фікстури тестів."""
import pytest

from netops.i18n import set_language


@pytest.fixture(autouse=True)
def _ukrainian_by_default():
    """Кожен тест стартує з українською (мовою за замовчуванням) і не лишає змін мови іншим."""
    set_language("uk")
    yield
    set_language("uk")
