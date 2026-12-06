from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from app.models import PatientAccount, PatientLoginResponse
from app.storage import ReportRepository


class AuthenticationError(Exception):
    def __init__(self, message: str, status_code: int = 401):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class PatientAuthService:
    def __init__(
        self,
        repository: ReportRepository,
        identity_secret: str,
        session_ttl_hours: int,
    ):
        self.repository = repository
        self.identity_secret = identity_secret.encode("utf-8")
        self.session_ttl = timedelta(hours=max(1, session_ttl_hours))

    def login(self, phone: str, name: str) -> PatientLoginResponse:
        phone_hash = self._phone_hash(phone)
        patient = self.repository.get_patient_by_phone_hash(phone_hash)
        if patient is None:
            patient = self.repository.create_patient(
                name=name,
                phone_hash=phone_hash,
                phone_masked=self._mask_phone(phone),
            )
        elif not hmac.compare_digest(
            patient.name.encode("utf-8"),
            name.encode("utf-8"),
        ):
            raise AuthenticationError("手机号与姓名不匹配")
        else:
            patient = self.repository.touch_patient_login(patient.patient_id)

        if patient is None:
            raise AuthenticationError("无法创建患者账户", status_code=500)

        now = datetime.now()
        self.repository.purge_expired_sessions(now)
        token = secrets.token_urlsafe(32)
        expires_at = now + self.session_ttl
        self.repository.create_session(
            token_hash=self._token_hash(token),
            patient_id=patient.patient_id,
            expires_at=expires_at,
        )
        return PatientLoginResponse(
            access_token=token,
            expires_at=expires_at,
            patient=patient,
        )

    def authenticate(self, token: str) -> PatientAccount:
        if not token:
            raise AuthenticationError("请先输入手机号和姓名登录")
        patient = self.repository.get_patient_by_session(
            self._token_hash(token),
            datetime.now(),
        )
        if patient is None:
            raise AuthenticationError("登录状态已失效，请重新登录")
        return patient

    def logout(self, token: str) -> None:
        if token:
            self.repository.delete_session(self._token_hash(token))

    def _phone_hash(self, phone: str) -> str:
        return hmac.new(
            self.identity_secret,
            phone.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _mask_phone(phone: str) -> str:
        return f"{phone[:3]}****{phone[-4:]}"
