import asyncio
import importlib
import sys
from datetime import UTC, datetime
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock


def test_text_message_routes_to_text_queue(monkeypatch):
    aiogram = ModuleType("aiogram")
    filters = ModuleType("aiogram.filters")

    class Router:
        def __init__(self):
            self.handlers = []

        def message(self, *_):
            def register(handler):
                self.handlers.append(handler)
                return handler
            return register

    aiogram.Router = Router
    aiogram.Bot = object
    aiogram.Dispatcher = object
    filters.Command = lambda name: name
    monkeypatch.setitem(sys.modules, "aiogram", aiogram)
    monkeypatch.setitem(sys.modules, "aiogram.filters", filters)
    monkeypatch.delitem(sys.modules, "app.telegram_bot", raising=False)
    bot = importlib.import_module("app.telegram_bot")
    queue = Mock()
    monkeypatch.setattr(bot, "queue_text_message", queue)
    sent_at = datetime(2026, 1, 1, tzinfo=UTC)
    message = SimpleNamespace(chat=SimpleNamespace(type="supergroup", id=-123),
        message_thread_id=42, message_id=10, text="Текст", photo=None, date=sent_at)
    engine = object()
    asyncio.run(bot.create_router(engine).handlers[-1](message))
    queue.assert_called_once_with(engine, "-123", "42", 10, "Текст", sent_at)
    monkeypatch.delitem(sys.modules, "app.telegram_bot", raising=False)
