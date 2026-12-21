import aiohttp
from loguru import logger

from bet365.domain.partner_api import PartnerApiError, PartnerSettings, PartnerSystem

DEFAULT_PARTNER_API_URL = "https://aibetting.live/partner"
DEFAULT_REQUEST_TIMEOUT_SECONDS = 15.0


class AiohttpPartnerApiClient:
    def __init__(
        self,
        base_url: str = DEFAULT_PARTNER_API_URL,
        *,
        timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)

    async def get_settings(self, api_token: str) -> PartnerSettings:
        url = f"{self._base_url}/api/v1/settings"
        headers = {"X-Betting-Key": api_token}
        logger.debug("Запит налаштувань API партнера: {}", url)

        try:
            async with (
                aiohttp.ClientSession(timeout=self._timeout) as session,
                session.get(url, headers=headers) as response,
            ):
                try:
                    payload = await response.json(content_type=None)
                except ValueError as error:
                    raise PartnerApiError(
                        f"Некоректна JSON-відповідь від API (HTTP {response.status})"
                    ) from error

                if not isinstance(payload, dict):
                    raise PartnerApiError(
                        f"Неочікуваний формат відповіді API (HTTP {response.status})"
                    )

                if response.status != 200:
                    error_body = payload.get("error")
                    if isinstance(error_body, dict):
                        code = error_body.get("code")
                        message = error_body.get("message")
                        raise PartnerApiError(
                            str(message or f"Помилка API (HTTP {response.status})"),
                            code=str(code) if code is not None else None,
                        )
                    raise PartnerApiError(f"Помилка API (HTTP {response.status})")
        except PartnerApiError:
            raise
        except TimeoutError as error:
            raise PartnerApiError(
                "Перевищено час очікування відповіді від API"
            ) from error
        except aiohttp.ClientError as error:
            raise PartnerApiError(f"Помилка з'єднання з API: {error}") from error

        return self._parse_settings(payload)

    @staticmethod
    def _parse_settings(payload: dict[str, object]) -> PartnerSettings:
        domain = payload.get("domain")
        raw_systems = payload.get("systems")
        is_active = payload.get("is_active")
        websocket_enabled = payload.get("websocket_enabled")
        max_rps = payload.get("max_requests_per_second")

        if (
            not isinstance(domain, str)
            or not domain.strip()
            or not isinstance(raw_systems, list)
            or not isinstance(is_active, bool)
            or not isinstance(websocket_enabled, bool)
            or (
                max_rps is not None
                and (isinstance(max_rps, bool) or not isinstance(max_rps, int))
            )
        ):
            raise PartnerApiError("Некоректна структура відповіді /api/v1/settings")

        systems: list[PartnerSystem] = []
        for item in raw_systems:
            if not isinstance(item, dict):
                raise PartnerApiError("Некоректний елемент у списку систем API")
            system_id = item.get("id")
            system_name = item.get("name")
            if (
                isinstance(system_id, bool)
                or not isinstance(system_id, int)
                or not isinstance(system_name, str)
            ):
                raise PartnerApiError("Некоректний формат системи у відповіді API")
            systems.append(PartnerSystem(id=system_id, name=system_name))

        return PartnerSettings(
            is_active=is_active,
            domain=domain.strip(),
            websocket_enabled=websocket_enabled,
            max_requests_per_second=max_rps,
            systems=tuple(systems),
        )
