import pytest

from app.services import notifier as notifier_module
from app.services.notifier import TelegramNotifier


def test_notifier_is_disabled_without_token(monkeypatch):
    monkeypatch.setattr(notifier_module.settings, "telegram_bot_token", "")
    monkeypatch.setattr(notifier_module.settings, "telegram_chat_id", "")

    notifier = TelegramNotifier()

    assert notifier.bot is None


@pytest.mark.asyncio
async def test_disabled_notifier_close_is_noop(monkeypatch):
    monkeypatch.setattr(notifier_module.settings, "telegram_bot_token", "")
    monkeypatch.setattr(notifier_module.settings, "telegram_chat_id", "")
    notifier = TelegramNotifier()

    await notifier.close()
