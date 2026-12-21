from decimal import Decimal

from loguru import logger

from bet365.application.account_session import (
    launch_account_session,
    open_and_login_account,
    wait_for_manual_login,
)
from bet365.application.bet_slip import (
    BetPreparationResult,
    format_stake_amount,
    log_bet_preparation,
    prepare_bet_slip,
)
from bet365.application.ports import BrowserLauncher, SecretCipher
from bet365.domain.account import (
    AccountRepository,
    NoAccountsError,
    apply_bet365_domain,
)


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
    ) -> BetPreparationResult | None:
        account = await self._repository.get_first()
        if account is None:
            raise NoAccountsError

        formatted_stake = format_stake_amount(stake_amount)
        target_bet_url = apply_bet365_domain(bet_url.strip(), account.domain)
        result: BetPreparationResult | None = None

        async with launch_account_session(
            account, self._browser, self._cipher
        ) as session:
            account_data = await open_and_login_account(
                session,
                account=account,
                cipher=self._cipher,
                start_url=start_url,
            )
            if account_data is None and not session.is_closed:
                logger.warning(
                    "Не вдалося виконати автоматичний логін для акаунта: {} - очікування ручного входу",
                    account.email,
                )
                account_data = await wait_for_manual_login(session, account.email)

            if account_data is not None and not session.is_closed:
                logger.info(
                    "Залогінений акаунт: {} | Баланс: {}",
                    account_data.email,
                    account_data.balance,
                )
                await session.open_page(target_bet_url)
                if not session.is_closed:
                    logger.info("Відкрито тестовий матч: {}", target_bet_url)
                    result = await prepare_bet_slip(
                        session,
                        bet_name=bet_name,
                        stake_amount=formatted_stake,
                    )
                    if not session.is_closed:
                        log_bet_preparation(
                            f"Тестова ставка ({bet_name})",
                            result,
                        )

            await session.wait_until_closed()
            return result
