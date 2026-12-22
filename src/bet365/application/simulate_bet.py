import logging
from decimal import Decimal

from bet365.application.account_session import (
    ensure_account_logged_in,
    launch_account_session,
)
from bet365.application.bet_slip import (
    BetPlacementResult,
    format_stake_amount,
    log_bet_placement,
    place_bet,
)
from bet365.application.ports import BrowserLauncher, SecretCipher
from bet365.domain.account import (
    AccountRepository,
    NoAccountsError,
    apply_bet365_domain,
)

logger = logging.getLogger(__name__)


class SimulateBet:
    def __init__(
        self,
        repository: AccountRepository,
        browser: BrowserLauncher,
        cipher: SecretCipher,
    ) -> None:
        self._repository = repository
        self._browser = browser
        self._cipher = cipher

    async def execute(
        self,
        *,
        start_url: str,
        bet_url: str,
        bet_name: str,
        stake_amount: Decimal = Decimal(1),
    ) -> BetPlacementResult | None:
        account = await self._repository.get_first()
        if account is None:
            raise NoAccountsError

        formatted_stake = format_stake_amount(stake_amount)
        target_bet_url = apply_bet365_domain(bet_url.strip(), account.domain)
        result: BetPlacementResult | None = None

        async with launch_account_session(
            account, self._browser, self._cipher
        ) as session:
            account_data = await ensure_account_logged_in(
                session,
                account=account,
                cipher=self._cipher,
                start_url=start_url,
            )
            if account_data is not None and not session.is_closed:
                await session.open_page(target_bet_url)
                if not session.is_closed:
                    logger.info("Відкрито тестовий матч: %s", target_bet_url)
                    result = await place_bet(
                        session,
                        bet_name=bet_name,
                        stake_amount=formatted_stake,
                    )
                    if not session.is_closed:
                        log_bet_placement(
                            f"Тестова ставка ({bet_name})",
                            result,
                        )

            await session.wait_until_closed()
            return result
