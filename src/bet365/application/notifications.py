from collections import Counter
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import StrEnum
from html import escape
from typing import Self

from bet365.domain.bet_signal import (
    BetPlacementStatus,
    BetSignal,
    BetStreamEventKind,
)
from bet365.domain.partner_api import PartnerSystem


class NotificationTemplate(StrEnum):
    SESSION_STARTED = (
        "<b>Старт сессии ({mode})</b>\n"
        "Аккаунт: <code>{email}</code>\n"
        "Домен: <code>{domain}</code> | Ставка: <code>{stake_amount}</code>"
    )
    START_PAGE_OPENED = (
        "<b>Открыта стартовая страница</b>\nАккаунт: <code>{email}</code>\nURL: {url}"
    )
    LOGIN_SUCCEEDED = (
        "<b>Вход выполнен успешно</b>\n"
        "Аккаунт: <code>{email}</code>\n"
        "Баланс: <b>{balance}</b>"
    )
    MANUAL_LOGIN_SUCCEEDED = (
        "<b>Ручной вход подтвержден</b>\n"
        "Аккаунт: <code>{email}</code>\n"
        "Баланс: <b>{balance}</b>"
    )
    MANUAL_LOGIN_REQUIRED = (
        "<b>Требуется ручной вход</b>\n"
        "Аккаунт: <code>{email}</code>\n"
        "Автоматический логин не удался - ожидание ручного входа в браузере"
    )
    LOGIN_ABORTED = (
        "<b>Вход не завершен</b>\n"
        "Аккаунт: <code>{email}</code> - браузер закрыт до подтверждения логина"
    )
    WS_CONNECTED = "<b>WebSocket подключен</b>\nСистемы: {systems}"
    WS_RECONNECTING = (
        "<b>WebSocket отключен</b>\n"
        "Причина: {reason}\n"
        "Повторное подключение через {delay_seconds} с"
    )
    WS_FATAL_ERROR = "<b>Фатальная ошибка WebSocket{code_suffix}</b>\n{message}"
    WS_SIGNAL_RECEIVED = (
        "<b>Сигнал [{kind}] #{signal_id}</b>\n"
        "Матч: <b>{home} - {away}</b>\n"
        "Лига: {league}\n"
        "Ставка: {bet} (<code>{bet_name}</code>) | Коэф: {odds}{min_odds_part}\n"
        "Система: {system_id} ({system_name})\n"
        "Ссылка: {bet_link}{result_line}\n"
        "Получено за сессию: <b>{unique_count}</b> уникальных матчей (событий WS: {total_events})"
    )
    WS_SIGNAL_RESULT_LINE = "\nРезультат: <b>{result}</b>"
    SIGNAL_DEQUEUED = (
        "<b>Сигнал #{signal_id} снят с очереди</b>\n"
        "Матч уже рассчитан или обработан до открытия"
    )
    SIGNAL_EXPIRED = (
        "<b>Сигнал #{signal_id} пропущен (устарел)</b>\n"
        "Матч: {home} - {away}\n"
        "Возраст сигнала: {age_seconds} с (лимит: {max_age_seconds} с)"
    )
    BET_SLIP_WAITING = (
        "<b>Купон активен</b>\n"
        "Ожидание закрытия предыдущего купона (до {timeout_seconds} с) "
        "перед открытием #{signal_id}"
    )
    BET_SLIP_BUSY = (
        "<b>Сигнал #{signal_id} пропущен (купон занят)</b>\n"
        "Поле суммы все еще видно после {timeout_seconds} с"
    )
    MATCH_OPENED = "<b>Матч открыт: {label}</b>{match_line}\nURL: {url}"
    MATCH_OPENED_TITLE_LINE = "\nМатч: {match_title}"
    MARKET_EXPANDED = (
        "<b>Маркет 1777 раскрыт: {label}</b>\n"
        "Повторный поиск выбора <code>{bet_name}</code>"
    )
    SELECTION_CLICKED = (
        "<b>Выбор найден и нажат: {label}</b>\n"
        "Выбор в маркете 1777: <code>{bet_name}</code>"
    )
    STAKE_ENTERED = (
        "<b>Сумма введена: {label}</b>\nСумма ставки: <code>{stake_amount}</code>"
    )
    PLACE_BET_CLICKED = (
        "<b>Кнопка ставки нажата: {label}</b>\n"
        "Сумма: <code>{stake_amount}</code> - ожидание подтверждения купона"
    )
    BET_PLACED = (
        "<b>Ставка подтверждена: {label}</b>\n"
        "Сумма: <b>{stake_amount}</b> (поле суммы исчезло из купона)"
    )
    BET_SELECTION_NOT_FOUND = (
        "<b>Выбор не найден: {label}</b>\nБлок выбора не найден в маркете 1777"
    )
    BET_SELECTION_BLOCKED = (
        "<b>Выбор заблокирован: {label}</b>\n"
        "Сделать ставку невозможно (присутствует ::after)"
    )
    BET_STAKE_INPUT_NOT_FOUND = (
        "<b>Поле суммы не найдено: {label}</b>\nЭлемент StakeValue не найден в купоне"
    )
    BET_PLACE_BUTTON_NOT_FOUND = (
        "<b>Кнопка ставки не найдена: {label}</b>\n"
        "Сумма {stake_amount} введена, но PlaceBetButton_TopRow не найдена"
    )
    BET_SLIP_TIMEOUT = (
        "<b>Таймаут купона: {label}</b>\n"
        "Кнопка нажата, но поле суммы все еще видно после {slip_timeout_seconds} с"
    )
    BET_RESULT_FALLBACK = "<b>Результат ставки: {label}</b>\nСтатус: {status}"
    SIGNAL_ERROR = "<b>Ошибка обработки сигнала #{signal_id}</b>\n<code>{error}</code>"
    SESSION_SUMMARY = (
        "<b>Итог сессии</b>\n"
        "Аккаунт: <code>{email}</code>\n"
        "Длительность: {duration}\n"
        "Получено через WebSocket: <b>{unique_count}</b> уникальных матчей (событий: {total_events})\n"
        "Открыто матчей: <b>{opened_count}</b>\n"
        "Поставлено ставок: <b>{placed_count}</b>"
        "{breakdown_line}"
        "{matches_section}"
    )
    SESSION_SUMMARY_BREAKDOWN_LINE = "\nДругие статусы: {items}"
    SESSION_SUMMARY_MATCHES_HEADER = "\n\n<b>Полученные матчи:</b>"
    SESSION_SUMMARY_MATCH_ROW = (
        "\n{index}. #{signal_id} | {home} - {away} | {bet} ({bet_name}) | {status}"
    )
    SESSION_SUMMARY_NO_MATCHES = "\nМатчи за сессию не поступали"
    SIMULATE_BET_SUMMARY = (
        "<b>Итог тестовой ставки</b>\n"
        "Аккаунт: <code>{email}</code>\n"
        "Длительность: {duration}\n"
        "Выбор: <code>{bet_name}</code> | Сумма: <code>{stake_amount}</code>\n"
        "Результат: <b>{status}</b>\n"
        "URL: {url}"
    )

    def render(
        self,
        *,
        raw: dict[str, str] | None = None,
        **params: object,
    ) -> str:
        values = {key: escape(str(value)) for key, value in params.items()}
        if raw:
            values.update(raw)
        return self.value.format(**values)


