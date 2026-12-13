import binascii

from cryptography.fernet import Fernet, InvalidToken


class CipherError(Exception):
    pass


class FernetCipher:
    def __init__(self, key: str) -> None:
        if not key:
            raise CipherError("Порожній BET365_ENCRYPTION_KEY")
        try:
            self._fernet = Fernet(key.encode())
        except (ValueError, binascii.Error) as error:
            raise CipherError("Некоректний формат BET365_ENCRYPTION_KEY") from error

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, encrypted_value: str) -> str:
        try:
            return self._fernet.decrypt(encrypted_value.encode()).decode()
        except InvalidToken as error:
            raise CipherError(
                "Не вдалося розшифрувати дані: ключ не підходить або дані пошкоджено"
            ) from error
