# Public API

Football signals for partners. Three entry points share one API key:

| Endpoint | Transport | Purpose |
| --- | --- | --- |
| `GET /api/v1/settings` | HTTP | Key configuration and the systems available to it |
| `GET /api/v1/bets` | HTTP | Fresh signals, paged |
| `/ws/v1/bets` | WebSocket | Live stream of signals |

Base URLs:

- HTTP: `https://aibetting.live/partner`
- WebSocket: `wss://aibetting.live/partner`

## Authentication

The key is created in the admin panel (API keys page) and sent in a header. No other credentials are needed.

| Transport | Header |
| --- | --- |
| HTTP | `X-Betting-Key: <key>` |
| WebSocket | `X-Betting-WS-Key: <key>` |

The key value is the same for both. The key carries its own settings:

| Setting | Meaning |
| --- | --- |
| `domain` | Bet365 region suffix (`.com`, `.gr`, `.co.uk`). Used to build `bet_link` |
| `system_ids` | Systems the key may read. Empty list means every working system |
| `websocket_enabled` | Whether the key may open a WebSocket |
| `max_requests_per_second` | Rate limit. No limit when unset |
| `is_active` | A disabled key is rejected everywhere |

"Working system" means a system that is not test, hidden, built-in or stats-only.

## Rate limit

`max_requests_per_second` is counted per key, per second, across HTTP and WebSocket connection attempts. Going over it returns `429 rate_limited` (WebSocket close code `4429`). A key with no limit is never throttled

## GET /api/v1/settings

Returns the configuration of the key and the systems it can read. Nothing is changed by this call. It does not increase the key request counter.

```bash
curl "https://aibetting.live/partner/api/v1/settings" \
  -H "X-Betting-Key: YOUR_API_KEY"
```

Response `200`:

```json
{
  "status": "ok",
  "is_active": true,
  "domain": ".gr",
  "websocket_enabled": true,
  "max_requests_per_second": 5,
  "count": 2,
  "systems": [
    { "id": 1, "name": "System A" },
    { "id": 2, "name": "System B" }
  ]
}
```

| Field | Type | Description |
| --- | --- | --- |
| `status` | string | `"ok"` |
| `is_active` | bool | Key state. A disabled key gets `403 key_disabled` instead of this response |
| `domain` | string | Bet365 region suffix of the key |
| `websocket_enabled` | bool | Whether `/ws/v1/bets` is open for this key |
| `max_requests_per_second` | int or null | Rate limit, `null` means no limit |
| `count` | int | Number of systems in `systems` |
| `systems` | object[] | Systems available to the key, sorted by `id` |

The ids from `systems` are the values accepted by the `systems` parameter of `/bets` and `/ws/v1/bets`.

## GET /api/v1/bets

Signals from the last 300 seconds, newest first, 50 per page. An empty `items` means there are no fresh signals.

```bash
curl "https://aibetting.live/partner/api/v1/bets?systems=1,2&odds_min=1.8&page=0" \
  -H "X-Betting-Key: YOUR_API_KEY"
```

### Query parameters

All parameters are optional.

| Parameter | Type | Description |
| --- | --- | --- |
| `page` | int | Page number, starting at 0. Default `0` |
| `systems` | int list | System ids, comma separated or repeated (`systems=1,2` or `systems=1&systems=2`). Default: every system of the key |
| `league` | string | League name contains this text, up to 255 characters |
| `match` | string | Match contains this text, up to 255 characters |
| `home` | string | Home team contains this text, up to 255 characters |
| `away` | string | Away team contains this text, up to 255 characters |
| `odds_min` | number | Odds greater than or equal to the value, not negative |
| `odds_max` | number | Odds less than or equal to the value, not negative. Must not be lower than `odds_min` |

Requesting a system the key cannot read returns `403 systems_forbidden`.

### Response

```json
{
  "status": "ok",
  "total": 1,
  "pages": 1,
  "page": 0,
  "per_page": 50,
  "items": [
    {
      "id": 1,
      "sport": "Soccer",
      "league": "Argentina Nacional Reserve League",
      "home": "CA Atlanta Reserves",
      "away": "CD Moron Reserves",
      "bet": "Home Win",
      "bet_name": "CA Atlanta Reserves",
      "odds": 2.38,
      "min_odds": 2.09,
      "bet_link": "https://www.bet365.gr/#/IP/EV151416793152C1",
      "system": { "id": 3, "name": "System C" },
      "result": null,
      "created_at": "2026-12-15T10:21:04Z"
    }
  ]
}
```