_STATUS_LABELS: dict[BetPlacementStatus, str] = {
    BetPlacementStatus.PLACED: "поставлено",
    BetPlacementStatus.SELECTION_NOT_FOUND: "выбор не найден",
    BetPlacementStatus.SELECTION_BLOCKED: "выбор заблокирован",
    BetPlacementStatus.STAKE_INPUT_NOT_FOUND: "поле суммы не найдено",
    BetPlacementStatus.PLACE_BET_BUTTON_NOT_FOUND: "кнопка ставки не найдена",
    BetPlacementStatus.SLIP_TIMEOUT: "таймаут купона",
    BetPlacementStatus.SLIP_BUSY: "купон занят",
    BetPlacementStatus.EXPIRED: "устарел",
}

_PLACEMENT_TEMPLATES: dict[BetPlacementStatus, NotificationTemplate] = {
    BetPlacementStatus.PLACED: NotificationTemplate.BET_PLACED,
    BetPlacementStatus.SELECTION_NOT_FOUND: NotificationTemplate.BET_SELECTION_NOT_FOUND,
    BetPlacementStatus.SELECTION_BLOCKED: NotificationTemplate.BET_SELECTION_BLOCKED,
    BetPlacementStatus.STAKE_INPUT_NOT_FOUND: NotificationTemplate.BET_STAKE_INPUT_NOT_FOUND,
    BetPlacementStatus.PLACE_BET_BUTTON_NOT_FOUND: NotificationTemplate.BET_PLACE_BUTTON_NOT_FOUND,
    BetPlacementStatus.SLIP_TIMEOUT: NotificationTemplate.BET_SLIP_TIMEOUT,
}


