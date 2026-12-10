from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password


class JoinForm(forms.Form):
    """The Account step: the last onboarding step."""

    name = forms.CharField(max_length=150)
    email = forms.EmailField()
    password = forms.CharField(strip=False, widget=forms.PasswordInput)

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("password") and cleaned.get("email"):
            user = get_user_model()(email=cleaned["email"], first_name=cleaned.get("name", ""))
            try:
                validate_password(cleaned["password"], user)
            except forms.ValidationError as error:
                self.add_error("password", error)
        return cleaned
