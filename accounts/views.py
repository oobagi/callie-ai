import json
from decimal import Decimal
from urllib.parse import urlsplit
from zoneinfo import available_timezones

from allauth.core import ratelimit
from allauth.decorators import rate_limit
from django import forms
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods
from django.views.generic import TemplateView
from oauth2_provider.models import get_access_token_model, get_application_model
from oauth2_provider.settings import oauth2_settings
from oauth2_provider.views import AuthorizationView
from oauth2_provider.views.dynamic_client_registration import DynamicClientRegistrationView
from pydantic import ValidationError as SchemaError

from catalog.models import Equipment

from .connected_agents import connect_agent, granted_scope
from .forms import (
    EFFORT_CHOICES,
    GOAL_CHOICES,
    MEAL_CHOICES,
    REPEAT_CHOICES,
    STEP_FORMS,
    WEEKDAYS,
    JoinForm,
    format_amount,
    serving_label,
)
from .onboarding import SESSION_KEY, OnboardingAnswers, Step, Units
from .scoping import get_household
from .services import create_account

STEPS = list(Step)
TEN_STEPS = STEPS.index(Step.REVIEW)


# --- Onboarding --------------------------------------------------------------------------------


def _answers(request) -> OnboardingAnswers:
    """Answers saved in this browser's session. Unreadable leftovers start over."""
    try:
        return OnboardingAnswers.from_session(request.session) or OnboardingAnswers()
    except SchemaError:
        request.session.pop(SESSION_KEY, None)
        return OnboardingAnswers()


def _step_url(step: Step) -> str:
    if step is Step.ACCOUNT:
        return reverse("account_signup")
    return reverse("accounts:onboarding_step", args=[step.value])


def _first_open(answers: OnboardingAnswers) -> Step:
    """The step to resume at: the first one not finished yet."""
    return answers.next_step() or Step.ACCOUNT


def _shell(step: Step) -> dict:
    """Progress bar and Back link for a step."""
    index = STEPS.index(step)
    back = reverse("accounts:onboarding") + "?start" if index == 0 else _step_url(STEPS[index - 1])
    return {
        "step": step.value,
        "progress": round(100 * (index + 1) / len(STEPS)),
        "back_url": back,
        "step_number": index + 1,
        "step_total": len(STEPS),
    }


def _equipment():
    """The shared equipment list, each with its picture when there is one."""
    items = list(Equipment.objects.order_by("name"))
    for item in items:
        path = f"img/equipment/{item.slug}.png"
        item.image = path if finders.find(path) else ""
    return items


@require_GET
def onboarding(request):
    """The intro. A visitor with saved progress goes back to the first unfinished step."""
    if request.user.is_authenticated:
        return redirect("planning:planner")
    answers = _answers(request)
    if answers.completed_steps and "start" not in request.GET:
        return redirect(_step_url(_first_open(answers)))
    return render(
        request,
        "onboarding/intro.html",
        {"next_url": _step_url(_first_open(answers)), "step_count": TEN_STEPS},
    )


@require_http_methods(["GET", "POST"])
def onboarding_step(request, step):
    """One wizard step. Each valid Continue saves to the session; nothing needs an account."""
    if request.user.is_authenticated:
        return redirect("planning:planner")
    try:
        step = Step(step)
    except ValueError:
        raise Http404 from None
    answers = _answers(request)
    first_open = _first_open(answers)
    if step is Step.ACCOUNT or STEPS.index(step) > STEPS.index(first_open):
        return redirect(_step_url(min(first_open, step, key=STEPS.index)))
    if step is Step.REVIEW:
        return _review(request, answers)

    extra = {"equipment": _equipment()} if step is Step.COOKING else {}
    data = request.POST if request.method == "POST" else None
    form = STEP_FORMS[step](answers, data, **extra)
    to_review = (data or request.GET).get("return") == "review"
    if data is not None:
        saved = form.skip() if data.get("action") == "skip" else form.is_valid()
        if saved:
            form.result.to_session(request.session)
            following = Step.REVIEW if to_review else STEPS[STEPS.index(step) + 1]
            return redirect(_step_url(min(following, _first_open(form.result), key=STEPS.index)))
    context = {
        **_shell(step),
        **extra,
        "form": form,
        "values": form.values,
        "errors": form.errors,
        "optional": form.optional,
        "to_review": to_review,
        "answers": answers,
        "goal_choices": GOAL_CHOICES,
        "meal_choices": MEAL_CHOICES,
        "effort_choices": EFFORT_CHOICES,
        "repeat_choices": REPEAT_CHOICES,
        "weekdays": list(enumerate(WEEKDAYS)),
        "servings": _servings(answers),
    }
    if step is Step.HOUSEHOLD:
        context["timezones"] = _timezones()
        context["detect_timezone"] = Step.HOUSEHOLD not in answers.completed_steps
    status = 400 if form.errors else 200
    return render(request, f"onboarding/{step.value}.html", context, status=status)


def _timezones():
    return sorted(tz for tz in available_timezones() if "/" in tz and not tz.startswith("Etc/"))