class NullNotifier:
    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def notify(self, message: str) -> None:
        return None


@dataclass
class SignalSessionStats:
    total_events: int = 0
    unique_signals: dict[int, BetSignal] = field(default_factory=dict)
    opened_ids: set[int] = field(default_factory=set)
    outcomes: dict[int, BetPlacementStatus] = field(default_factory=dict)
    error_ids: set[int] = field(default_factory=set)

    @property
    def unique_count(self) -> int:
        return len(self.unique_signals)

    def record_event(self, signal: BetSignal) -> None:
        self.total_events += 1
        existing = self.unique_signals.get(signal.id)
        if existing is not None:
            merged_link = (signal.bet_link or "").strip() or existing.bet_link
            merged_result = (
                signal.result if signal.result is not None else existing.result
            )
            self.unique_signals[signal.id] = replace(
                signal,
                bet_link=merged_link,
                result=merged_result,
            )
        else:
            self.unique_signals[signal.id] = signal

    def record_opened(self, signal_id: int) -> None:
        self.opened_ids.add(signal_id)

    def record_outcome(self, signal_id: int, status: BetPlacementStatus) -> None:
        self.outcomes[signal_id] = status

    def record_error(self, signal_id: int) -> None:
        self.error_ids.add(signal_id)


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours} ч {minutes} мин {secs} с"
    if minutes:
        return f"{minutes} мин {secs} с"
    return f"{secs} с"


def _format_systems_text(systems: tuple[PartnerSystem, ...]) -> str:
    return ", ".join(f"{s.id} ({s.name})" for s in systems) or "(нет)"


def format_session_started(
    email: str,
    *,
    mode: str,
    domain: str | None,
    stake_amount: str,
) -> str:
    return NotificationTemplate.SESSION_STARTED.render(
        mode=mode,
        email=email,
        domain=domain or ".com",
        stake_amount=stake_amount,
    )


def format_start_page_opened(email: str, url: str) -> str:
    return NotificationTemplate.START_PAGE_OPENED.render(email=email, url=url)


def format_login_succeeded(
    email: str,
    balance: Decimal,
    *,
    manual: bool,
) -> str:
    template = (
        NotificationTemplate.MANUAL_LOGIN_SUCCEEDED
        if manual
        else NotificationTemplate.LOGIN_SUCCEEDED
    )
    return template.render(email=email, balance=balance)


def format_manual_login_required(email: str) -> str:
    return NotificationTemplate.MANUAL_LOGIN_REQUIRED.render(email=email)


def format_login_aborted(email: str) -> str:
    return NotificationTemplate.LOGIN_ABORTED.render(email=email)


def format_ws_connected(systems: tuple[PartnerSystem, ...]) -> str:
    return NotificationTemplate.WS_CONNECTED.render(
        systems=_format_systems_text(systems)
    )


def format_ws_reconnecting(reason: str, delay_seconds: float) -> str:
    return NotificationTemplate.WS_RECONNECTING.render(
        reason=reason,
        delay_seconds=f"{delay_seconds:.0f}",
    )


def format_ws_fatal_error(message: str, *, code: str | None = None) -> str:
    return NotificationTemplate.WS_FATAL_ERROR.render(
        code_suffix=f" ({code})" if code else "",
        message=message,
    )


