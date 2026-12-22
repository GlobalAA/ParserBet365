import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

import aiohttp
from loguru import logger

from bet365.domain.bet_signal import (
    BetResult,
    BetSignal,
    PartnerStreamEvent,
    PartnerStreamFatalError,
    StreamBetEvent,
    StreamConnectedEvent,
    StreamReconnectingEvent,
)
from bet365.domain.partner_api import PartnerApiError, PartnerSystem

DEFAULT_PARTNER_WS_URL = "wss://aibetting.live"

WS_HEARTBEAT_SECONDS = 30.0
WS_CONNECT_TIMEOUT_SECONDS = 15.0
INITIAL_RECONNECT_DELAY_SECONDS = 2.0
MAX_RECONNECT_DELAY_SECONDS = 30.0

FATAL_HTTP_STATUSES = frozenset({400, 401, 403})
FATAL_WS_CLOSE_CODES = frozenset({4400, 4401, 4403})
FATAL_ERROR_CODES = frozenset(
    {
        "missing_key",
        "invalid_key",
        "key_disabled",
        "websocket_disabled",
        "systems_forbidden",
        "invalid_param",
    }
)


class PartnerWsFrameError(PartnerApiError):
    pass


class PartnerWsRetryableError(PartnerApiError):
    pass


def _build_ws_bets_url(base_url: str) -> str:
    parts = urlsplit(base_url.rstrip("/"))
    scheme_map = {
        "https": "wss",
        "http": "ws",
        "wss": "wss",
        "ws": "ws",
    }
    ws_scheme = scheme_map.get(parts.scheme.lower())
    if ws_scheme is None or not parts.netloc:
        raise PartnerStreamFatalError(
            f"Некоректний базовий URL для WebSocket: {base_url}"
        )
    base_path = parts.path.rstrip("/")
    ws_path = (
        base_path if base_path.endswith("/ws/v1/bets") else f"{base_path}/ws/v1/bets"
    )
    return urlunsplit((ws_scheme, parts.netloc, ws_path, "", ""))


def _require_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"Очікувався int у полі '{field}'")
    return value


def _require_str(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"Очікувався str у полі '{field}'")
    return value


def _optional_str(value: object, field: str) -> str | None:
    if value is None:
        return None
    return _require_str(value, field)


def _optional_non_empty_str(value: object, field: str) -> str | None:
    raw = _optional_str(value, field)
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


def _optional_float(value: object, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"Очікувалося число у полі '{field}'")
    return float(value)


def _parse_result(value: object) -> BetResult | None:
    if value is None:
        return None
    if value == "hit":
        return "hit"
    if value == "miss":
        return "miss"
    if value == "return":
        return "return"
    raise ValueError(f"Невідомий результат ставки: {value!r}")


def _parse_datetime(value: object, field: str) -> datetime:
    raw = _require_str(value, field)
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse_system(value: object) -> PartnerSystem:
    if not isinstance(value, dict):
        raise TypeError("Очікувався об'єкт у полі 'system'")
    return PartnerSystem(
        id=_require_int(value.get("id"), "system.id"),
        name=_require_str(value.get("name"), "system.name"),
    )


def _parse_systems_list(value: object) -> tuple[PartnerSystem, ...]:
    if not isinstance(value, list):
        raise TypeError("Очікувався список у полі 'systems'")
    return tuple(_parse_system(item) for item in value)


def _parse_bet_signal(value: object) -> BetSignal:
    if not isinstance(value, dict):
        raise TypeError("Очікувався об'єкт у полі 'data'")
    return BetSignal(
        id=_require_int(value.get("id"), "data.id"),
        sport=_require_str(value.get("sport"), "data.sport"),
        league=_require_str(value.get("league"), "data.league"),
        home=_require_str(value.get("home"), "data.home"),
        away=_require_str(value.get("away"), "data.away"),
        bet=_require_str(value.get("bet"), "data.bet"),
        bet_name=_require_str(value.get("bet_name"), "data.bet_name"),
        odds=_optional_float(value.get("odds"), "data.odds"),
        min_odds=_optional_float(value.get("min_odds"), "data.min_odds"),
        bet_link=_optional_non_empty_str(value.get("bet_link"), "data.bet_link"),
        system=_parse_system(value.get("system")),
        result=_parse_result(value.get("result")),
        created_at=_parse_datetime(value.get("created_at"), "data.created_at"),
    )


