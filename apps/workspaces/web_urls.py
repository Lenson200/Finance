from django.urls import path

from apps.workspaces.pages import (
    create_shared_workspace,
    invitation_inbox,
    respond_to_invitation,
    share_workspace,
)

app_name = "workspaces"

urlpatterns = [
    path("new/", create_shared_workspace, name="create"),
    path("invitations/", invitation_inbox, name="invitations"),
    path("invitations/<uuid:invitation_id>/respond/", respond_to_invitation, name="respond_invitation"),
    path("<uuid:workspace_id>/share/", share_workspace, name="share"),
]
