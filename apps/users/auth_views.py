import secrets
import mimetypes
import logging

import pyotp
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import (
    LoginView,
    PasswordResetConfirmView,
)
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from apps.users.forms import (
    CurrentPasswordForm,
    DisableMFAForm,
    MfaCodeForm,
    ProfileForm,
    TOTPConfirmationForm,
)
from apps.users.models import (
    RecoveryCode,
    TrustedDevice,
    User,
)
from apps.users.security import (
    MfaEncryptionError,
    clear_mfa_failures,
    create_recovery_codes,
    decrypt_totp_secret,
    encrypt_totp_secret,
    is_mfa_rate_limited,
    make_totp_qr_data_uri,
    matching_totp_counter,
    record_mfa_failure,
    trusted_device_expiry,
    trusted_device_token_hash,
    verify_mfa_factor,
)

TRUSTED_DEVICE_COOKIE = "knowcents_trusted_device"
TRUSTED_DEVICE_COOKIE_MAX_AGE = 30 * 24 * 60 * 60
MFA_SETUP_SESSION_KEY = "mfa_setup_secret"
logger = logging.getLogger(__name__)


def _verify_mfa_factor(user, form):
    try:
        return verify_mfa_factor(user, form.cleaned_data["code"])
    except MfaEncryptionError as error:
        logger.error("Authenticator verification failed: %s", error)
        form.add_error(
            None,
            "Authenticator verification is unavailable. Use a recovery code or contact support.",
        )
        return None


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    form = ProfileForm(
        request.POST or None,
        request.FILES or None,
        instance=request.user,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Your profile was updated.")
        return redirect("users:profile")
    return render(
        request,
        "users/profile.html",
        {
            "profile_form": form,
            "profile_editing": request.GET.get("edit") == "1"
            or request.method == "POST",
        },
    )


@login_required
@never_cache
def profile_image(request):
    image = request.user.profile_image
    if not image:
        raise Http404("Profile image not found.")
    content_type = mimetypes.guess_type(image.name)[0] or "application/octet-stream"
    response = FileResponse(image.open("rb"), content_type=content_type)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = "inline"
    return response


class AccountLoginView(LoginView):
    template_name = "users/login.html"
    redirect_authenticated_user = True

    def form_valid(self, form):
        user = form.get_user()
        if not user.mfa_enabled:
            return super().form_valid(form)

        token = self.request.COOKIES.get(TRUSTED_DEVICE_COOKIE, "")
        device = (
            TrustedDevice.objects.filter(
                user=user,
                token_hash=trusted_device_token_hash(token),
                expires_at__gt=timezone.now(),
            ).first()
            if token
            else None
        )
        if device:
            device.last_used_at = timezone.now()
            device.save(update_fields=("last_used_at",))
            login(self.request, user)
            return redirect(self.get_success_url())

        self.request.session.cycle_key()
        self.request.session["mfa_pending_user_id"] = str(user.pk)
        self.request.session["mfa_pending_next"] = self.get_success_url()
        self.request.session.set_expiry(300)
        return redirect("users:mfa_verify")


@require_http_methods(["GET", "POST"])
@never_cache
def verify_mfa_login(request):
    user_id = request.session.get("mfa_pending_user_id")
    if not user_id or request.user.is_authenticated:
        return redirect("login")
    user = User.objects.filter(pk=user_id, is_active=True, mfa_enabled=True).first()
    if not user:
        request.session.pop("mfa_pending_user_id", None)
        request.session.pop("mfa_pending_next", None)
        return redirect("login")

    form = MfaCodeForm(request.POST or None)
    if request.method == "POST":
        if is_mfa_rate_limited(user, request):
            form.add_error(
                None,
                "Too many verification attempts. Try again in 15 minutes.",
            )
        elif form.is_valid():
            verified = _verify_mfa_factor(user, form)
            if verified:
                clear_mfa_failures(user, request)
                target = request.session.pop(
                    "mfa_pending_next",
                    reverse("dashboard:home"),
                )
                if not url_has_allowed_host_and_scheme(
                    target,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    target = reverse("dashboard:home")
                response = redirect(target)
                request.session.pop("mfa_pending_user_id", None)
                login(request, user)
                request.session.set_expiry(settings.SESSION_COOKIE_AGE)
                if form.cleaned_data["trust_device"]:
                    token = secrets.token_urlsafe(32)
                    user_agent = request.META.get("HTTP_USER_AGENT", "This device")
                    device_name = " ".join(user_agent.split())[:120] or "This device"
                    TrustedDevice.objects.create(
                        user=user,
                        name=device_name,
                        token_hash=trusted_device_token_hash(token),
                        expires_at=trusted_device_expiry(),
                    )
                    response.set_cookie(
                        TRUSTED_DEVICE_COOKIE,
                        token,
                        max_age=TRUSTED_DEVICE_COOKIE_MAX_AGE,
                        httponly=True,
                        secure=request.is_secure() or not settings.DEBUG,
                        samesite="Lax",
                        path="/",
                    )
                return response
            if verified is False:
                record_mfa_failure(user, request)
                form.add_error("code", "Enter a valid, unused authenticator or recovery code.")

    return render(request, "users/mfa_verify.html", {"form": form})


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def security_settings(request):
    user = request.user
    recovery_codes = None
    setup_secret = request.session.get(MFA_SETUP_SESSION_KEY, "")
    setup_secret = decrypt_totp_secret(setup_secret) if setup_secret else ""
    if user.mfa_enabled and setup_secret:
        request.session.pop(MFA_SETUP_SESSION_KEY, None)
        setup_secret = ""

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "begin_setup":
            form = CurrentPasswordForm(request.POST)
            if form.is_valid() and user.check_password(form.cleaned_data["password"]):
                if user.mfa_enabled:
                    form.add_error(None, "Two-step authentication is already enabled.")
                else:
                    setup_secret = pyotp.random_base32()
                    request.session[MFA_SETUP_SESSION_KEY] = encrypt_totp_secret(
                        setup_secret
                    )
                    form = TOTPConfirmationForm()
            elif form.is_valid():
                form.add_error("password", "Enter your current password.")
        elif action == "confirm_setup":
            form = TOTPConfirmationForm(request.POST)
            if not setup_secret:
                form = CurrentPasswordForm()
                form.add_error(None, "Start authenticator setup again to continue.")
            elif form.is_valid():
                counter = matching_totp_counter(
                    setup_secret,
                    form.cleaned_data["code"],
                )
                if counter is None:
                    form.add_error(
                        "code",
                        "Enter the current code from your authenticator.",
                    )
                else:
                    with transaction.atomic():
                        user.totp_secret_encrypted = encrypt_totp_secret(setup_secret)
                        user.totp_last_counter = counter
                        user.mfa_enabled = True
                        user.save(
                            update_fields=(
                                "totp_secret_encrypted",
                                "totp_last_counter",
                                "mfa_enabled",
                            )
                        )
                        recovery_codes = create_recovery_codes(user)
                    request.session.pop(MFA_SETUP_SESSION_KEY, None)
                    setup_secret = ""
                    form = DisableMFAForm()
                    messages.success(request, "Two-step authentication is enabled.")
        elif action == "disable":
            form = DisableMFAForm(request.POST)
            if form.is_valid():
                if not user.check_password(form.cleaned_data["password"]):
                    form.add_error("password", "Enter your current password.")
                else:
                    verified = _verify_mfa_factor(user, form)
                    if verified is False:
                        form.add_error("code", "Enter a valid authenticator or recovery code.")
                    elif verified:
                        with transaction.atomic():
                            user.mfa_enabled = False
                            user.totp_secret_encrypted = ""
                            user.totp_last_counter = None
                            user.save(
                                update_fields=(
                                    "mfa_enabled",
                                    "totp_secret_encrypted",
                                    "totp_last_counter",
                                )
                            )
                            TrustedDevice.objects.filter(user=user).delete()
                            RecoveryCode.objects.filter(user=user).delete()
                        response = redirect("users:security_settings")
                        response.delete_cookie(TRUSTED_DEVICE_COOKIE, path="/")
                        messages.success(request, "Two-step authentication was disabled.")
                        return response
        elif action == "cancel_setup":
            request.session.pop(MFA_SETUP_SESSION_KEY, None)
            return redirect("users:security_settings")
        elif action == "revoke_all":
            TrustedDevice.objects.filter(user=user).delete()
            response = redirect("users:security_settings")
            response.delete_cookie(TRUSTED_DEVICE_COOKIE, path="/")
            messages.success(request, "All trusted devices were removed.")
            return response
        else:
            form = DisableMFAForm() if user.mfa_enabled else CurrentPasswordForm()
    else:
        form = DisableMFAForm() if user.mfa_enabled else CurrentPasswordForm()

    provisioning_uri = ""
    qr_data_uri = ""
    if setup_secret:
        provisioning_uri = pyotp.TOTP(setup_secret).provisioning_uri(
            name=user.email,
            issuer_name="Knowcents",
        )
        qr_data_uri = make_totp_qr_data_uri(provisioning_uri)

    context = {
        "mfa_enabled": user.mfa_enabled,
        "trusted_devices": TrustedDevice.objects.filter(
            user=user,
            expires_at__gt=timezone.now(),
        ),
        "unused_recovery_codes": RecoveryCode.objects.filter(
            user=user,
            used_at__isnull=True,
        ).count(),
        "setup_secret": setup_secret,
        "provisioning_uri": provisioning_uri,
        "qr_data_uri": qr_data_uri,
        "form": form,
        "recovery_codes": recovery_codes,
    }
    return render(request, "users/security_settings.html", context)


@login_required
@require_POST
def revoke_trusted_device(request, device_id):
    device = get_object_or_404(
        TrustedDevice,
        pk=device_id,
        user=request.user,
    )
    token = request.COOKIES.get(TRUSTED_DEVICE_COOKIE, "")
    revoke_current = bool(
        token
        and device.token_hash == trusted_device_token_hash(token)
    )
    device.delete()
    messages.success(request, "Trusted device removed.")
    response = redirect("users:security_settings")
    if revoke_current:
        response.delete_cookie(TRUSTED_DEVICE_COOKIE, path="/")
    return response


class SecurityPasswordResetConfirmView(PasswordResetConfirmView):
    template_name = "registration/password_reset_confirm.html"
    success_url = reverse_lazy("password_reset_complete")

    def form_valid(self, form):
        response = super().form_valid(form)
        TrustedDevice.objects.filter(user=form.user).delete()
        return response
