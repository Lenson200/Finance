from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError

from apps.users.models import User

MAX_PROFILE_IMAGE_SIZE = 5 * 1024 * 1024


class PrivateClearableFileInput(forms.ClearableFileInput):
    template_name = "users/widgets/private_clearable_file_input.html"

    def is_initial(self, value):
        return bool(value)


class RegistrationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("email", "first_name", "last_name")


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("first_name", "last_name", "profile_image")
        widgets = {
            "first_name": forms.TextInput(attrs={"autocomplete": "given-name"}),
            "last_name": forms.TextInput(attrs={"autocomplete": "family-name"}),
            "profile_image": PrivateClearableFileInput(
                attrs={"accept": "image/jpeg,image/png,image/webp"}
            ),
        }

    def clean_profile_image(self):
        image = self.cleaned_data.get("profile_image")
        if image and image.size > MAX_PROFILE_IMAGE_SIZE:
            raise ValidationError("Choose a profile image smaller than 5 MB.")
        return image


class MfaCodeForm(forms.Form):
    code = forms.CharField(
        label="Authenticator or recovery code",
        max_length=32,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "autofocus": True,
            }
        ),
    )
    trust_device = forms.BooleanField(
        required=False,
        label="Trust this device for 30 days",
    )


class CurrentPasswordForm(forms.Form):
    password = forms.CharField(
        label="Current password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class TOTPConfirmationForm(forms.Form):
    code = forms.CharField(
        label="6-digit authenticator code",
        min_length=6,
        max_length=6,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "pattern": "[0-9]{6}",
            }
        ),
    )


class DisableMFAForm(forms.Form):
    password = forms.CharField(
        label="Current password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    code = forms.CharField(
        label="Authenticator or recovery code",
        max_length=32,
        strip=True,
        widget=forms.TextInput(
            attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}
        ),
    )
