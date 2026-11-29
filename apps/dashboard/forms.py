from django import forms
from django.utils import timezone

from apps.dashboard.models import Goal


class GoalForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target_date"].widget.attrs["min"] = timezone.localdate().isoformat()
        self.fields["target_date"].required = True

    class Meta:
        model = Goal
        fields = (
            "name",
            "category",
            "target_amount",
            "current_savings",
            "target_date",
            "contribution_frequency",
        )
        widgets = {
            "target_amount": forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
            "current_savings": forms.NumberInput(attrs={"min": "0", "step": "0.01"}),
            "target_date": forms.DateInput(attrs={"type": "date"}),
        }

    def clean_target_date(self):
        target_date = self.cleaned_data.get("target_date")
        if target_date and target_date < timezone.localdate():
            raise forms.ValidationError("Choose today or a future target date.")
        return target_date


class GoalProgressForm(forms.Form):
    current_savings = forms.DecimalField(
        min_value=0,
        max_digits=14,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"min": "0", "step": "0.01"}),
    )
