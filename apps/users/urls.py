from django.urls import path

from apps.users import auth_views

app_name = "users"

urlpatterns = [
    path("profile/", auth_views.profile, name="profile"),
    path("profile/image/", auth_views.profile_image, name="profile_image"),
    path("settings/security/", auth_views.security_settings, name="security_settings"),
    path(
        "settings/security/devices/<uuid:device_id>/revoke/",
        auth_views.revoke_trusted_device,
        name="revoke_trusted_device",
    ),
    path("mfa/verify/", auth_views.verify_mfa_login, name="mfa_verify"),
]