def format_ws_signal(
    kind: BetStreamEventKind,
    signal: BetSignal,
    *,
    unique_count: int,
    total_events: int,
) -> str:
    result_line = (
        NotificationTemplate.WS_SIGNAL_RESULT_LINE.render(result=signal.result)
        if signal.result is not None
        else ""
    )
    return NotificationTemplate.WS_SIGNAL_RECEIVED.render(
        raw={"result_line": result_line},
        kind=kind,
        signal_id=signal.id,
        home=signal.home,
        away=signal.away,
        league=signal.league,
        bet=signal.bet,
        bet_name=signal.bet_name,
        odds=signal.odds if signal.odds is not None else "-",
        min_odds_part=f" (мин: {signal.min_odds})"
        if signal.min_odds is not None
        else "",
        system_id=signal.system.id,
        system_name=signal.system.name,
        bet_link=signal.bet_link or "еще не поступила",
        unique_count=unique_count,
        total_events=total_events,
    )


def format_signal_dequeued(signal_id: int) -> str:
    return NotificationTemplate.SIGNAL_DEQUEUED.render(signal_id=signal_id)


def format_signal_expired(
    signal: BetSignal,
    age_seconds: float,
    max_age_seconds: int,
) -> str:
    return NotificationTemplate.SIGNAL_EXPIRED.render(
        signal_id=signal.id,
        home=signal.home,
        away=signal.away,
        age_seconds=f"{age_seconds:.0f}",
        max_age_seconds=max_age_seconds,
    )


def format_bet_slip_waiting(signal_id: int, timeout_seconds: float) -> str:
    return NotificationTemplate.BET_SLIP_WAITING.render(
        signal_id=signal_id,
        timeout_seconds=f"{timeout_seconds:.0f}",
    )


def format_bet_slip_busy(signal_id: int, timeout_seconds: float) -> str:
    return NotificationTemplate.BET_SLIP_BUSY.render(
        signal_id=signal_id,
        timeout_seconds=f"{timeout_seconds:.0f}",
    )


def format_match_opened(
    label: str,
    url: str,
    *,
    match_title: str | None = None,
) -> str:
    match_line = (
        NotificationTemplate.MATCH_OPENED_TITLE_LINE.render(match_title=match_title)
        if match_title
        else ""
    )
    return NotificationTemplate.MATCH_OPENED.render(
        raw={"match_line": match_line},
        label=label,
        url=url,
    )


def format_market_expanded(label: str, bet_name: str) -> str:
    return NotificationTemplate.MARKET_EXPANDED.render(label=label, bet_name=bet_name)


def format_selection_clicked(label: str, bet_name: str) -> str:
    return NotificationTemplate.SELECTION_CLICKED.render(label=label, bet_name=bet_name)


def format_stake_entered(label: str, stake_amount: str) -> str:
    return NotificationTemplate.STAKE_ENTERED.render(
        label=label,
        stake_amount=stake_amount,
    )


def format_place_bet_clicked(label: str, stake_amount: str) -> str:
    return NotificationTemplate.PLACE_BET_CLICKED.render(
        label=label,
        stake_amount=stake_amount,
    )


def format_bet_placement_result(
    label: str,
    status: BetPlacementStatus,
    stake_amount: str,
    *,
    slip_timeout_seconds: float,
) -> str:
    template = _PLACEMENT_TEMPLATES.get(
        status,
        NotificationTemplate.BET_RESULT_FALLBACK,
    )
    return template.render(
        label=label,
        stake_amount=stake_amount,
        slip_timeout_seconds=f"{slip_timeout_seconds:.0f}",
        status=_STATUS_LABELS.get(status, status.value),
    )


def format_signal_error(signal_id: int, error: str) -> str:
    return NotificationTemplate.SIGNAL_ERROR.render(signal_id=signal_id, error=error)


