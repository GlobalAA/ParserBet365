# AGENTS.md (bet365)

Локальні правила для автоматизації браузера в цьому проєкті

## Кліки та введення тексту

- У шарі `application` для будь-якої взаємодії з елементами сторінки використовуй виключно методи порту `BrowserSession` із `src/bet365/application/ports.py`:
  - `session.click(...)` - для кліків по елементах (підтримує `index`, `container_selector`, `container_index`);
  - `session.click_if_visible(...)` - для опціональних елементів (банери, попапи);
  - `session.type_text(...)` - для введення тексту в інпути (автоматично виконує наведення і клік перед набором, підтримує `clear_first`, `index`, `container_selector`, `container_index`).
- У шарі `infrastructure` (`src/bet365/infrastructure/browser_actions.py`) для низькорівневої роботи з локаторами використовуй виключно:
  - `click_locator(...)` - скрол, випадковий jitter у межах елемента, плавне переміщення миші та клік;
  - `type_into_locator(...)` - викликає `click_locator(...)`, за потреби очищає поле й набирає текст із випадковою затримкою.
- Заборонено викликати напряму сирі `locator.click()`, `locator.fill()` або виконувати пошук і кліки через `page.evaluate(...)` - використовуй нативні локатори Patchright та наші стелс-функції.

## Константи затримок

- Єдине джерело констант затримок - `src/bet365/application/ports.py`:
  - `DEFAULT_CLICK_DELAY_SECONDS` - затримка перед кожним кліком (застосовується за замовчуванням у `click`, `click_if_visible` та `type_text`);
  - `DEFAULT_TYPE_DELAY_MS` - діапазон затримки введення тексту в мілісекундах (застосовується за замовчуванням у `type_text` і `type_into_locator`).
- Не хардкодь окремі затримки кліків і вводу в юзкейсах без явної потреби - покладайся на дефолтні константи з `ports.py`

## Публічне API сигналів (aibetting.live)

Повна специфікація зберігається в `docs/PUBLIC_API.md`. Нижче - ключові моменти для інтеграції

### Базові URL та ендпоїнти

- HTTP: `https://aibetting.live/partner`
  - `GET /api/v1/settings` - повертає конфігурацію ключа (`is_active`, `domain`, `websocket_enabled`, `max_requests_per_second`, `count`, `systems`) і доступні робочі системи (відсортовані за `id`). Не збільшує лічильник запитів ключа
  - `GET /api/v1/bets` - свіжі сигнали за останні 300 секунд, від новіших до старіших, по 50 на сторінку (`per_page` завжди `50`, `page` починається з `0`). Опціональні query-параметри: `page`, `systems` (`systems=1,2` або `systems=1&systems=2`), `league`, `match`, `home`, `away` (підрядок, до 255 символів), `odds_min`, `odds_max` (невід'ємні, `odds_max >= odds_min`)
- WebSocket: `wss://aibetting.live/partner`
  - `/ws/v1/bets` - односторонній лайв-стрім сигналів (клієнт нічого не надсилає). Підтримує лише query-параметр `systems`; інші фільтри з `/bets` недоступні. Сервер надсилає ping кожні 30 секунд - клієнт має відповідати на ping (heartbeat)

### Автентифікація, ключ та rate limit

- Один і той самий API-ключ передається в заголовку:
  - HTTP: `X-Betting-Key: <key>`
  - WebSocket: `X-Betting-WS-Key: <key>`
- Налаштування ключа:
  - `domain` - регіональний суфікс Bet365 (`.com`, `.gr`, `.co.uk`), використовується для формування `bet_link`
  - `system_ids` - дозволені системи; порожній список означає всі робочі системи (крім test, hidden, built-in і stats-only)
  - `websocket_enabled` - чи дозволено підключення до `/ws/v1/bets`
  - `max_requests_per_second` - ліміт запитів за секунду на ключ (сумарно на HTTP і спроби підключення WebSocket); `null` означає без ліміту
  - `is_active` - вимкнений ключ відхиляється всюди (`403 key_disabled` / WS `4403`)

### Структура сигналу (`Bet item`)

Однакова для елементів `items` у `GET /api/v1/bets` та поля `data` у WebSocket:

- `id` (`int`) - ідентифікатор сигналу; використовується для зіставлення `bet_update` із попереднім `bet_new`
- `sport` (`str`) - наразі завжди `"Soccer"`
- `league`, `home`, `away` (`str`) - назви ліги та команд у форматі Bet365
- `bet` (`str`) - маркет ставки (наприклад, `"Home Win"`, `"Over 2.5"`)
- `bet_name` (`str`) - вибір для ставки: назва команди для Home/Away ставок, інакше дорівнює `bet`
- `odds` (`float | null`) - коефіцієнт на момент відправки сигналу
- `min_odds` (`float | null`) - мінімальний прийнятний коефіцієнт (`null`, якщо система не задає обмеження)
- `bet_link` (`str | null`) - посилання на лайв-матч Bet365 на домені ключа; може бути `null`, доки матч не знайдено, і надійти пізніше в `bet_update`
- `system` (`{id, name}`) - система-джерело сигналу (ідентифікатори відповідають `Account.systems` у домені)
- `result` (`"hit" | "miss" | "return" | null`) - результат після розрахунку, `null` під час матчу
- `created_at` (ISO 8601 UTC) - час надходження сигналу

### WebSocket-фрейми та життєвий цикл з'єднання

Кожен фрейм - JSON із полем `type`:

- `connected` - перший фрейм після підключення, містить `systems: [{id, name}]`
- `bet_new` - новий сигнал (`data`: `Bet item`)
- `bet_update` - оновлення існуючого сигналу (з'явився `bet_link` або надійшов `result`; `data`: `Bet item`)
- `error` - надсилається безпосередньо перед закриттям з'єднання (`error: {code, message, ...}`)

Доступ перевіряється при кожній доставці: якщо ключ видалено, вимкнено або він втратив доступ до системи під час з'єднання, сервер надсилає фрейм `error` і закриває сокет

### Помилки (HTTP та WebSocket)

Формат HTTP-помилки: `{"status": "error", "error": {"code": "...", "message": "...", ...}}`. Коди закриття WebSocket формуються як `4000 + HTTP status`:

- `400` / `4400` (`invalid_param`) - некоректний query-параметр (в HTTP вказано `error.param`)
- `401` / `4401` (`missing_key`, `invalid_key`) - відсутній заголовок ключа, невідомий або видалений ключ
- `403` / `4403` (`key_disabled`, `websocket_disabled`, `systems_forbidden`) - ключ вимкнено, WS заборонено для ключа або запитано недоступні системи (в HTTP вказано `error.systems`)
- `429` / `4429` (`rate_limited`) - перевищено `max_requests_per_second`
