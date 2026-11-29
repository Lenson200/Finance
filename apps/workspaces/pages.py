from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import F
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from apps.categories.defaults import seed_default_categories
from apps.workspaces.forms import InvitationEmailForm, SharedWorkspaceForm
from apps.workspaces.models import Membership, Workspace, WorkspaceInvitation, WorkspaceInvitationRateLimit


@login_required
@require_http_methods(["GET", "POST"])
def create_shared_workspace(request):
    form = SharedWorkspaceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            workspace = form.save(commit=False)
            workspace.workspace_type = Workspace.WorkspaceType.SHARED
            workspace.created_by = request.user
            workspace.save()
            Membership.objects.create(
                workspace=workspace,
                user=request.user,
                role=Membership.Role.OWNER,
            )
            seed_default_categories(workspace)
        request.session["active_workspace_id"] = str(workspace.pk)
        messages.success(request, f"{workspace.name} is ready to use.")
        return redirect("dashboard:home")

    return render(
        request,
        "workspaces/create.html",
        {"form": form},
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def share_workspace(request, workspace_id):
    workspace = get_object_or_404(
        Workspace,
        pk=workspace_id,
        workspace_type=Workspace.WorkspaceType.SHARED,
        memberships__user=request.user,
        memberships__role=Membership.Role.OWNER,
    )
    form = InvitationEmailForm(request.POST or None)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "remove-member":
            membership_id = request.POST.get("membership_id", "")
            if (
                not membership_id.isascii()
                or not membership_id.isdigit()
                or len(membership_id) > 18
            ):
                return HttpResponse("Invalid member.", status=400)
            with transaction.atomic():
                Workspace.objects.select_for_update().get(pk=workspace.pk)
                if not Membership.objects.filter(
                    workspace=workspace, user=request.user, role=Membership.Role.OWNER
                ).exists():
                    return HttpResponseForbidden("Workspace owner access required.")
                member = get_object_or_404(
                    Membership.objects.exclude(role=Membership.Role.OWNER),
                    pk=membership_id, workspace=workspace,
                )
                WorkspaceInvitation.objects.filter(
                    workspace=workspace, recipient=member.user
                ).delete()
                member.delete()
            messages.success(request, "Member removed and account access revoked.")
            return redirect("workspaces:share", workspace_id=workspace.pk)
        if action not in ("invite", "cancel"):
            return HttpResponse("Invalid action.", status=400)
        if form.is_valid():
            now = timezone.now()
            with transaction.atomic():
                get_user_model().objects.select_for_update().get(pk=request.user.pk)
                limit, _ = WorkspaceInvitationRateLimit.objects.get_or_create(
                    user=request.user, defaults={"window_started_at": now}
                )
                if now - limit.window_started_at >= timedelta(hours=1):
                    limit.window_started_at = now
                    limit.attempts = 0
                if limit.attempts >= 20:
                    return HttpResponse("Too many sharing requests. Try again later.", status=429)
                limit.attempts += 1
                limit.save(update_fields=("attempts", "window_started_at"))
                Workspace.objects.select_for_update().get(pk=workspace.pk)
                if not Membership.objects.filter(
                    workspace=workspace, user=request.user, role=Membership.Role.OWNER
                ).exists():
                    return HttpResponseForbidden("Workspace owner access required.")
                recipient = get_user_model().objects.filter(
                    email__iexact=form.cleaned_data["email"], is_active=True
                ).first()
                if recipient:
                    invitations = WorkspaceInvitation.objects.filter(
                        workspace=workspace, recipient=recipient
                    )
                    if action == "cancel":
                        invitations.delete()
                    elif not Membership.objects.filter(
                        workspace=workspace, user=recipient
                    ).exists():
                        WorkspaceInvitation.objects.update_or_create(
                            workspace=workspace,
                            recipient=recipient,
                            defaults={
                                "invited_by": request.user,
                                "expires_at": now + timedelta(days=7),
                            },
                        )
            messages.success(
                request,
                "If the email belongs to an eligible Knowcents account, the request has been processed.",
            )
            return redirect("workspaces:share", workspace_id=workspace.pk)
    return render(request, "workspaces/share.html", {
        "workspace": workspace,
        "form": form,
        "members": Membership.objects.filter(workspace=workspace)
        .exclude(role=Membership.Role.OWNER).select_related("user"),
    })


@login_required
@never_cache
@require_http_methods(["GET"])
def invitation_inbox(request):
    invitations = WorkspaceInvitation.objects.filter(
        recipient=request.user,
        expires_at__gt=timezone.now(),
        workspace__memberships__user_id=F("invited_by_id"),
        workspace__memberships__role=Membership.Role.OWNER,
    ).select_related("workspace")
    return render(request, "workspaces/invitations.html", {"invitations": invitations})


@login_required
@require_POST
def respond_to_invitation(request, invitation_id):
    invitation = get_object_or_404(
        WorkspaceInvitation, pk=invitation_id, recipient=request.user
    )
    action = request.POST.get("action")
    if action not in ("accept", "decline"):
        return HttpResponse("Invalid action.", status=400)
    with transaction.atomic():
        Workspace.objects.select_for_update().get(pk=invitation.workspace_id)
        invitation = get_object_or_404(
            WorkspaceInvitation.objects.select_for_update(),
            pk=invitation_id,
            recipient=request.user,
            expires_at__gt=timezone.now(),
        )
        if not Membership.objects.filter(
            workspace=invitation.workspace,
            user=invitation.invited_by,
            role=Membership.Role.OWNER,
        ).exists():
            return HttpResponse("This invitation is no longer available.", status=410)
        if action == "accept":
            Membership.objects.get_or_create(
                workspace=invitation.workspace,
                user=request.user,
                defaults={"role": Membership.Role.MEMBER},
            )
            request.session["active_workspace_id"] = str(invitation.workspace_id)
        invitation.delete()
    messages.success(request, "Invitation accepted." if action == "accept" else "Invitation declined.")
    return redirect("workspaces:invitations")