def _parse_text_frame(
    raw_data: str,
) -> StreamConnectedEvent | StreamBetEvent:
    try:
        payload = json.loads(raw_data)
    except json.JSONDecodeError as error:
        raise PartnerWsFrameError(
            f"Некоректний JSON у WebSocket-фреймі: {error.msg}"
        ) from error

    if not isinstance(payload, dict):
        raise PartnerWsFrameError("Очікувався JSON-об'єкт у WebSocket-фреймі")

    frame_type = payload.get("type")
    if frame_type == "connected":
        try:
            parsed_systems = _parse_systems_list(payload.get("systems"))
        except (TypeError, ValueError) as error:
            raise PartnerWsFrameError(
                f"Некоректний фрейм 'connected': {error}"
            ) from error
        return StreamConnectedEvent(systems=parsed_systems)

    if frame_type in ("bet_new", "bet_update"):
        try:
            signal = _parse_bet_signal(payload.get("data"))
        except (TypeError, ValueError) as error:
            raise PartnerWsFrameError(
                f"Некоректний фрейм '{frame_type}': {error}"
            ) from error
        return StreamBetEvent(kind=frame_type, signal=signal)

    if frame_type == "error":
        error_body = payload.get("error")
        code: str | None = None
        message = "Помилка WebSocket API"
        if isinstance(error_body, dict):
            raw_code = error_body.get("code")
            raw_message = error_body.get("message")
            code = str(raw_code) if raw_code is not None else None
            if raw_message:
                message = str(raw_message)
        if code in FATAL_ERROR_CODES:
            raise PartnerStreamFatalError(message, code=code)
        detail = f"{message} ({code})" if code else message
        raise PartnerWsRetryableError(detail, code=code)

    raise PartnerWsFrameError(f"Невідомий тип WebSocket-фрейму: {frame_type!r}")


class AiohttpPartnerSignalStream:
    def __init__(self, base_url: str = DEFAULT_PARTNER_WS_URL) -> None:
        self._base_url = base_url.rstrip("/")

    async def stream_bets(
        self,
        api_token: str,
        systems: tuple[int, ...] = (),
    ) -> AsyncIterator[PartnerStreamEvent]:
        url = _build_ws_bets_url(self._base_url)
        headers = {"X-Betting-WS-Key": api_token}
        params = (
            {"systems": ",".join(str(system_id) for system_id in systems)}
            if systems
            else None
        )
        timeout = aiohttp.ClientTimeout(
            total=None, sock_connect=WS_CONNECT_TIMEOUT_SECONDS
        )
        delay = INITIAL_RECONNECT_DELAY_SECONDS

        async with aiohttp.ClientSession(timeout=timeout) as http_session:
            while True:
                try:
                    logger.debug("Підключення до WebSocket: {}", url)
                    async with http_session.ws_connect(
                        url,
                        headers=headers,
                        params=params,
                        heartbeat=WS_HEARTBEAT_SECONDS,
                    ) as ws:
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                try:
                                    parsed = _parse_text_frame(msg.data)
                                except PartnerWsFrameError as error:
                                    logger.warning(
                                        "Пропущено некоректний WebSocket-фрейм: {}",
                                        error,
                                    )
                                    continue

                                if isinstance(parsed, StreamConnectedEvent):
                                    delay = INITIAL_RECONNECT_DELAY_SECONDS
                                yield parsed
                            elif msg.type == aiohttp.WSMsgType.BINARY:
                                logger.warning(
                                    "Пропущено неочікуваний бінарний WebSocket-фрейм ({} байтів)",
                                    len(msg.data),
                                )
                            elif msg.type in (
                                aiohttp.WSMsgType.CLOSE,
                                aiohttp.WSMsgType.CLOSING,
                                aiohttp.WSMsgType.CLOSED,
                            ):
                                break
                            elif msg.type == aiohttp.WSMsgType.ERROR:
                                ws_error = ws.exception()
                                message = (
                                    str(ws_error)
                                    if ws_error is not None
                                    else "Помилка WebSocket-з'єднання"
                                )
                                raise PartnerWsRetryableError(message) from ws_error

                        close_code = ws.close_code
                        if close_code in FATAL_WS_CLOSE_CODES:
                            raise PartnerStreamFatalError(
                                f"WebSocket закрито сервером з кодом {close_code}",
                                code=str(close_code),
                            )
                        reason = (
                            f"WebSocket закрито (код {close_code})"
                            if close_code is not None
                            else "WebSocket-з'єднання розірвано"
                        )
                except PartnerStreamFatalError:
                    raise
                except PartnerWsRetryableError as error:
                    reason = error.message
                except aiohttp.WSServerHandshakeError as error:
                    if error.status in FATAL_HTTP_STATUSES:
                        raise PartnerStreamFatalError(
                            f"Сервер відхилив WebSocket-підключення (HTTP {error.status})",
                            code=str(error.status),
                        ) from error
                    reason = f"Помилка рукостискання WebSocket (HTTP {error.status})"
                except (aiohttp.ClientError, TimeoutError, OSError) as error:
                    reason = f"Помилка з'єднання з WebSocket: {error}"

                yield StreamReconnectingEvent(reason=reason, delay_seconds=delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, MAX_RECONNECT_DELAY_SECONDS)
