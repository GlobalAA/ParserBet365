from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks4", "socks5"})


class InvalidProxyError(Exception):
    pass


@dataclass(frozen=True)
class ProxyConfig:
    scheme: str
    host: str
    port: int
    username: str | None = None
    password: str | None = None

    @property
    def _formatted_host(self) -> str:
        return f"[{self.host}]" if ":" in self.host else self.host

    @property
    def server(self) -> str:
        return f"{self.scheme}://{self._formatted_host}:{self.port}"

    @property
    def has_auth(self) -> bool:
        return self.username is not None or self.password is not None

    def to_url(self) -> str:
        if not self.has_auth:
            return self.server
        user = quote(self.username or "", safe="")
        password = quote(self.password or "", safe="")
        return f"{self.scheme}://{user}:{password}@{self._formatted_host}:{self.port}"

    def masked_url(self) -> str:
        if not self.has_auth:
            return self.server
        return f"{self.scheme}://***:***@{self._formatted_host}:{self.port}"


def parse_proxy(raw: str) -> ProxyConfig:
    value = raw.strip()
    if not value:
        raise InvalidProxyError("Проксі не може бути порожнім")

    normalized = value if "://" in value else f"http://{value}"
    parsed = urlsplit(normalized)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_PROXY_SCHEMES:
        raise InvalidProxyError(
            f"Непідтримуваний протокол проксі: {scheme}. "
            "Доступні: http, https, socks4, socks5"
        )

    try:
        port = parsed.port
    except ValueError as error:
        raise InvalidProxyError("Некоректний порт проксі") from error

    if not parsed.hostname or port is None:
        raise InvalidProxyError(
            "Некоректний формат проксі. Очікується [scheme://][user:pass@]host:port"
        )

    username = unquote(parsed.username) if parsed.username is not None else None
    password = unquote(parsed.password) if parsed.password is not None else None
    return ProxyConfig(
        scheme=scheme,
        host=parsed.hostname,
        port=port,
        username=username,
        password=password,
    )