| Field | Type | Description |
| --- | --- | --- |
| `status` | string | `"ok"` on success |
| `total` | int | Signals matching the filters across all pages |
| `pages` | int | Number of pages, `0` when nothing matched |
| `page` | int | Current page |
| `per_page` | int | Page size, always `50` |
| `items` | Bet item[] | Signals on this page |

## Bet item

One signal. The same shape in `/bets` items and in WebSocket `data`.

| Field | Type | Description |
| --- | --- | --- |
| `id` | int | Signal id. Use it to match `bet_update` with an earlier `bet_new` |
| `sport` | string | Always `"Soccer"` for now |
| `league` | string | League name as Bet365 shows it |
| `home` | string | Home team |
| `away` | string | Away team |
| `bet` | string | Market to bet on, for example `"Home Win"` or `"Over 2.5"` |
| `bet_name` | string | Selection to pick: the team name for Home and Away bets, otherwise the same as `bet` |
| `odds` | float or null | Odds at the moment the signal was sent |
| `min_odds` | float or null | Lowest odds still worth taking. `null` when the system sets no limit |
| `bet_link` | string or null | Bet365 live match page on the domain of the key. `null` until the match is found |
| `system` | object | System that produced the signal: `id` and `name` |
| `result` | string or null | `"hit"`, `"miss"` or `"return"` once settled, `null` while the match is running |
| `created_at` | ISO 8601 | When the signal arrived, UTC |

## WebSocket /ws/v1/bets

Live stream. The server only sends, the client sends nothing. The connection needs `websocket_enabled` on the key.

```bash
curl --no-buffer "wss://aibetting.live/partner/ws/v1/bets?systems=1,2" \
  -H "X-Betting-WS-Key: YOUR_API_KEY"
```

```python
import asyncio
import aiohttp


async def main():
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(
            "wss://aibetting.live/partner/ws/v1/bets",
            headers={"X-Betting-WS-Key": "YOUR_API_KEY"},
            heartbeat=30,
        ) as ws:
            async for message in ws:
                print(message.json())


asyncio.run(main())
```

Query parameter: `systems` works the same way as in `/bets`. The filters of `/bets` are not available on the stream. The server pings every 30 seconds, keep a client that answers pings (most libraries do this by default).

### Frames

Every frame is JSON with a `type` field.

| `type` | When | Payload |
| --- | --- | --- |
| `connected` | First frame | `systems`: list of `{id, name}` this connection will receive |
| `bet_new` | A new signal was sent | `data`: Bet item |
| `bet_update` | A signal changed: `bet_link` was found or the result arrived | `data`: Bet item |
| `error` | Right before the server closes the connection | `error`: `{code, message, ...}` |

```json
{ "type": "connected", "systems": [{ "id": 1, "name": "System A" }] }
{ "type": "bet_new", "data": { "id": 7, "bet": "Home Win", "result": null } }
{ "type": "bet_update", "data": { "id": 7, "bet": "Home Win", "result": "hit" } }
```

Access is rechecked on every delivery. If the key is deleted, disabled or loses access to a system mid-connection, the server sends an `error` frame and closes.

### Close codes

The code is `4000` plus the HTTP status of the matching error. The `error` frame before the close carries the error code.

| Error code | Close code | Reason |
| --- | --- | --- |
| `missing_key`, `invalid_key` | `4401` | No `X-Betting-WS-Key` header, unknown key or the key was deleted |
| `key_disabled`, `websocket_disabled` | `4403` | Key is off or WebSocket access is not enabled for it |
| `systems_forbidden` | `4403` | A requested system is not available |
| `invalid_param` | `4400` | `systems` is malformed |
| `rate_limited` | `4429` | Too many connection attempts per second |

## Errors

HTTP errors have the body:

```json
{
  "status": "error",
  "error": { "code": "systems_forbidden", "message": "No access to systems: 7", "systems": [7] }
}
```

| Code | HTTP | Description |
| --- | --- | --- |
| `missing_key` | 401 | Key header is missing |
| `invalid_key` | 401 | Key does not exist |
| `key_disabled` | 403 | Key is switched off in the admin panel |
| `websocket_disabled` | 403 | WebSocket access is not enabled for this key (WebSocket only) |
| `systems_forbidden` | 403 | Key has no access to some requested systems. `error.systems` lists them |
| `invalid_param` | 400 | A query parameter is malformed. `error.param` names it |
| `rate_limited` | 429 | More requests per second than the key allows |
