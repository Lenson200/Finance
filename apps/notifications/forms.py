from decimal import Decimal

from django import forms

from apps.notifications.models import Notification, NotificationRule


class NotificationPreferencesForm(forms.Form):
    categories = forms.MultipleChoiceField(
        choices=Notification.Category.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="In-app notification categories",
    )


class NotificationRuleForm(forms.ModelForm):
    class Meta:
        model = NotificationRule
        fields = ("kind", "account", "threshold")
        widgets = {
            "threshold": forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
        }

    def __init__(self, *args, accounts, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = accounts
        self.fields["account"].required = False
        self.fields["threshold"].min_value = Decimal("0.01")
        kind = (
            self.data.get("kind")
            if self.is_bound
            else self.initial.get("kind", self.instance.kind)
        )
        self.fields["threshold"].label = (
            "Alert when transaction is at or above"
            if kind == NotificationRule.Kind.LARGE_TRANSACTION
            else "Alert when balance is at or below"
        )
