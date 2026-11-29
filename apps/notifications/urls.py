from django.urls import path

from apps.notifications import views

app_name = "notifications"

urlpatterns = [
    path("", views.notification_center, name="center"),
    path("preferences/", views.notification_preferences, name="preferences"),
    path("read-all/", views.mark_all_notifications_read, name="read_all"),
    path("<uuid:notification_id>/read/", views.mark_notification_read, name="read"),
    path("<uuid:notification_id>/open/", views.open_notification, name="open"),
]