def _servings(answers):
    """How portion sizes add up: "1¾ servings (You 1, Ava ¾)"."""
    total = sum((p.portion_size for p in answers.people), Decimal(0))
    parts = ", ".join(f"{p.name} {format_amount(p.portion_size)}" for p in answers.people)
    return f"{serving_label(total)} ({parts})"


def _names(entries, *, firm_note=False):
    if entries is None:
        return None
    return [
        f"{e.name} (must)" if firm_note and getattr(e, "firm", False) else e.name for e in entries
    ]


def _review_rows(answers):
    """Grouped summary rows. Each links to its step; `warnings` flag what needs a look."""
    a = answers
    unanswered = "Not answered"

    def joined(items, empty="None"):
        return unanswered if items is None else (" · ".join(items) or empty)

    goal_names = dict((str(v), label) for v, label, _ in GOAL_CHOICES)
    effort = dict((str(v), label) for v, label, _ in EFFORT_CHOICES)
    repeat = dict((str(v), label) for v, label, _ in REPEAT_CHOICES)
    units = "US (cups, oz, lb)" if a.units == Units.US else "Metric"
    snacks = f"{a.snacks} snack{'' if a.snacks == 1 else 's'}"
    meals = f"{len(a.meals)} meal{'' if len(a.meals) == 1 else 's'}"

    custom = [e.name for e in a.allergens or [] if e.custom]
    for person in a.people:
        custom += [e.name for e in person.allergens or [] if e.custom]
    allergen_warnings = [f"Confirm what \u201c{name}\u201d covers" for name in custom]
    diet_warnings = [
        f"Confirm what \u201c{e.name}\u201d means" for e in a.diet or [] if e.custom and e.firm
    ]

    def allergen_text():
        parts = [f"Everyone: {joined(_names(a.allergens), 'No allergies')}"]
        for person in a.people:
            if person.allergens is not None:
                parts.append(f"{person.name}: {joined(_names(person.allergens), 'No allergies')}")
        return " · ".join(parts)

    days = [WEEKDAYS[d] for d in a.cook_days or []]
    tools = Equipment.objects.filter(slug__in=a.equipment or []).values_list("name", flat=True)
    cooking = [", ".join(tools) or "No equipment", ", ".join(days) or "No cook days"]
    cooking_warnings = (
        ["No equipment picked. Recipes that need any will be left out."] if not tools else []
    )
    if a.effort:
        cooking.append(f"{effort[str(a.effort)]} effort")
    return [
        (
            "Household",
            [
                ("household", "Household", f"{a.household_name or 'No name'} · {units}", []),
                (
                    "people",
                    "People",
                    " · ".join(f"{p.name} {serving_label(p.portion_size)}" for p in a.people),
                    [],
                ),
                ("meals", "Meals", f"{meals} · {snacks}", []),
                (
                    "goals",
                    "Planning goals",
                    joined([goal_names[str(g)] for g in a.goals] if a.goals is not None else None),
                    [],
                ),
            ],
        ),
        (
            "Food",
            [
                ("diet", "Diet", joined(_names(a.diet, firm_note=True)), diet_warnings),
                ("allergens", "Allergens", allergen_text(), allergen_warnings),
                ("dislikes", "Dislikes", joined(a.dislikes), []),
                (
                    "cuisines",
                    "Cuisines",
                    joined(a.cuisines),
                    [],
                ),
            ],
        ),
        (
            "Cooking",
            [
                ("cooking", "Cooking", " · ".join(cooking), cooking_warnings),
                (
                    "repetition",
                    "Repetition",
                    repeat.get(str(a.repeat_tolerance or ""), unanswered)
                    + (" · Leftovers on" if a.leftovers else ""),
                    [],
                ),
            ],
        ),
    ]


def _add_new(shared, own):
    """The shared names, then the person's own that aren't already there (ignoring case)."""
    seen = {name.casefold() for name in shared}
    return shared + [name for name in own if name.casefold() not in seen]


def _restrictions(answers):
    """What each person can never eat: household rules plus their own. A person's entries
    only add to the household's; they never remove one."""
    shared_diet = [e.name for e in answers.diet or [] if e.firm]
    shared_allergens = [e.name for e in answers.allergens or []]
    rows = []
    for person in answers.people:
        diet = _add_new(shared_diet, [e.name for e in person.diet or [] if e.firm])
        allergens = _add_new(shared_allergens, [e.name for e in person.allergens or []])
        rows.append({"name": person.name, "rules": diet + allergens})
    return rows


def _review(request, answers):
    if request.method == "POST":
        data = answers.model_dump(mode="json")
        data["completed_steps"] = [*data["completed_steps"], Step.REVIEW.value]
        OnboardingAnswers.model_validate(data).to_session(request.session)
        return redirect("account_signup")
    groups = _review_rows(answers)
    flagged = [label for _, rows in groups for _, label, _, warns in rows if warns]
    return render(
        request,
        "onboarding/review.html",
        {
            **_shell(Step.REVIEW),
            "groups": groups,
            "flagged": flagged,
            "restrictions": _restrictions(answers),
        },
    )


