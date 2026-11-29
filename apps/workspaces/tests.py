import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Account, AccountAccess
from apps.categories.models import Category
from apps.workspaces.models import Membership, Workspace, WorkspaceInvitation


class WorkspaceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="owner@example.com",
            password="password",
        )
        self.client.force_login(self.user)

    def test_workspace_creation_assigns_owner_membership(self):
        response = self.client.post(
            "/api/workspaces/",
            data=json.dumps({"name": "Family"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        workspace = Workspace.objects.get(pk=response.json()["id"])
        self.assertEqual(workspace.created_by, self.user)
        self.assertEqual(
            Membership.objects.get(workspace=workspace, user=self.user).role,
            Membership.Role.OWNER,
        )
        self.assertTrue(
            Category.objects.filter(
                workspace=workspace,
                group="Food",
                name="Groceries",
            ).exists()
        )

    def test_user_can_have_memberships_in_multiple_workspaces(self):
        first = Workspace.objects.create(name="First", created_by=self.user)
        second = Workspace.objects.create(name="Second", created_by=self.user)
        Membership.objects.create(workspace=first, user=self.user, role=Membership.Role.OWNER)
        Membership.objects.create(workspace=second, user=self.user, role=Membership.Role.VIEWER)

        response = self.client.get("/api/workspaces/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["workspaces"]), 2)

    def test_shared_workspace_form_saves_configuration_and_owner_membership(self):
        response = self.client.post(
            "/workspaces/new/",
            {
                "name": "Family finances",
                "base_currency": "qar",
                "timezone": "Asia/Qatar",
            },
        )

        self.assertRedirects(response, "/")
        workspace = Workspace.objects.get(name="Family finances")
        self.assertEqual(workspace.workspace_type, Workspace.WorkspaceType.SHARED)
        self.assertEqual(workspace.base_currency, "QAR")
        self.assertEqual(workspace.timezone, "Asia/Qatar")
        self.assertEqual(
            Membership.objects.get(workspace=workspace, user=self.user).role,
            Membership.Role.OWNER,
        )
        self.assertEqual(self.client.session["active_workspace_id"], str(workspace.pk))

    def test_shared_workspace_rejects_invalid_currency_or_timezone(self):
        response = self.client.post(
            "/workspaces/new/",
            {
                "name": "Invalid setup",
                "base_currency": "US",
                "timezone": "Not/A_Real_Zone",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Workspace.objects.filter(name="Invalid setup").exists())


class WorkspaceInvitationTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user(email="owner@example.com", password="password")
        self.recipient = users.create_user(email="member@example.com", password="password")
        self.other = users.create_user(email="other@example.com", password="password")
        self.workspace = Workspace.objects.create(
            name="Shared", created_by=self.owner, workspace_type=Workspace.WorkspaceType.SHARED
        )
        Membership.objects.create(workspace=self.workspace, user=self.owner, role=Membership.Role.OWNER)
        self.share_url = reverse("workspaces:share", args=[self.workspace.pk])
        self.client.force_login(self.owner)

    def invite(self, email="member@example.com"):
        return self.client.post(self.share_url, {"action": "invite", "email": email})

    def test_accept_requires_recipient_and_does_not_grant_private_accounts(self):
        account = Account.objects.create(
            workspace=self.workspace, name="Private account",
            account_type=Account.AccountType.BANK, currency="USD", opening_balance="100",
        )
        self.invite("MEMBER@EXAMPLE.COM")
        invitation = WorkspaceInvitation.objects.get()
        self.assertFalse(Membership.objects.filter(workspace=self.workspace, user=self.recipient).exists())
        response_url = reverse("workspaces:respond_invitation", args=[invitation.pk])
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(response_url, {"action": "accept"}).status_code, 404)
        self.client.force_login(self.recipient)
        self.assertContains(self.client.get(reverse("workspaces:invitations")), "Shared")
        self.assertEqual(self.client.post(response_url, {"action": "accept"}).status_code, 302)
        membership = Membership.objects.get(workspace=self.workspace, user=self.recipient)
        self.assertEqual(membership.role, Membership.Role.MEMBER)
        self.assertFalse(AccountAccess.objects.filter(account=account, membership=membership).exists())
        response = self.client.get(f"/api/workspaces/{self.workspace.pk}/accounts/")
        self.assertEqual(response.json(), {"accounts": []})
        self.assertFalse(WorkspaceInvitation.objects.exists())
        self.assertEqual(self.client.post(response_url, {"action": "accept"}).status_code, 404)

    def test_cancel_decline_expiry_and_removed_owner_invalidate_invitations(self):
        self.invite()
        invitation = WorkspaceInvitation.objects.get()
        response_url = reverse("workspaces:respond_invitation", args=[invitation.pk])
        self.client.post(self.share_url, {"action": "cancel", "email": self.recipient.email})
        self.client.force_login(self.recipient)
        self.assertEqual(self.client.post(response_url, {"action": "accept"}).status_code, 404)
        self.client.force_login(self.owner)
        self.invite()
        invitation = WorkspaceInvitation.objects.get()
        response_url = reverse("workspaces:respond_invitation", args=[invitation.pk])
        self.client.force_login(self.recipient)
        self.client.post(response_url, {"action": "decline"})
        self.assertFalse(Membership.objects.filter(workspace=self.workspace, user=self.recipient).exists())
        self.client.force_login(self.owner)
        self.invite()
        invitation = WorkspaceInvitation.objects.get()
        invitation.expires_at = timezone.now() - timedelta(seconds=1)
        invitation.save(update_fields=["expires_at"])
        self.client.force_login(self.recipient)
        self.assertNotContains(self.client.get(reverse("workspaces:invitations")), "Shared")
        self.assertEqual(self.client.post(reverse("workspaces:respond_invitation", args=[invitation.pk]), {"action": "accept"}).status_code, 404)
        invitation.expires_at = timezone.now() + timedelta(days=1)
        invitation.save(update_fields=["expires_at"])
        Membership.objects.filter(workspace=self.workspace, user=self.owner).delete()
        self.assertNotContains(self.client.get(reverse("workspaces:invitations")), "Shared")
        self.assertEqual(self.client.post(reverse("workspaces:respond_invitation", args=[invitation.pk]), {"action": "accept"}).status_code, 410)

    def test_nonowners_and_personal_workspaces_cannot_share(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.share_url, {"action": "invite", "email": self.recipient.email}).status_code, 404)
        self.client.force_login(self.owner)
        self.workspace.workspace_type = Workspace.WorkspaceType.PERSONAL
        self.workspace.save(update_fields=["workspace_type"])
        self.assertEqual(self.client.get(self.share_url).status_code, 404)
        self.assertFalse(WorkspaceInvitation.objects.exists())

    def test_generic_response_and_rate_limit_for_known_and_unknown_email(self):
        known = self.invite()
        unknown = self.invite("unknown@example.com")
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.url, unknown.url)
        self.assertEqual(WorkspaceInvitation.objects.count(), 1)
        for _ in range(18):
            self.invite("unknown@example.com")
        self.assertEqual(self.invite("unknown@example.com").status_code, 429)

    def test_removing_member_revokes_grants_and_reinvitation_does_not_restore_them(self):
        member = Membership.objects.create(workspace=self.workspace, user=self.recipient, role=Membership.Role.MEMBER)
        account = Account.objects.create(workspace=self.workspace, name="Shared account", account_type="bank", currency="USD")
        member_account = Account.objects.create(
            workspace=self.workspace, name="Member account", account_type="bank",
            currency="USD", created_by=self.recipient,
        )
        AccountAccess.objects.create(account=account, membership=member)
        WorkspaceInvitation.objects.create(
            workspace=self.workspace, recipient=self.recipient, invited_by=self.owner,
            expires_at=timezone.now() + timedelta(days=1),
        )
        self.client.post(self.share_url, {"action": "remove-member", "membership_id": member.pk})
        self.assertFalse(AccountAccess.objects.filter(membership=member).exists())
        self.assertFalse(WorkspaceInvitation.objects.filter(recipient=self.recipient).exists())
        member_account.name = "Renamed account"
        member_account.save()
        self.invite()
        invitation = WorkspaceInvitation.objects.get()
        self.client.force_login(self.recipient)
        self.client.post(reverse("workspaces:respond_invitation", args=[invitation.pk]), {"action": "accept"})
        self.assertFalse(AccountAccess.objects.filter(account=account, membership__user=self.recipient).exists())