def _describe_signal_status(signal_id: int, stats: SignalSessionStats) -> str:
    status = stats.outcomes.get(signal_id)
    if status is not None:
        return _STATUS_LABELS.get(status, status.value)
    if signal_id in stats.error_ids:
        return "ошибка"
    if signal_id in stats.opened_ids:
        return "открыто"
    signal = stats.unique_signals[signal_id]
    if signal.result is not None:
        return f"рассчитано ({signal.result})"
    if not signal.bet_link:
        return "без ссылки"
    return "не обработано"


def format_session_summary(
    email: str,
    *,
    duration_seconds: float,
    stats: SignalSessionStats,
) -> str:
    counts = Counter(stats.outcomes.values())
    breakdown_items = [
        (BetPlacementStatus.SELECTION_NOT_FOUND, "не найден выбор"),
        (BetPlacementStatus.SELECTION_BLOCKED, "заблокировано"),
        (BetPlacementStatus.STAKE_INPUT_NOT_FOUND, "нет поля суммы"),
        (BetPlacementStatus.PLACE_BET_BUTTON_NOT_FOUND, "нет кнопки ставки"),
        (BetPlacementStatus.SLIP_TIMEOUT, "таймаут купона"),
        (BetPlacementStatus.SLIP_BUSY, "купон занят"),
        (BetPlacementStatus.EXPIRED, "устарели"),
    ]
    non_zero = [
        f"{label}: {counts[status]}"
        for status, label in breakdown_items
        if counts[status] > 0
    ]
    if stats.error_ids:
        non_zero.append(f"ошибок: {len(stats.error_ids)}")

    breakdown_line = (
        NotificationTemplate.SESSION_SUMMARY_BREAKDOWN_LINE.render(
            items=", ".join(non_zero)
        )
        if non_zero
        else ""
    )

    if stats.unique_signals:
        match_rows = [NotificationTemplate.SESSION_SUMMARY_MATCHES_HEADER.value]
        for idx, signal in enumerate(stats.unique_signals.values(), start=1):
            match_rows.append(
                NotificationTemplate.SESSION_SUMMARY_MATCH_ROW.render(
                    index=idx,
                    signal_id=signal.id,
                    home=signal.home,
                    away=signal.away,
                    bet=signal.bet,
                    bet_name=signal.bet_name,
                    status=_describe_signal_status(signal.id, stats),
                )
            )
        matches_section = "".join(match_rows)
    else:
        matches_section = NotificationTemplate.SESSION_SUMMARY_NO_MATCHES.value

    return NotificationTemplate.SESSION_SUMMARY.render(
        raw={
            "breakdown_line": breakdown_line,
            "matches_section": matches_section,
        },
        email=email,
        duration=_format_duration(duration_seconds),
        unique_count=stats.unique_count,
        total_events=stats.total_events,
        opened_count=len(stats.opened_ids),
        placed_count=counts[BetPlacementStatus.PLACED],
    )


def format_session_summary_log(
    email: str,
    *,
    duration_seconds: float,
    stats: SignalSessionStats,
) -> str:
    counts = Counter(stats.outcomes.values())
    header = (
        f"Підсумок сесії ({email}) | Тривалість: {_format_duration(duration_seconds)} | "
        f"Унікальних матчів WS: {stats.unique_count} (подій: {stats.total_events}) | "
        f"Відкрито: {len(stats.opened_ids)} | Поставлено: {counts[BetPlacementStatus.PLACED]}"
    )
    if not stats.unique_signals:
        return header
    matches = "; ".join(
        f"#{s.id} {s.home} - {s.away} [{s.bet_name}: {_describe_signal_status(s.id, stats)}]"
        for s in stats.unique_signals.values()
    )
    return f"{header} | Матчі: {matches}"


def format_simulate_bet_summary(
    email: str,
    *,
    url: str,
    bet_name: str,
    stake_amount: str,
    status: BetPlacementStatus | None,
    duration_seconds: float,
) -> str:
    status_label = (
        _STATUS_LABELS.get(status, status.value)
        if status is not None
        else "прервано / не завершено"
    )
    return NotificationTemplate.SIMULATE_BET_SUMMARY.render(
        email=email,
        duration=_format_duration(duration_seconds),
        bet_name=bet_name,
        stake_amount=stake_amount,
        status=status_label,
        url=url,
    )
