from django.contrib import admin

from apps.notifications.models import (
    Notification,
    NotificationPreference,
    NotificationRule,
)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "user",
        "category",
        "priority",
        "created_at",
        "read_at",
    )
    list_filter = ("category", "priority", "read_at")
    search_fields = ("title", "message", "user__email")
    readonly_fields = ("created_at", "delivered_at")


@admin.register(NotificationPreference)
class NotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "category", "enabled")
    list_filter = ("category", "enabled")
    search_fields = ("user__email",)


@admin.register(NotificationRule)
class NotificationRuleAdmin(admin.ModelAdmin):
    list_display = ("user", "workspace", "kind", "account", "threshold", "enabled")
    list_filter = ("kind", "enabled")
    search_fields = ("user__email", "workspace__name", "account__name")
