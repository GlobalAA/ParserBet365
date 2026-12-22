import asyncio
from contextlib import suppress
from typing import Any, Self

import aiohttp
from loguru import logger

from bet365.application.notifications import NullNotifier
from bet365.infrastructure.config import Settings

TELEGRAM_API_BASE = "https://api.telegram.org"
TELEGRAM_MAX_MESSAGE_LENGTH = 4096
DEFAULT_REQUEST_TIMEOUT_SECONDS = 10.0
DEFAULT_DRAIN_TIMEOUT_SECONDS = 5.0
MAX_RETRY_AFTER_SECONDS = 10.0
MAX_QUEUE_SIZE = 500


def _split_message(
    text: str, max_length: int = TELEGRAM_MAX_MESSAGE_LENGTH
) -> list[str]:
    if len(text) <= max_length:
        return [text]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in text.split("\n"):
        if len(line) > max_length:
            if current:
                chunks.append("\n".join(current))
                current = []
                current_len = 0
            for start in range(0, len(line), max_length):
                chunks.append(line[start : start + max_length])
            continue

        added_len = len(line) + (1 if current else 0)
        if current_len + added_len > max_length:
            chunks.append("\n".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += added_len

    if current:
        chunks.append("\n".join(current))

    return chunks


class TelegramNotifier:
    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        drain_timeout_seconds: float = DEFAULT_DRAIN_TIMEOUT_SECONDS,
    ) -> None:
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._drain_timeout_seconds = drain_timeout_seconds
        self._queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
        self._session: aiohttp.ClientSession | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._closing = False

    async def __aenter__(self) -> Self:
        self._closing = False
        self._session = aiohttp.ClientSession(timeout=self._timeout)
        self._worker_task = asyncio.create_task(self._worker())
        return self

    async def __aexit__(self, *_: object) -> None:
        self._closing = True
        if self._worker_task is not None:
            try:
                self._queue.put_nowait(None)
            except asyncio.QueueFull:
                self._worker_task.cancel()
            else:
                try:
                    await asyncio.wait_for(
                        self._worker_task,
                        timeout=self._drain_timeout_seconds,
                    )
                except TimeoutError:
                    logger.warning(
                        "Не всі повідомлення Telegram встигли надіслатися за {:.1f} с",
                        self._drain_timeout_seconds,
                    )
                    self._worker_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await self._worker_task
            self._worker_task = None

        if self._session is not None:
            await self._session.close()
            self._session = None

    async def notify(self, message: str) -> None:
        text = message.strip()
        if not text or self._closing or self._worker_task is None:
            return
        try:
            self._queue.put_nowait(text)
        except asyncio.QueueFull:
            logger.warning(
                "Черга сповіщень Telegram переповнена - повідомлення пропущено"
            )

    async def _worker(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                if item is None:
                    return
                for chunk in _split_message(item):
                    await self._send_chunk(chunk)
            finally:
                self._queue.task_done()

    async def _send_chunk(self, text: str) -> None:
        session = self._session
        if session is None:
            return

        url = f"{TELEGRAM_API_BASE}/bot{self._bot_token}/sendMessage"
        payload: dict[str, Any] = {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }

        for attempt in range(2):
            try:
                async with session.post(url, json=payload) as response:
                    if response.status == 200:
                        return
                    if response.status == 429 and attempt == 0:
                        retry_after = await self._extract_retry_after(response)
                        await asyncio.sleep(min(retry_after, MAX_RETRY_AFTER_SECONDS))
                        continue
                    description = await self._extract_error_description(response)
                    logger.warning(
                        "Telegram API повернув HTTP {}: {}",
                        response.status,
                        description,
                    )
                    return
            except TimeoutError:
                logger.warning("Таймаут відправки сповіщення в Telegram")
                return
            except aiohttp.ClientError as error:
                logger.warning("Помилка з'єднання з Telegram API: {}", error)
                return

    @staticmethod
    async def _extract_retry_after(response: aiohttp.ClientResponse) -> float:
        try:
            data = await response.json(content_type=None)
        except ValueError:
            return 1.0
        if isinstance(data, dict):
            params = data.get("parameters")
            if isinstance(params, dict):
                raw = params.get("retry_after")
                if isinstance(raw, int | float) and not isinstance(raw, bool):
                    return max(0.5, float(raw))
        return 1.0

    @staticmethod
    async def _extract_error_description(response: aiohttp.ClientResponse) -> str:
        try:
            data = await response.json(content_type=None)
        except ValueError:
            return "некоректна відповідь"
        if isinstance(data, dict):
            description = data.get("description")
            if isinstance(description, str) and description:
                return description
        return "невідома помилка"


def create_telegram_notifier(settings: Settings) -> TelegramNotifier | NullNotifier:
    token = settings.telegram_bot_token.get_secret_value().strip()
    chat_id = settings.telegram_chat_id.strip()
    if not token and not chat_id:
        return NullNotifier()
    if not token or not chat_id:
        logger.warning(
            "Telegram-сповіщення вимкнено: потрібно задати одночасно "
            "BET365_TELEGRAM_BOT_TOKEN та BET365_TELEGRAM_CHAT_ID"
        )
        return NullNotifier()
    return TelegramNotifier(
        bot_token=token,
        chat_id=chat_id,
    )
