from django.urls import path

from apps.ai_api import views

app_name = "ai_api"

urlpatterns = [
    path("", views.assistant, name="assistant"),
    path("settings/", views.settings_page, name="settings"),
    path("api/ask/", views.ask_api, name="ask_api"),
]
