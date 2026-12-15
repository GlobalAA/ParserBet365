from dataclasses import dataclass
from urllib.parse import quote, unquote

ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks4", "socks5"})
_INVALID_HOST_CHARS = frozenset("/?# \t\r\n")


class InvalidProxyError(Exception):
    pass


@dataclass(frozen=True)
class ProxyConfig:
    scheme: str
    host: str
    port: int
    username: str | None = None
    password: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.port <= 65535:
            raise InvalidProxyError("Некоректний порт проксі")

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


def _parse_port(raw: str) -> int:
    if not raw.isdigit():
        raise InvalidProxyError("Некоректний порт проксі")
    port = int(raw)
    if not 1 <= port <= 65535:
        raise InvalidProxyError("Некоректний порт проксі")
    return port


def _split_host_port(value: str) -> tuple[str, int] | None:
    if any(char in _INVALID_HOST_CHARS for char in value):
        return None
    if value.startswith("["):
        if "]:" not in value:
            return None
        host, port_raw = value[1:].split("]:", 1)
        if not host or ":" in port_raw:
            return None
    else:
        if value.count(":") != 1:
            return None
        host, port_raw = value.split(":", 1)
        if not host:
            return None
    return host, _parse_port(port_raw)


def _parse_credentials(creds: str) -> tuple[str, str | None]:
    if ":" in creds:
        user_raw, pass_raw = creds.split(":", 1)
        return unquote(user_raw), unquote(pass_raw)
    return unquote(creds), None


def _parse_colon_proxy(scheme: str, remainder: str) -> ProxyConfig | None:
    if remainder.startswith("["):
        if "]:" not in remainder:
            return None
        host, rest = remainder[1:].split("]:", 1)
        rest_parts = rest.split(":", 2)
        if len(rest_parts) != 3:
            return None
        port_raw, username, password = rest_parts
    else:
        parts = remainder.split(":", 3)
        if len(parts) != 4:
            return None
        host, port_raw, username, password = parts

    if not host or any(char in _INVALID_HOST_CHARS for char in host):
        return None

    return ProxyConfig(
        scheme=scheme,
        host=host,
        port=_parse_port(port_raw),
        username=username,
        password=password,
    )


def parse_proxy(raw: str) -> ProxyConfig:
    value = raw.strip()
    if not value:
        raise InvalidProxyError("Проксі не може бути порожнім")

    if "://" in value:
        scheme_raw, _, remainder = value.partition("://")
        scheme = scheme_raw.lower()
    else:
        scheme = "http"
        remainder = value

    if scheme not in ALLOWED_PROXY_SCHEMES:
        raise InvalidProxyError(
            f"Непідтримуваний протокол проксі: {scheme}. "
            "Доступні: http, https, socks4, socks5"
        )

    if "@" in remainder:
        creds, host_port = remainder.rsplit("@", 1)
        try:
            parsed_host_port = _split_host_port(host_port)
        except InvalidProxyError:
            colon_proxy = _parse_colon_proxy(scheme, remainder)
            if colon_proxy is not None:
                return colon_proxy
            raise
        if parsed_host_port is not None:
            host, port = parsed_host_port
            username, password = _parse_credentials(creds)
            return ProxyConfig(
                scheme=scheme,
                host=host,
                port=port,
                username=username,
                password=password,
            )

    colon_proxy = _parse_colon_proxy(scheme, remainder)
    if colon_proxy is not None:
        return colon_proxy

    parsed_host_port = _split_host_port(remainder)
    if parsed_host_port is not None:
        host, port = parsed_host_port
        return ProxyConfig(scheme=scheme, host=host, port=port)

    raise InvalidProxyError(
        "Некоректний формат проксі. "
        "Очікується [scheme://][user:pass@]host:port або [scheme://]host:port:user:pass"
    )
