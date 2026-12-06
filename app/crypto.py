from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class PayloadCipher:
    """Encrypts sensitive report fields before they are written to SQLite."""

    PREFIX = "enc:v1:"

    def __init__(self, secret: str):
        derived = hashlib.sha256(secret.encode("utf-8")).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(derived))

    def encrypt(self, value: str) -> str:
        if not value:
            return ""
        token = self._fernet.encrypt(value.encode("utf-8")).decode("ascii")
        return f"{self.PREFIX}{token}"

    def decrypt(self, value: str) -> str:
        if not value or not value.startswith(self.PREFIX):
            return value
        try:
            return self._fernet.decrypt(
                value[len(self.PREFIX) :].encode("ascii")
            ).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("加密数据无法解密，请检查 DATA_ENCRYPTION_KEY") from exc
