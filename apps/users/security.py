import base64
import hashlib
import hmac
import io
import secrets
from datetime import timedelta

import pyotp
import qrcode
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from apps.users.models import (
    MfaVerificationAttempt,
    RecoveryCode,
    TrustedDevice,
    User,
)

MFA_WINDOW = timedelta(minutes=15)
MFA_MAX_ATTEMPTS = 10
TRUSTED_DEVICE_LIFETIME = timedelta(days=30)
RECOVERY_CODE_COUNT = 10


class MfaEncryptionError(ImproperlyConfigured):
    pass


def _fernet():
    configured_key = settings.MFA_ENCRYPTION_KEY
    if configured_key:
        key = configured_key.encode()
    else:
        key = base64.urlsafe_b64encode(
            hmac.new(
                settings.SECRET_KEY.encode(),
                b"knowcents/totp-secret/v1",
                hashlib.sha256,
            ).digest()
        )
    try:
        return Fernet(key)
    except (TypeError, ValueError) as error:
        raise MfaEncryptionError(
            "DJANGO_MFA_ENCRYPTION_KEY must be a valid Fernet key."
        ) from error


def encrypt_totp_secret(secret):
    return _fernet().encrypt(secret.encode()).decode()


def decrypt_totp_secret(encrypted_secret):
    try:
        return _fernet().decrypt(encrypted_secret.encode()).decode()
    except (InvalidToken, UnicodeDecodeError) as error:
        raise MfaEncryptionError(
            "The stored authenticator secret cannot be decrypted. Check the MFA encryption key."
        ) from error


def matching_totp_counter(secret, code):
    code = (code or "").strip().replace(" ", "")
    if len(code) != 6 or not code.isdigit():
        return None
    totp = pyotp.TOTP(secret)
    current_counter = totp.timecode(timezone.now())
    for counter in (current_counter - 1, current_counter, current_counter + 1):
        if hmac.compare_digest(totp.generate_otp(counter), code):
            return counter
    return None


def verify_mfa_factor(user, code):
    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=user.pk)
        normalized_code = (code or "").replace("-", "").replace(" ", "").upper()
        if len(normalized_code) == 20 and all(
            character in "0123456789ABCDEF" for character in normalized_code
        ):
            candidate_hash = hashlib.sha256(normalized_code.encode()).hexdigest()
            for recovery_code in RecoveryCode.objects.select_for_update().filter(
                user=locked_user,
                used_at__isnull=True,
            ):
                if hmac.compare_digest(candidate_hash, recovery_code.code_hash):
                    recovery_code.used_at = timezone.now()
                    recovery_code.save(update_fields=("used_at",))
                    return True
        elif len(normalized_code) == 6 and normalized_code.isdigit():
            secret = decrypt_totp_secret(locked_user.totp_secret_encrypted)
            counter = matching_totp_counter(secret, code)
            if (
                counter is not None
                and (
                    locked_user.totp_last_counter is None
                    or counter > locked_user.totp_last_counter
                )
            ):
                locked_user.totp_last_counter = counter
                locked_user.save(update_fields=("totp_last_counter",))
                return True
    return False


def create_recovery_codes(user):
    RecoveryCode.objects.filter(user=user).delete()
    plain_codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        token = secrets.token_hex(10).upper()
        plain_codes.append(f"{token[:10]}-{token[10:]}")
    RecoveryCode.objects.bulk_create(
        [
            RecoveryCode(
                user=user,
                code_hash=hashlib.sha256(code.replace("-", "").encode()).hexdigest(),
            )
            for code in plain_codes
        ]
    )
    return plain_codes


def make_totp_qr_data_uri(provisioning_uri):
    image = qrcode.make(provisioning_uri)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def mfa_address_hash(request):
    address = request.META.get("REMOTE_ADDR", "")
    return hmac.new(
        settings.SECRET_KEY.encode(),
        f"knowcents/mfa-address/v1:{address}".encode(),
        hashlib.sha256,
    ).hexdigest()


def is_mfa_rate_limited(user, request):
    attempt = MfaVerificationAttempt.objects.filter(
        user=user,
        address_hash=mfa_address_hash(request),
    ).first()
    if not attempt or timezone.now() - attempt.window_started_at >= MFA_WINDOW:
        return False
    return attempt.attempts >= MFA_MAX_ATTEMPTS


def record_mfa_failure(user, request):
    now = timezone.now()
    address_hash = mfa_address_hash(request)
    with transaction.atomic():
        attempt, _ = MfaVerificationAttempt.objects.get_or_create(
            user=user,
            address_hash=address_hash,
            defaults={"window_started_at": now},
        )
        attempt = MfaVerificationAttempt.objects.select_for_update().get(
            pk=attempt.pk
        )
        if now - attempt.window_started_at >= MFA_WINDOW:
            attempt.attempts = 0
            attempt.window_started_at = now
        attempt.attempts += 1
        attempt.save(update_fields=("attempts", "window_started_at"))


def clear_mfa_failures(user, request):
    MfaVerificationAttempt.objects.filter(
        user=user,
        address_hash=mfa_address_hash(request),
    ).delete()


def trusted_device_token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def trusted_device_expiry():
    return timezone.now() + TRUSTED_DEVICE_LIFETIME

