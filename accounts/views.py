from allauth.decorators import rate_limit
from django import forms
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods
from django.views.generic import TemplateView

from .forms import JoinForm
from .onboarding import SESSION_KEY, OnboardingAnswers
from .services import create_account


def not_found(request, *args, **kwargs):
    """Close an allauth page we don't offer."""
    raise Http404


@rate_limit(action="signup")
@require_http_methods(["GET", "POST"])
def join(request):
    """Create the account and household from the onboarding answers in the session."""
    if request.user.is_authenticated:
        # A double-submitted form lands here after the first submit signed the user in.
        return redirect(settings.LOGIN_REDIRECT_URL)
    form = JoinForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        answers = OnboardingAnswers.from_session(request.session) or OnboardingAnswers()
        try:
            user = create_account(
                answers,
                form.cleaned_data["email"],
                form.cleaned_data["password"],
                name=form.cleaned_data["name"],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            request.session.pop(SESSION_KEY, None)
            return redirect(settings.LOGIN_REDIRECT_URL)
    return render(request, "accounts/join.html", {"form": form})


class LandingView(TemplateView):
    """Public landing page. Signed-in visitors go to the Planner, which is home."""

    template_name = "pages/landing.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect("planning:planner")
        return super().dispatch(request, *args, **kwargs)


class AboutView(TemplateView):
    template_name = "pages/about.html"


class SettingsView(LoginRequiredMixin, TemplateView):
    """Placeholder until the settings pages land; keep the route name."""

    template_name = "pages/placeholder.html"
    extra_context = {"page_title": "Settings", "nav_section": "settings"}


class ComponentsDemoForm(forms.Form):
    """A bound form with errors, to show the controls' `:field` option."""

    household = forms.CharField(label="Household name", max_length=40)
    units = forms.ChoiceField(label="Units", choices=[("us", "US"), ("metric", "Metric")])
    agree = forms.BooleanField(
        label="Share my plans with the household", help_text="Everyone in it can edit them."
    )


class ComponentsView(TemplateView):
    """Every shared control on one page, for builders and design checks. DEBUG only."""

    template_name = "pages/components.html"

    def dispatch(self, request, *args, **kwargs):
        if not settings.DEBUG:
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        form = ComponentsDemoForm({"demo-household": "", "demo-units": "metric"}, prefix="demo")
        form.is_valid()
        return super().get_context_data(form=form, **kwargs)
