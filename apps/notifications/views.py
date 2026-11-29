from collections import defaultdict
from datetime import timedelta
from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.access import accounts_for_membership
from apps.notifications.forms import (
    NotificationPreferencesForm,
    NotificationRuleForm,
)
from apps.notifications.models import (
    Notification,
    NotificationPreference,
    NotificationRule,
)
from apps.notifications.rules import active_rules_for_user
from apps.notifications.services import visible_notifications_for_user
from apps.workspaces.models import Membership


def _current_membership(request):
    memberships = list(
        Membership.objects.filter(user=request.user)
        .select_related("workspace")
        .order_by("created_at")
    )
    active_id = request.session.get("active_workspace_id")
    return next(
        (item for item in memberships if str(item.workspace_id) == active_id),
        memberships[0] if memberships else None,
    )


@login_required
def notification_center(request):
    all_visible = visible_notifications_for_user(request.user)
    query = all_visible
    filter_name = request.GET.get("filter", "all")
    selected_category = request.GET.get("category", "")
    if filter_name == "unread":
        query = query.filter(read_at__isnull=True)
    if selected_category in Notification.Category.values:
        query = query.filter(category=selected_category)
    notifications = list(query[:200])
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    grouped = defaultdict(list)
    for notification in notifications:
        created_date = timezone.localtime(notification.created_at).date()
        if created_date == today:
            group_title = "Today"
        elif created_date == yesterday:
            group_title = "Yesterday"
        else:
            group_title = created_date.strftime("%B %-d, %Y")
        grouped[group_title].append(notification)
    return render(
        request,
        "notifications/center.html",
        {
            "membership": _current_membership(request),
            "groups": list(grouped.items()),
            "filter_name": filter_name,
            "selected_category": selected_category,
            "categories": Notification.Category.choices,
            "unread_count": all_visible.filter(read_at__isnull=True).count(),
            "active_nav": "notifications",
        },
    )


@login_required
@require_POST
def mark_notification_read(request, notification_id):
    notification = get_object_or_404(
        visible_notifications_for_user(request.user),
        pk=notification_id,
    )
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=("read_at",))
    return redirect(reverse("notifications:center"))


@login_required
@require_POST
def mark_all_notifications_read(request):
    visible_notifications_for_user(request.user).filter(
        read_at__isnull=True
    ).update(read_at=timezone.now())
    messages.success(request, "All notifications marked as read.")
    return redirect(reverse("notifications:center"))


@login_required
@require_POST
def open_notification(request, notification_id):
    notification = get_object_or_404(
        visible_notifications_for_user(request.user),
        pk=notification_id,
    )
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=("read_at",))
    target = notification.target_url or reverse("notifications:center")
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or not target.startswith("/"):
        return HttpResponse("Notification destination is invalid.", status=400)
    return redirect(target)


def _save_category_preferences(user, selected_categories):
    selected = set(selected_categories)
    for category, _ in Notification.Category.choices:
        NotificationPreference.objects.update_or_create(
            user=user,
            category=category,
            defaults={"enabled": category in selected},
        )


@login_required
def notification_preferences(request):
    membership = _current_membership(request)
    existing = {
        preference.category: preference.enabled
        for preference in NotificationPreference.objects.filter(user=request.user)
    }
    enabled_categories = [
        category
        for category, _ in Notification.Category.choices
        if existing.get(category, True)
    ]
    if not membership:
        preferences_form = NotificationPreferencesForm(
            initial={"categories": enabled_categories}
        )
        if (
            request.method == "POST"
            and request.POST.get("action") == "save_preferences"
        ):
            preferences_form = NotificationPreferencesForm(request.POST)
            if preferences_form.is_valid():
                _save_category_preferences(
                    request.user,
                    preferences_form.cleaned_data["categories"],
                )
                messages.success(request, "Notification preferences saved.")
                return redirect("notifications:preferences")
        return render(
            request,
            "notifications/preferences.html",
            {
                "membership": None,
                "preferences_form": preferences_form,
                "rule_form": None,
                "rules": [],
                "active_nav": "notifications",
            },
        )
    rules = active_rules_for_user(request.user, membership.workspace)
    accounts = accounts_for_membership(membership)
    if request.method == "POST" and request.POST.get("action") == "delete_rule":
        NotificationRule.objects.filter(
            pk=request.POST.get("rule_id"),
            user=request.user,
            workspace=membership.workspace,
        ).delete()
        messages.success(request, "Alert rule removed.")
        return redirect("notifications:preferences")
    if request.method == "POST" and request.POST.get("action") == "save_rule":
        rule_form = NotificationRuleForm(request.POST, accounts=accounts)
        preferences_form = NotificationPreferencesForm(
            initial={"categories": enabled_categories}
        )
        if rule_form.is_valid():
            rule = rule_form.save(commit=False)
            rule.user = request.user
            rule.workspace = membership.workspace
            rule.save()
            messages.success(request, "Financial alert rule saved.")
            return redirect("notifications:preferences")
    else:
        rule_form = NotificationRuleForm(accounts=accounts)
        preferences_form = NotificationPreferencesForm(
            request.POST if request.method == "POST" else None,
            initial={"categories": enabled_categories},
        )
        if request.method == "POST" and request.POST.get("action") == "save_preferences":
            preferences_form = NotificationPreferencesForm(request.POST)
            if preferences_form.is_valid():
                _save_category_preferences(
                    request.user,
                    preferences_form.cleaned_data["categories"],
                    )
                messages.success(request, "Notification preferences saved.")
                return redirect("notifications:preferences")
    return render(
        request,
        "notifications/preferences.html",
        {
            "membership": membership,
            "preferences_form": preferences_form,
            "rule_form": rule_form,
            "rules": rules,
            "active_nav": "notifications",
        },
    )
