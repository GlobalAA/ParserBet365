import logging
import time
from decimal import Decimal

from bet365.application.account_session import (
    AccountSessionData,
    ensure_account_logged_in,
    launch_account_session,
)
from bet365.application.bet_signal_watcher import BetSignalWatcher
from bet365.application.bet_slip import format_stake_amount
from bet365.application.notifications import (
    NullNotifier,
    SignalSessionStats,
    format_session_started,
    format_session_summary,
    format_session_summary_log,
)
from bet365.application.ports import (
    BrowserLauncher,
    Notifier,
    PartnerSignalStream,
    SecretCipher,
)
from bet365.domain.account import (
    AccountApiTokenNotConfiguredError,
    AccountRepository,
    NoAccountsError,
)
from bet365.domain.bet_signal import (
    DEFAULT_MAX_SIGNAL_AGE_SECONDS,
    BetSignalRepository,
)

logger = logging.getLogger(__name__)


class OpenAccountBrowser:
    def __init__(
        self,
        repository: AccountRepository,
        bet_repository: BetSignalRepository,
        browser: BrowserLauncher,
        cipher: SecretCipher,
        signal_stream: PartnerSignalStream,
        notifier: Notifier | None = None,
    ) -> None:
        self._repository = repository
        self._bet_repository = bet_repository
        self._browser = browser
        self._cipher = cipher
        self._signal_stream = signal_stream
        self._notifier = notifier or NullNotifier()

    async def execute(
        self,
        start_url: str,
        *,
        stake_amount: Decimal = Decimal(1),
        max_signal_age_seconds: int = DEFAULT_MAX_SIGNAL_AGE_SECONDS,
    ) -> AccountSessionData | None:
        account = await self._repository.get_first()
        if account is None:
            raise NoAccountsError
        if account.id is None or not account.encrypted_api_token:
            raise AccountApiTokenNotConfiguredError(account.email)

        api_token = self._cipher.decrypt(account.encrypted_api_token)
        formatted_stake = format_stake_amount(stake_amount)
        started_at = time.monotonic()
        stats = SignalSessionStats()

        await self._notifier.notify(
            format_session_started(
                account.email,
                mode="live",
                domain=account.domain,
                stake_amount=formatted_stake,
            )
        )

        try:
            async with (
                launch_account_session(account, self._browser, self._cipher) as session,
                BetSignalWatcher(
                    account_id=account.id,
                    account_domain=account.domain,
                    api_token=api_token,
                    systems=account.systems,
                    stake_amount=formatted_stake,
                    session=session,
                    bet_repository=self._bet_repository,
                    signal_stream=self._signal_stream,
                    notifier=self._notifier,
                    max_signal_age_seconds=max_signal_age_seconds,
                ) as watcher,
            ):
                stats = watcher.stats
                account_data = await ensure_account_logged_in(
                    session,
                    account=account,
                    cipher=self._cipher,
                    start_url=start_url,
                    notifier=self._notifier,
                )
                if account_data is not None:
                    watcher.notify_login_ready()

                await session.wait_until_closed()
                return account_data
        finally:
            duration = time.monotonic() - started_at
            logger.info(
                "%s",
                format_session_summary_log(
                    account.email,
                    duration_seconds=duration,
                    stats=stats,
                ),
            )
            await self._notifier.notify(
                format_session_summary(
                    account.email,
                    duration_seconds=duration,
                    stats=stats,
                )
            )
