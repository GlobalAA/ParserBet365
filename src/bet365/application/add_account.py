from bet365.application.ports import SecretCipher
from bet365.domain.account import Account, AccountRepository
from bet365.domain.proxy import ProxyConfig


class AddAccount:
    def __init__(self, repository: AccountRepository, cipher: SecretCipher) -> None:
        self._repository = repository
        self._cipher = cipher

    async def execute(
        self,
        email: str,
        password: str,
        profile_path: str,
        api_token: str,
        domain: str,
        proxy: ProxyConfig | None = None,
        systems: tuple[int, ...] = (),
    ) -> None:
        encrypted_proxy = (
            self._cipher.encrypt(proxy.to_url()) if proxy is not None else None
        )
        await self._repository.add(
            Account(
                email=email,
                encrypted_password=self._cipher.encrypt(password),
                profile_path=profile_path,
                encrypted_proxy=encrypted_proxy,
                encrypted_api_token=self._cipher.encrypt(api_token),
                domain=domain,
                systems=systems,
            )
        )
