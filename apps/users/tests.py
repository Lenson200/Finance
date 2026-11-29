import uuid
import re
import os
from datetime import timedelta
from io import BytesIO
import tempfile

import pyotp
from PIL import Image
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from apps.categories.models import Category
from apps.users.models import RecoveryCode, TrustedDevice
from apps.users.security import (
    create_recovery_codes,
    encrypt_totp_secret,
    record_mfa_failure,
    verify_mfa_factor,
)
from apps.workspaces.models import Membership, Workspace


User = get_user_model()


class UserModelTests(TestCase):
    def test_email_is_the_login_identifier_and_password_is_hashed(self):
        user = User.objects.create_user(
            email="First.Last@Example.com",
            password="secure-test-password",
            first_name="First",
            last_name="Last",
        )

        self.assertEqual(user.email, "first.last@example.com")
        self.assertNotEqual(user.password, "secure-test-password")
        self.assertTrue(user.check_password("secure-test-password"))
        self.assertEqual(User.USERNAME_FIELD, "email")
        self.assertIsInstance(user.pk, uuid.UUID)

    def test_email_uniqueness_is_case_insensitive(self):
        User.objects.create_user(email="person@example.com", password="password")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user(email="PERSON@example.com", password="password")


class AuthenticationPageTests(TestCase):
    def _login_profile_user(self):
        user = User.objects.create_user(
            email="profile@example.com",
            password="Strong-password-493!",
            first_name="Profile",
            last_name="Member",
        )
        self.client.force_login(user)
        return user

    def test_registration_creates_personal_workspace_and_signs_user_in(self):
        response = self.client.post(
            "/register/",
            {
                "email": "new@example.com",
                "first_name": "New",
                "last_name": "Person",
                "password1": "Strong-password-493!",
                "password2": "Strong-password-493!",
            },
        )

        self.assertRedirects(response, "/")
        user = User.objects.get(email="new@example.com")
        workspace = Workspace.objects.get(created_by=user)
        self.assertEqual(workspace.workspace_type, Workspace.WorkspaceType.PERSONAL)
        self.assertEqual(workspace.base_currency, "USD")
        self.assertEqual(
            Membership.objects.get(workspace=workspace, user=user).role,
            Membership.Role.OWNER,
        )
        self.assertTrue(
            Category.objects.filter(
                workspace=workspace,
                kind=Category.Kind.EXPENSE,
                group="Housing",
                name="Rent",
            ).exists()
        )
        self.assertTrue(
            Category.objects.filter(
                workspace=workspace,
                kind=Category.Kind.INCOME,
                group="Employment",
                name="Salary",
            ).exists()
        )
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_and_logout_use_post_and_redirect_to_dashboard(self):
        User.objects.create_user(
            email="login@example.com",
            password="Strong-password-493!",
        )

        login_response = self.client.post(
            "/login/",
            {"username": "login@example.com", "password": "Strong-password-493!"},
        )
        self.assertRedirects(login_response, "/")

        logout_response = self.client.post("/logout/")
        self.assertRedirects(logout_response, "/login/")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_dashboard_redirects_anonymous_users_to_login(self):
        response = self.client.get("/")

        self.assertRedirects(response, "/login/?next=/")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_password_reset_email_flow_updates_password_and_revokes_devices(self):
        user = User.objects.create_user(
            email="reset@example.com",
            password="Old-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(pyotp.random_base32()),
        )
        TrustedDevice.objects.create(
            user=user,
            name="Remembered browser",
            token_hash="a" * 64,
            expires_at=timezone.now() + timedelta(days=30),
        )

        response = self.client.post(
            "/password-reset/",
            {"email": "reset@example.com"},
        )

        self.assertRedirects(response, "/password-reset/done/")
        self.assertEqual(len(mail.outbox), 1)
        reset_path = re.search(r"https?://[^/]+(/\S+)", mail.outbox[0].body)
        self.assertIsNotNone(reset_path)
        reset_path = reset_path.group(1).rstrip(".")
        confirm_response = self.client.get(reset_path)
        self.assertEqual(confirm_response.status_code, 302)
        confirm_path = confirm_response.url

        response = self.client.post(
            confirm_path,
            {
                "new_password1": "New-strong-password-493!",
                "new_password2": "New-strong-password-493!",
            },
        )

        self.assertRedirects(response, "/reset/done/")
        user.refresh_from_db()
        self.assertTrue(user.check_password("New-strong-password-493!"))
        self.assertTrue(user.mfa_enabled)
        self.assertFalse(TrustedDevice.objects.filter(user=user).exists())

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_password_reset_response_does_not_disclose_unknown_email(self):
        User.objects.create_user(
            email="known@example.com",
            password="Strong-password-493!",
        )
        existing = self.client.post(
            "/password-reset/",
            {"email": "known@example.com"},
        )
        unknown = self.client.post(
            "/password-reset/",
            {"email": "not-registered@example.com"},
        )

        self.assertEqual(existing.status_code, unknown.status_code)
        self.assertEqual(existing.url, unknown.url)
        self.assertEqual(len(mail.outbox), 1)

    def test_authenticator_setup_sign_in_and_trusted_device(self):
        user = User.objects.create_user(
            email="mfa@example.com",
            password="Strong-password-493!",
        )
        self.client.force_login(user)

        setup_response = self.client.post(
            "/settings/security/",
            {
                "action": "begin_setup",
                "password": "Strong-password-493!",
            },
        )

        self.assertEqual(setup_response.status_code, 200)
        pending_secret = setup_response.context["setup_secret"]
        self.assertTrue(pending_secret)
        self.assertContains(setup_response, "Authenticator setup QR code")

        confirm_response = self.client.post(
            "/settings/security/",
            {
                "action": "confirm_setup",
                "code": pyotp.TOTP(pending_secret).now(),
            },
        )

        self.assertEqual(confirm_response.status_code, 200)
        self.assertTrue(confirm_response.context["mfa_enabled"])
        self.assertEqual(len(confirm_response.context["recovery_codes"]), 10)
        user.refresh_from_db()
        self.assertTrue(user.mfa_enabled)
        self.assertEqual(RecoveryCode.objects.filter(user=user).count(), 10)

        self.client.post("/logout/")
        login_response = self.client.post(
            "/login/",
            {"username": user.email, "password": "Strong-password-493!"},
        )
        self.assertRedirects(login_response, "/mfa/verify/")
        code = pyotp.TOTP(pending_secret).generate_otp(user.totp_last_counter + 1)
        verify_response = self.client.post(
            "/mfa/verify/",
            {"code": code, "trust_device": "on"},
            HTTP_USER_AGENT="Test Browser",
        )
        self.assertRedirects(verify_response, "/")
        self.assertTrue(
            verify_response.cookies["knowcents_trusted_device"]["httponly"]
        )
        self.assertEqual(
            self.client.session.get_expiry_age(),
            settings.SESSION_COOKIE_AGE,
        )
        self.assertTrue(
            TrustedDevice.objects.filter(user=user, name="Test Browser").exists()
        )

        self.client.post("/logout/")
        trusted_login = self.client.post(
            "/login/",
            {"username": user.email, "password": "Strong-password-493!"},
        )
        self.assertRedirects(trusted_login, "/")
        self.assertNotIn("mfa_pending_user_id", self.client.session)

    def test_recovery_code_is_single_use(self):
        user = User.objects.create_user(
            email="recovery@example.com",
            password="Strong-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(pyotp.random_base32()),
        )
        recovery_code = create_recovery_codes(user)[0]

        self.assertTrue(verify_mfa_factor(user, recovery_code))
        self.assertFalse(verify_mfa_factor(user, recovery_code))

    @override_settings(MFA_ENCRYPTION_KEY="")
    def test_recovery_code_works_when_authenticator_key_changes(self):
        user = User.objects.create_user(
            email="recovery-key-change@example.com",
            password="Strong-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(pyotp.random_base32()),
        )
        recovery_code = create_recovery_codes(user)[0]

        with override_settings(SECRET_KEY="different-key", MFA_ENCRYPTION_KEY=""):
            self.client.post(
                "/login/",
                {"username": user.email, "password": "Strong-password-493!"},
            )
            response = self.client.post("/mfa/verify/", {"code": recovery_code})
            self.assertRedirects(response, "/")
            self.assertFalse(verify_mfa_factor(user, recovery_code))

    @override_settings(MFA_ENCRYPTION_KEY="")
    def test_invalid_authenticator_key_reports_error_without_signing_in(self):
        user = User.objects.create_user(
            email="broken-key@example.com",
            password="Strong-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(pyotp.random_base32()),
        )
        with override_settings(SECRET_KEY="different-key", MFA_ENCRYPTION_KEY=""):
            self.client.post(
                "/login/",
                {"username": user.email, "password": "Strong-password-493!"},
            )
            with self.assertLogs("apps.users.auth_views", level="ERROR"):
                response = self.client.post("/mfa/verify/", {"code": "123456"})
            self.assertContains(response, "Authenticator verification is unavailable")
            self.assertNotIn("_auth_user_id", self.client.session)

    @override_settings(MFA_ENCRYPTION_KEY="")
    def test_recovery_code_can_disable_mfa_when_key_changes(self):
        user = User.objects.create_user(
            email="disable-key-change@example.com",
            password="Strong-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(pyotp.random_base32()),
        )
        recovery_code = create_recovery_codes(user)[0]
        with override_settings(SECRET_KEY="different-key", MFA_ENCRYPTION_KEY=""):
            self.client.force_login(user)
            response = self.client.post(
                "/settings/security/",
                {
                    "action": "disable",
                    "password": "Strong-password-493!",
                    "code": recovery_code,
                },
            )
            self.assertRedirects(response, "/settings/security/")
        user.refresh_from_db()
        self.assertFalse(user.mfa_enabled)

    @override_settings(MFA_ENCRYPTION_KEY="")
    def test_invalid_recovery_code_is_rejected_when_key_changes(self):
        user = User.objects.create_user(
            email="invalid-recovery@example.com",
            password="Strong-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(pyotp.random_base32()),
        )
        with override_settings(SECRET_KEY="different-key"):
            self.client.post(
                "/login/",
                {"username": user.email, "password": "Strong-password-493!"},
            )
            response = self.client.post(
                "/mfa/verify/", {"code": "0000000000-0000000000"}
            )
            self.assertContains(response, "Enter a valid, unused authenticator or recovery code.")
            self.assertNotIn("_auth_user_id", self.client.session)
            self.assertEqual(user.mfa_verification_attempts.get().attempts, 1)

    def test_authenticator_code_cannot_be_replayed(self):
        secret = pyotp.random_base32()
        user = User.objects.create_user(
            email="replay@example.com",
            password="Strong-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(secret),
        )
        code = pyotp.TOTP(secret).now()

        self.assertTrue(verify_mfa_factor(user, code))
        self.assertFalse(verify_mfa_factor(user, code))

    def test_disabling_mfa_requires_password_and_factor_and_revokes_devices(self):
        secret = pyotp.random_base32()
        user = User.objects.create_user(
            email="disable-mfa@example.com",
            password="Strong-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(secret),
        )
        TrustedDevice.objects.create(
            user=user,
            name="Trusted browser",
            token_hash="b" * 64,
            expires_at=timezone.now() + timedelta(days=30),
        )
        self.client.force_login(user)

        response = self.client.post(
            "/settings/security/",
            {
                "action": "disable",
                "password": "Strong-password-493!",
                "code": pyotp.TOTP(secret).now(),
            },
        )

        self.assertRedirects(response, "/settings/security/")
        user.refresh_from_db()
        self.assertFalse(user.mfa_enabled)
        self.assertFalse(TrustedDevice.objects.filter(user=user).exists())
        self.assertFalse(RecoveryCode.objects.filter(user=user).exists())

    def test_mfa_verification_is_rate_limited_by_account_and_client_address(self):
        user = User.objects.create_user(
            email="throttle@example.com",
            password="Strong-password-493!",
            mfa_enabled=True,
            totp_secret_encrypted=encrypt_totp_secret(pyotp.random_base32()),
        )
        request = RequestFactory().get("/", REMOTE_ADDR="127.0.0.1")
        for _ in range(10):
            record_mfa_failure(user, request)

        self.client.post(
            "/login/",
            {"username": user.email, "password": "Strong-password-493!"},
        )
        response = self.client.post("/mfa/verify/", {"code": "000000"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Too many verification attempts")

    def test_security_settings_requires_login(self):
        response = self.client.get("/settings/security/")

        self.assertRedirects(
            response,
            "/login/?next=/settings/security/",
        )

    def test_profile_page_shows_identity_status_and_profile_settings_links(self):
        self.user = self._login_profile_user()
        response = self.client.get("/profile/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Knowcents member")
        self.assertContains(response, "Identity verification")
        self.assertContains(response, "Not completed")
        self.assertContains(response, "Cards &amp; Payments")
        self.assertNotContains(response, "verified-badge")

        self.user.identity_verified_at = timezone.now()
        self.user.save(update_fields=("identity_verified_at",))
        response = self.client.get("/profile/")

        self.assertContains(response, "Verified Account")
        self.assertContains(response, "Completed")
        self.assertContains(response, 'aria-label="Verified account"')

    def test_profile_edit_renders_existing_private_photo_without_public_url(self):
        self.user = self._login_profile_user()
        image_buffer = BytesIO()
        Image.new("RGB", (4, 4), color="teal").save(image_buffer, format="PNG")

        with tempfile.TemporaryDirectory() as private_profile_root:
            with override_settings(PRIVATE_PROFILE_ROOT=private_profile_root):
                self.user.profile_image.save(
                    "profile.png",
                    SimpleUploadedFile(
                        "profile.png",
                        image_buffer.getvalue(),
                        content_type="image/png",
                    ),
                    save=True,
                )

                response = self.client.get("/profile/?edit=1")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Current photo is set")
        self.assertContains(response, 'name="profile_image-clear"')

    def test_profile_edit_updates_name_and_image_but_not_email_or_verification(self):
        self.user = self._login_profile_user()
        image_buffer = BytesIO()
        Image.new("RGB", (4, 4), color="teal").save(image_buffer, format="PNG")
        image = SimpleUploadedFile(
            "profile.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )

        with tempfile.TemporaryDirectory() as private_profile_root:
            with override_settings(PRIVATE_PROFILE_ROOT=private_profile_root):
                response = self.client.post(
                    "/profile/?edit=1",
                    {
                        "first_name": "Alex",
                        "last_name": "Morgan",
                        "profile_image": image,
                    },
                )
                self.assertRedirects(response, "/profile/")
                image_response = self.client.get("/profile/image/")
                self.assertEqual(image_response.status_code, 200)
                self.assertIn("private", image_response["Cache-Control"])
                self.assertIn("no-store", image_response["Cache-Control"])
                self.assertEqual(
                    b"".join(image_response.streaming_content),
                    image_buffer.getvalue(),
                )

                other_user = User.objects.create_user(
                    email="other-profile@example.com",
                    password="Strong-password-493!",
                )
                other_client = self.client_class()
                other_client.force_login(other_user)
                self.assertEqual(
                    other_client.get("/profile/image/").status_code,
                    404,
                )

        self.user.refresh_from_db()
        self.assertEqual(self.user.get_full_name(), "Alex Morgan")
        self.assertEqual(self.user.email, "profile@example.com")
        self.assertTrue(self.user.profile_image.name.startswith("profiles/"))
        self.assertFalse(self.user.is_identity_verified)

    def test_profile_rejects_oversized_and_non_image_uploads(self):
        self.user = self._login_profile_user()
        image_buffer = BytesIO()
        pixels = os.urandom(1400 * 1400 * 3)
        Image.frombytes("RGB", (1400, 1400), pixels).save(
            image_buffer,
            format="PNG",
        )
        large_image = SimpleUploadedFile(
            "large.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )
        response = self.client.post(
            "/profile/?edit=1",
            {
                "first_name": "Sam",
                "last_name": "Member",
                "profile_image": large_image,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "smaller than 5 MB")

        fake_image = SimpleUploadedFile(
            "fake.png",
            b"not an image",
            content_type="image/png",
        )
        response = self.client.post(
            "/profile/?edit=1",
            {
                "first_name": "Sam",
                "last_name": "Member",
                "profile_image": fake_image,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upload a valid image")
