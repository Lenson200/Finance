from django.apps import AppConfig
from importlib import import_module


class NotificationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.notifications"
    label = "notifications"

    def ready(self):
        import_module("apps.notifications.signals")