@login_required
@require_GET
def onboarding_done(request):
    """After the account exists. Opening the planner never starts a plan."""
    return render(request, "onboarding/done.html", {"first_name": request.user.first_name})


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
    answers = _answers(request)
    if _first_open(answers) is not Step.ACCOUNT:
        # /join/ starts onboarding; the account form is its last step, after Review. A POST
        # from a stale tab can't skip ahead and make an account from default answers.
        if answers.completed_steps:
            return redirect(_step_url(_first_open(answers)))
        return redirect("accounts:onboarding")
    form = JoinForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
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
            return redirect("accounts:onboarding_done")
    return render(request, "accounts/join.html", {"form": form, **_shell(Step.ACCOUNT)})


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
    password = forms.CharField(label="Password", widget=forms.PasswordInput)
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


# --- Connected agents (docs/ai.md#mcp-server) --------------------------------------------------

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
ALLOWED_GRANTS = {"authorization_code", "refresh_token"}


class ConnectAgentView(AuthorizationView):
    """The Connect agent page: DOT's consent step, where the owner can lower the scope to read.

    A logged-out visitor goes to Log in first and comes back here.
    """

    template_name = "oauth2_provider/authorize.html"

    def get(self, request, *args, **kwargs):
        # DOT only refuses `plain` at the token step; say so before the user approves.
        if request.GET.get("code_challenge_method") != "S256":
            error = {"error": "invalid_request", "description": "This agent must use PKCE S256."}
            return self.render_to_response({"error": error}, status=400)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["can_write"] = "write" in kwargs.get("scopes", [])
        context["read_only"] = not context["can_write"]
        return context

    def form_valid(self, form):
        allow = form.cleaned_data.get("allow")
        if allow:
            # Only an owner with a household can connect; staff-only users can't.
            get_household(self.request)
        write = self.request.POST.get("access") == "write"
        scope = granted_scope(form.cleaned_data["scope"], write)
        form.cleaned_data["scope"] = scope
        response = super().form_valid(form)
        if allow and self.success_url:  # unset when DOT answered with an error redirect
            application = get_application_model().objects.get(
                client_id=form.cleaned_data["client_id"]
            )
            connect_agent(self.request.user, application, scope)
        return response


class RegisterClientView(DynamicClientRegistrationView):
    """Open client registration (RFC 7591), rate limited per IP.

    Only the code flow (with PKCE) and refresh are allowed, and http redirects only for loopback
    hosts. RFC 7592 updates are off, so these checks can't be skipped later: the registration
    access token DOT issues is deleted and left out of the response.
    """

    def post(self, request, *args, **kwargs):
        if not ratelimit.consume(request, action="oauth_register"):
            return _registration_error("slow_down", "Too many registrations.", status=429)
        try:
            metadata = json.loads(request.body)
        except ValueError:
            metadata = None
        if isinstance(metadata, dict):
            if error := _check_client_metadata(metadata):
                return error
        response = super().post(request, *args, **kwargs)  # DOT reports a malformed body
        if response.status_code != 201:
            return response
        data = json.loads(response.content)
        data.pop("registration_access_token", None)
        data.pop("registration_client_uri", None)
        get_access_token_model().objects.filter(
            application__client_id=data["client_id"], scope=oauth2_settings.DCR_REGISTRATION_SCOPE
        ).delete()
        return JsonResponse(data, status=201)


def _registration_error(error, description, status=400):
    return JsonResponse({"error": error, "error_description": description}, status=status)


def _check_client_metadata(metadata: dict):
    """The registration error for metadata Callie refuses, or None."""
    grants = metadata.get("grant_types", ["authorization_code"])
    responses = metadata.get("response_types", ["code"])
    if not isinstance(grants, list) or not set(grants) <= ALLOWED_GRANTS or not grants:
        return _registration_error(
            "invalid_client_metadata", "Only authorization_code and refresh_token are allowed."
        )
    if not isinstance(responses, list) or not set(responses) <= {"code"}:
        return _registration_error("invalid_client_metadata", "Only the code response is allowed.")
    uris = metadata.get("redirect_uris") or []
    if not isinstance(uris, list):
        return None  # DOT rejects it
    for entry in uris:
        # DOT stores the list space-separated, so one entry could smuggle in several URIs.
        pieces = str(entry).split()
        if len(pieces) != 1:
            return _registration_error("invalid_redirect_uri", "One URI per entry.")
        uri = pieces[0]
        try:
            parts = urlsplit(uri)
            host = parts.hostname
        except ValueError:
            return _registration_error("invalid_redirect_uri", "That redirect URI isn't valid.")
        # A user part or a backslash can make browsers and parsers disagree on the host.
        if "\\" in uri or "@" in parts.netloc:
            return _registration_error(
                "invalid_redirect_uri", "Redirect URIs can't have a user part or backslashes."
            )
        if parts.scheme == "http" and host not in LOOPBACK_HOSTS:
            return _registration_error(
                "invalid_redirect_uri", "http redirect URIs must use a loopback host."
            )
    return None
