import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress

from loguru import logger

from bet365.domain.proxy import ProxyConfig

SOCKS_VERSION = 0x05
AUTH_NONE = 0x00
AUTH_USER_PASS = 0x02
AUTH_NO_ACCEPTABLE = 0xFF
USER_PASS_VERSION = 0x01
AUTH_STATUS_OK = 0x00
ATYP_IPV4 = 0x01
ATYP_DOMAIN = 0x03
ATYP_IPV6 = 0x04
SOCKS5_GENERAL_FAILURE = b"\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00"
SOCKS5_ATYP_NOT_SUPPORTED = b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00"
HANDSHAKE_TIMEOUT_SECONDS = 15.0
RELAY_DRAIN_TIMEOUT_SECONDS = 2.0
PIPE_CHUNK_SIZE = 65_536


class Socks5BridgeError(Exception):
    pass


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    if not writer.is_closing():
        writer.close()
    with suppress(OSError, ConnectionError):
        await writer.wait_closed()


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(PIPE_CHUNK_SIZE):
            writer.write(data)
            await writer.drain()
    except (OSError, ConnectionError, asyncio.CancelledError):
        pass
    finally:
        with suppress(OSError):
            if writer.can_write_eof():
                writer.write_eof()
            elif not writer.is_closing():
                writer.close()


async def _relay(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    forward = asyncio.create_task(_pipe(client_reader, upstream_writer))
    backward = asyncio.create_task(_pipe(upstream_reader, client_writer))
    try:
        _, pending = await asyncio.wait(
            {forward, backward},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            with suppress(TimeoutError):
                await asyncio.wait_for(task, timeout=RELAY_DRAIN_TIMEOUT_SECONDS)
            if not task.done():
                task.cancel()
        await asyncio.gather(forward, backward, return_exceptions=True)
    except asyncio.CancelledError:
        for task in (forward, backward):
            if not task.done():
                task.cancel()
        await asyncio.gather(forward, backward, return_exceptions=True)
        raise


async def _read_socks5_request(reader: asyncio.StreamReader) -> bytes:
    header = await reader.readexactly(4)
    if header[0] != SOCKS_VERSION:
        raise Socks5BridgeError("Некоректна версія SOCKS у запиті клієнта")

    atyp = header[3]
    if atyp == ATYP_IPV4:
        addr = await reader.readexactly(4)
    elif atyp == ATYP_DOMAIN:
        length = await reader.readexactly(1)
        addr = length + await reader.readexactly(length[0])
    elif atyp == ATYP_IPV6:
        addr = await reader.readexactly(16)
    else:
        raise ValueError(atyp)

    port = await reader.readexactly(2)
    return header + addr + port


async def _authenticate_upstream(
    upstream: ProxyConfig,
    user_bytes: bytes,
    pass_bytes: bytes,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection(upstream.host, upstream.port)
    try:
        writer.write(bytes([SOCKS_VERSION, 2, AUTH_NONE, AUTH_USER_PASS]))
        await writer.drain()

        chosen = await reader.readexactly(2)
        if chosen[0] != SOCKS_VERSION:
            raise Socks5BridgeError("Некоректна версія SOCKS від апстрім-проксі")

        if chosen[1] == AUTH_USER_PASS:
            auth_packet = (
                bytes([USER_PASS_VERSION, len(user_bytes)])
                + user_bytes
                + bytes([len(pass_bytes)])
                + pass_bytes
            )
            writer.write(auth_packet)
            await writer.drain()

            auth_resp = await reader.readexactly(2)
            if auth_resp != bytes([USER_PASS_VERSION, AUTH_STATUS_OK]):
                raise Socks5BridgeError("Помилка авторизації на SOCKS5-проксі")
        elif chosen[1] != AUTH_NONE:
            raise Socks5BridgeError(
                f"Апстрім SOCKS5-проксі обрав непідтримуваний метод авторизації: {chosen[1]}"
            )
    except Exception:
        await _close_writer(writer)
        raise

    return reader, writer


@asynccontextmanager
async def socks5_bridge(upstream: ProxyConfig) -> AsyncGenerator[ProxyConfig]:
    user_bytes = (upstream.username or "").encode("utf-8")
    pass_bytes = (upstream.password or "").encode("utf-8")
    if len(user_bytes) > 255 or len(pass_bytes) > 255:
        raise Socks5BridgeError("Логін або пароль SOCKS5-проксі перевищує 255 байтів")

    active_tasks: set[asyncio.Task[None]] = set()

    async def _handle_client(
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        current_task = asyncio.current_task()
        if current_task is not None:
            active_tasks.add(current_task)

        upstream_writer: asyncio.StreamWriter | None = None
        try:
            try:
                async with asyncio.timeout(HANDSHAKE_TIMEOUT_SECONDS):
                    header = await client_reader.readexactly(2)
                    if header[0] != SOCKS_VERSION:
                        return
                    methods = await client_reader.readexactly(header[1])
                    if AUTH_NONE not in methods:
                        client_writer.write(bytes([SOCKS_VERSION, AUTH_NO_ACCEPTABLE]))
                        await client_writer.drain()
                        return
                    client_writer.write(bytes([SOCKS_VERSION, AUTH_NONE]))
                    await client_writer.drain()
                    request_bytes = await _read_socks5_request(client_reader)
            except ValueError:
                with suppress(OSError):
                    client_writer.write(SOCKS5_ATYP_NOT_SUPPORTED)
                    await client_writer.drain()
                return
            except (
                OSError,
                TimeoutError,
                asyncio.IncompleteReadError,
                Socks5BridgeError,
            ):
                return

            try:
                async with asyncio.timeout(HANDSHAKE_TIMEOUT_SECONDS):
                    upstream_reader, upstream_writer = await _authenticate_upstream(
                        upstream, user_bytes, pass_bytes
                    )
                    upstream_writer.write(request_bytes)
                    await upstream_writer.drain()
            except (
                OSError,
                TimeoutError,
                asyncio.IncompleteReadError,
                Socks5BridgeError,
            ) as error:
                logger.debug(
                    "Помилка з'єднання з апстрім SOCKS5-проксі {}:{}: {}",
                    upstream.host,
                    upstream.port,
                    error,
                )
                with suppress(OSError):
                    client_writer.write(SOCKS5_GENERAL_FAILURE)
                    await client_writer.drain()
                return

            await _relay(client_reader, client_writer, upstream_reader, upstream_writer)
        finally:
            if upstream_writer is not None:
                await _close_writer(upstream_writer)
            await _close_writer(client_writer)
            if current_task is not None:
                active_tasks.discard(current_task)

    server = await asyncio.start_server(_handle_client, host="127.0.0.1", port=0)
    local_port: int | None = None
    try:
        sockets = server.sockets
        if not sockets:
            raise Socks5BridgeError("Не вдалося отримати порт локального SOCKS5-мосту")
        local_port = sockets[0].getsockname()[1]
        logger.debug(
            "Локальний SOCKS5-міст запущено на 127.0.0.1:{} -> {}:{}",
            local_port,
            upstream.host,
            upstream.port,
        )
        yield ProxyConfig(scheme="socks5", host="127.0.0.1", port=local_port)
    finally:
        server.close()
        for task in list(active_tasks):
            task.cancel()
        if active_tasks:
            await asyncio.gather(*active_tasks, return_exceptions=True)
        with suppress(OSError):
            await server.wait_closed()
        if local_port is not None:
            logger.debug("Локальний SOCKS5-міст зупинено (порт {})", local_port)
