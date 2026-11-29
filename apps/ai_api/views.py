import hashlib
import json
import secrets
from uuid import UUID

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.debug import sensitive_post_parameters

from apps.ai_api.engine import AiError, answer
from apps.ai_api.models import AiAccessToken, AiDailyUsage, AiPreference
from apps.dashboard.pages import _active_membership
from apps.workspaces.models import Membership

MAX_QUESTION_LENGTH = 2000


def _validate_question(question):
    if not isinstance(question, str) or not question.strip() or len(question) > MAX_QUESTION_LENGTH:
        raise AiError(f"Enter a question of 1 to {MAX_QUESTION_LENGTH} characters.", 400)
    return question.strip()


@login_required
@never_cache
@sensitive_post_parameters("openai_api_key")
@require_http_methods(["GET", "POST"])
def assistant(request):
    membership = _active_membership(request)
    preference, _ = AiPreference.objects.get_or_create(user=request.user)
    result = ""
    error = ""
    question = ""
    if request.method == "POST":
        question = request.POST.get("question", "")
        try:
            question = _validate_question(question)
            if not membership:
                raise AiError("Choose a workspace before using the assistant.", 403)
            result = answer(
                request.user, membership.workspace_id, question,
                api_key=request.POST.get("openai_api_key", ""),
            )
        except AiError as exc:
            error = str(exc)
    usage = AiDailyUsage.objects.filter(user=request.user, day=timezone.now().date()).first()
    return render(request, "ai_api/assistant.html", {
        "membership": membership,
        "preference": preference,
        "question": question,
        "result": result,
        "error": error,
        "used_tokens": usage.tokens if usage else 0,
        "daily_limit": settings.AI_DAILY_TOKEN_LIMIT,
        "active_nav": "ai",
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def settings_page(request):
    preference, _ = AiPreference.objects.get_or_create(user=request.user)
    new_token = None
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "preferences":
            preference.financial_data_enabled = request.POST.get("financial_data") == "on"
            preference.save(update_fields=["financial_data_enabled"])
            messages.success(request, "AI privacy settings saved.")
            return redirect("ai_api:settings")
        if action == "generate-token":
            new_token = "kc_ai_" + secrets.token_urlsafe(32)
            with transaction.atomic():
                get_user_model().objects.select_for_update().get(pk=request.user.pk)
                AiAccessToken.objects.filter(user=request.user).delete()
                AiAccessToken.objects.create(
                    user=request.user,
                    token_hash=hashlib.sha256(new_token.encode()).hexdigest(),
                )
        elif action == "revoke-token":
            AiAccessToken.objects.filter(user=request.user).delete()
            messages.success(request, "AI API token revoked.")
            return redirect("ai_api:settings")
        else:
            return HttpResponse("Invalid action.", status=400)
    usage = AiDailyUsage.objects.filter(user=request.user, day=timezone.now().date()).first()
    return render(request, "ai_api/settings.html", {
        "preference": preference,
        "new_token": new_token,
        "has_token": AiAccessToken.objects.filter(user=request.user).exists(),
        "used_tokens": usage.tokens if usage else 0,
        "daily_limit": settings.AI_DAILY_TOKEN_LIMIT,
        "active_nav": "settings",
    })


@csrf_exempt
@never_cache
@require_POST
def ask_api(request):
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer ") or len(authorization) > 256:
        return JsonResponse({"detail": "A valid AI API bearer token is required."}, status=401)
    token = authorization[7:]
    access = AiAccessToken.objects.select_related("user").filter(
        token_hash=hashlib.sha256(token.encode()).hexdigest(), user__is_active=True
    ).first()
    if not access:
        return JsonResponse({"detail": "A valid AI API bearer token is required."}, status=401)
    try:
        if len(request.body) > 8192:
            raise AiError("Request body is too large.", 400)
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise AiError("Request body must be a JSON object.", 400)
        question = _validate_question(data.get("question"))
        try:
            workspace_id = UUID(str(data.get("workspace_id", "")))
        except (ValueError, TypeError, AttributeError) as error:
            raise AiError("A valid workspace_id is required.", 400) from error
        if not Membership.objects.filter(user=access.user, workspace_id=workspace_id).exists():
            raise AiError("Workspace access denied.", 403)
        result = answer(
            access.user, workspace_id, question,
            api_key=request.headers.get("X-OpenAI-API-Key", ""),
        )
        return JsonResponse({"answer": result})
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"detail": "Request body must be valid JSON."}, status=400)
    except AiError as error:
        return JsonResponse({"detail": str(error)}, status=error.status)
