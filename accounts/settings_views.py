"""Settings (#58): household defaults, people, food rules, units, theme, email, and password.

Each page runs an onboarding step form on the saved answers (`household_answers`), so the rules
match onboarding, then saves only that page's answers in one transaction (`save_settings`).
"""

from dataclasses import dataclass

from allauth.account.adapter import get_adapter
from allauth.account.forms import ChangePasswordForm
from allauth.core import ratelimit
from allauth.utils import build_absolute_uri
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .account_views import household_phrase, plan_usage
from .agent_views import connected_agents
from .forms import (
    ALLERGEN_PRESETS,
    DIET_PRESETS,
    DISLIKE_PRESETS,
    EFFORT_CHOICES,
    GOAL_CHOICES,
    MEAL_CHOICES,
    REPEAT_CHOICES,
    TONES,
    WEEKDAYS,
    AllergensStep,
    CookDaysPart,
    CookingStep,
    CuisinesStep,
    DietStep,
    DislikesStep,
    EffortPart,
    EmailChangeForm,
    EquipmentPart,
    GoalsStep,
    HouseholdStep,
    MealsStep,
    PeopleStep,
    PersonForm,
    RepetitionStep,
    restrictions,
    serving_label,
)
from .households import household_logins, pending_invites
from .models import Household, HouseholdMember
from .onboarding import Theme, Units
from .profiles import profile_id
from .scoping import Action, can, current_role, get_household
from .services import (
    PEOPLE,
    email_change_token,
    finish_email_change,
    household_answers,
    pending_email,
    read_email_change,
    remove_member,
    save_settings,
    set_theme,
    start_email_change,
)
from .views import _equipment, _servings, _timezones, timezone_name


@dataclass(frozen=True)
class Section:
    title: str
    form: type
    keys: tuple[str, ...]
    heading: str = ""


SECTIONS = {
    "household": Section("Household", HouseholdStep, ("household_name", "timezone", "units")),
    "goals": Section("Planning goals", GoalsStep, ("goals",)),
    "meals": Section("Meals and snacks", MealsStep, ("meals", "snacks")),
    "diet": Section("Diet", DietStep, ("diet",)),
    "allergens": Section(
        "Allergens", AllergensStep, ("allergens", PEOPLE), heading="Allergens and exclusions"
    ),
    "dislikes": Section("Dislikes", DislikesStep, ("dislikes",)),
    "cuisines": Section("Cuisines", CuisinesStep, ("cuisines", "cuisine_notes")),
    "equipment": Section("Equipment", EquipmentPart, ("equipment",)),
    "cook-days": Section("Cook days", CookDaysPart, ("cook_days",)),
    "effort": Section("Effort", EffortPart, ("effort",)),
    "repetition": Section(
        "Repetition and leftovers", RepetitionStep, ("repeat_tolerance", "leftovers")
    ),
}

# People are who Callie cooks for (portions, food rules, no login). Logins are under Who can sign
# in (member_views). Saves go back to the Settings index, to this group.
PEOPLE_TITLE = "People you cook for"

# Names for the "Couldn't save" toast, by error key (people keys end in the field).
FIELD_NAMES = {
    "household_name": "Household name",
    "timezone": "Time zone",
    "units": "Units",
    "meals": "Meals",
    "snacks": "Snacks per day",
    "diet": "Diet",
    "allergens": "Allergens",
    "cuisine_notes": "Anything else",
    "cook_days": "Cook days",
    "effort": "Effort",
    "repeat_tolerance": "Repetition",
    "name": "Name",
    "portion_size": "Portion size",
}


def _failed(request, errors, fallback):
    key = next(iter(errors), "")
    name = FIELD_NAMES.get(key.split(".")[-1]) or FIELD_NAMES.get(key.split(".")[0]) or fallback
    messages.error(request, f"Couldn't save. Check {name}.")


def _page(request, template, context, status=200):
    context.setdefault("nav_section", "settings")
    return render(request, template, context, status=status)


def _choices_context(answers):
    return {
        "goal_choices": GOAL_CHOICES,
        "meal_choices": MEAL_CHOICES,
        "effort_choices": EFFORT_CHOICES,
        "repeat_choices": REPEAT_CHOICES,
        "weekdays": list(enumerate(WEEKDAYS)),
        "servings": _servings(answers),
    }


# --- Overview -----------------------------------------------------------------------------------


def _joined(names, empty="None"):
    return ", ".join(names) or empty


def _count(items, noun, plural=None):
    if not items:
        return "None"
    word = noun if len(items) == 1 else (plural or f"{noun}s")
    return f"{len(items)} {word}"


def _overview(answers, member_ids, you_id=None):
    """Settings groups as (key, title, rows); each row is (link, label, current value)."""
    a = answers
    goal_names = {str(v): label for v, label, _ in GOAL_CHOICES}
    effort = {str(v): label for v, label, _ in EFFORT_CHOICES}
    repeat = {str(v): label for v, label, _ in REPEAT_CHOICES}
    meals = f"{len(a.meals)} meal{'' if len(a.meals) == 1 else 's'}"
    snacks = f"{a.snacks} snack{'' if a.snacks == 1 else 's'}"

    def link(name):
        return reverse("accounts:settings_section", args=[name])

    return [
        (
            "household",
            "Household",
            [
                (link("household"), "Household name", a.household_name or "Not set"),
                (link("household"), "Time zone", timezone_name(a.timezone)),
                (
                    link("household"),
                    "Units",
                    "US (cups, oz, lb)" if a.units == Units.US else "Metric",
                ),
            ],
        ),
        (
            "people",
            PEOPLE_TITLE,
            [
                (
                    reverse("accounts:settings_person", args=[member_id]),
                    "You" if member_id == you_id else person.name,
                    f"Portion · {serving_label(person.portion_size)}",
                )
                for person, member_id in zip(a.people, member_ids, strict=True)
            ],
        ),
        (
            "food",
            "Food",
            [
                (link("diet"), "Diet", _joined([e.name for e in a.diet or []])),
                (
                    link("allergens"),
                    "Allergens",
                    "Not answered"
                    if a.allergens is None
                    else _joined([e.name for e in a.allergens], "None known"),
                ),
                (link("dislikes"), "Dislikes", _count(a.dislikes, "food")),
                (link("cuisines"), "Cuisines", _count(a.cuisines, "picked", "picked")),
            ],
        ),
        (
            "cooking",
            "Cooking",
            [
                (link("equipment"), "Equipment", _count(a.equipment, "item")),
                (link("cook-days"), "Cook days", _joined([WEEKDAYS[d] for d in a.cook_days or []])),
                (link("effort"), "Effort", effort.get(str(a.effort or ""), "Not set")),
            ],
        ),
        (
            "planning",
            "Planning",
            [
                (
                    link("goals"),
                    "Planning goals",
                    _joined([goal_names[str(g)] for g in a.goals or []]),
                ),
                (link("meals"), "Meals and snacks", f"{meals}, {snacks}"),
                (
                    link("repetition"),
                    "Repetition and leftovers",
                    repeat.get(str(a.repeat_tolerance or ""), "Not set"),
                ),
            ],
        ),
    ]


@login_required
@never_cache
@require_http_methods(["GET"])
def settings_index(request):
    """Everyone sees Members and their own Account. Household settings and usage need Adult or
    Owner; connected agents and member management are the Owner's.

    Never cached: the browser's Back would otherwise show values from before a save (#232)."""
    household = get_household(request)
    role = current_role(request)
    context = {
        "household": household,
        "role": role,
        "can_edit": can(role, Action.EDIT),
        "can_manage": can(role, Action.MANAGE),
        "pending_email": pending_email(request.user),
        "logins": household_logins(household),
        "household_phrase": household_phrase(household),
        # A member's own household, kept while they're away.
        "own_household": Household.objects.filter(owner=request.user)
        .exclude(pk=household.pk)
        .exists(),
    }
    if context["can_edit"]:
        answers, member_ids = household_answers(household)
        context["groups"] = _overview(answers, member_ids, profile_id(request.user))
        context["can_add_person"] = len(member_ids) < 8
        context["usage"] = plan_usage(household)
    if context["can_manage"]:
        context["invites"] = pending_invites(household)
        context["agents"] = connected_agents(household)
    return _page(request, "settings/index.html", context)


@login_required
@require_POST
def settings_theme(request):
    """Light or dark, saved on the household. Returns to the page it was changed from."""
    household = get_household(request)
    try:
        theme = Theme(request.POST.get("theme", ""))
    except ValueError:
        raise Http404 from None
    set_theme(household, theme)
    back = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts=None):
        back = reverse("accounts:settings")
    return redirect(back)


# --- Household and food pages -----------------------------------------------------------------


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def settings_section(request, section):
    """One settings page built on an onboarding step form. A save returns to Settings (#234)."""
    page = SECTIONS.get(section)
    if page is None:
        raise Http404
    household = get_household(request, Action.EDIT)
    answers, member_ids = household_answers(household)
    extra = {"equipment": _equipment()} if issubclass(page.form, CookingStep) else {}
    data = request.POST if request.method == "POST" else None
    form = page.form(answers, data, **extra)
    if data is not None and form.is_valid():
        save_settings(household, form.result, page.keys, member_ids)
        messages.success(request, f"{page.title} saved")
        return redirect("accounts:settings")
    if form.errors:
        _failed(request, form.errors, page.title)
    context = {
        **_choices_context(answers),
        **extra,
        "section": section,
        "title": page.title,
        "heading": page.heading or page.title,
        "form": form,
        "values": form.values,
        "errors": form.errors,
        "answers": answers,
    }
    if section == "household":
        context["timezones"] = _timezones()
    if section == "allergens":
        you_id = profile_id(request.user)
        context["restrictions"] = [
            {**row, "is_you": member_id == you_id}
            for row, member_id in zip(restrictions(answers), member_ids, strict=True)
        ]
    if section == "diet":
        context["firm_diets"] = [e.name for e in answers.diet or [] if e.firm]
    return _page(request, f"settings/{section}.html", context, 400 if form.errors else 200)


# --- People -------------------------------------------------------------------------------------


def _people_url():
    return reverse("accounts:settings") + "#group-people"


@login_required
@require_http_methods(["GET", "POST"])
def settings_people(request):
    """Everyone's portion size. Names and food rules are on each person's own page."""
    household = get_household(request, Action.EDIT)
    answers, member_ids = household_answers(household)
    data = None
    if request.method == "POST":
        # Only portions change here: names come from the saved profiles, rows can't move.
        data = request.POST.copy()
        data["people_count"] = str(len(answers.people))
        for i, person in enumerate(answers.people):
            data[f"key-{i}"] = str(i)
            data[f"name-{i}"] = person.name
        data.pop("action", None)
    form = PeopleStep(answers, data)
    if data is not None and form.is_valid():
        save_settings(household, form.result, [PEOPLE], member_ids)
        messages.success(request, "Portions saved")
        return redirect(_people_url())
    if form.errors:
        _failed(request, form.errors, "Portion size")
    rows = [
        {**row, "member_id": member_id, "is_owner": i == 0}
        for i, (row, member_id) in enumerate(zip(form.values["rows"], member_ids, strict=True))
    ]
    return _page(
        request,
        "settings/people.html",
        {
            "title": PEOPLE_TITLE,
            "rows": rows,
            "errors": form.errors,
            "can_add_person": len(rows) < 8,
        },
        400 if form.errors else 200,
    )


def _diet_tones(entries):
    """A person's diets with the chip color each has on the Diet page."""
    palette = TONES["diet"]
    order = [p.casefold() for p in DIET_PRESETS]
    toned = []
    for i, entry in enumerate(entries):
        name = entry["name"].casefold()
        position = order.index(name) if name in order else len(order) + i
        toned.append({**entry, "tone": palette[position % len(palette)]})
    return toned


def _person_page(request, household, answers, member_ids, index):
    data = request.POST if request.method == "POST" else None
    form = PersonForm(answers, data, index=index)
    if data is not None and form.is_valid():
        ids = list(member_ids) + ([None] if index is None else [])
        save_settings(household, form.result, [PEOPLE], ids)
        name = form.result.people[-1 if index is None else index].name
        messages.success(request, f"{name} {'added' if index is None else 'saved'}")
        return redirect(_people_url())
    if form.errors:
        _failed(request, form.errors, "this person")
    person = None if index is None else answers.people[index]
    values = {**form.values, "diet": _diet_tones(form.values["diet"])}
    return _page(
        request,
        "settings/person.html",
        {
            "title": "Add person" if index is None else person.name,
            "parent_url": reverse("accounts:settings_people"),
            "parent_title": PEOPLE_TITLE,
            "person": person,
            "member_id": None if index is None else member_ids[index],
            "is_owner": index == 0,
            "values": values,
            "errors": form.errors,
            "diet_presets": DIET_PRESETS,
            "allergen_presets": ALLERGEN_PRESETS,
            "dislike_presets": DISLIKE_PRESETS,
        },
        400 if form.errors else 200,
    )


@login_required
@require_http_methods(["GET", "POST"])
def settings_person(request, member_id):
    household = get_household(request, Action.EDIT)
    answers, member_ids = household_answers(household)
    if member_id not in member_ids:
        raise Http404
    return _person_page(request, household, answers, member_ids, member_ids.index(member_id))


@login_required
@require_http_methods(["GET", "POST"])
def settings_person_add(request):
    household = get_household(request, Action.EDIT)
    answers, member_ids = household_answers(household)
    if len(member_ids) >= 8 and request.method == "GET":
        messages.error(request, "A household can have up to 8 people.")
        return redirect("accounts:settings_people")
    return _person_page(request, household, answers, member_ids, None)


@login_required
@require_POST
def settings_person_remove(request, member_id):
    household = get_household(request, Action.EDIT)
    try:
        member = remove_member(household, member_id)
    except HouseholdMember.DoesNotExist:
        raise Http404 from None
    except ValidationError as error:
        messages.error(request, error.messages[0])
        return redirect("accounts:settings_person", member_id)
    messages.success(request, f"{member.name} removed")
    return redirect(_people_url())


# --- Account ------------------------------------------------------------------------------------


TOO_MANY_TRIES = "Too many tries. Wait a minute and try again."
WAIT_TO_RESEND = "Link already sent. Wait a few minutes before sending another."


def _send_email_change_link(request, email: str) -> bool:
    """Email the pending change's link, at most once every few minutes per address (allauth's
    own confirm_email limit). False when the limit is hit and nothing was sent."""
    if not ratelimit.consume(request, action="confirm_email", key=email.lower()):
        return False
    token = email_change_token(request.user)
    url = build_absolute_uri(request, reverse("accounts:settings_email_confirm", args=[token]))
    get_adapter(request).send_mail(
        "account/email/email_change", email, {"user": request.user, "confirm_url": url}
    )
    return True


@login_required
@require_http_methods(["GET", "POST"])
def settings_email(request):
    form = EmailChangeForm(request.POST or None, user=request.user)
    if request.method == "POST":
        if not ratelimit.consume(request, action="change_password", user=request.user):
            messages.error(request, TOO_MANY_TRIES)
            return _page(request, "settings/email.html", _email_context(form), 429)
        if form.is_valid():
            email = form.cleaned_data["email"]
            if email == pending_email(request.user):  # same address again: keep its link
                if not _send_email_change_link(request, email):
                    messages.error(request, WAIT_TO_RESEND)
                return redirect("accounts:settings_email_sent")
            start_email_change(request.user, email)
            _send_email_change_link(request, email)
            return redirect("accounts:settings_email_sent")
    if form.errors:
        name = "New email" if "email" in form.errors else "Current password"
        messages.error(request, f"Couldn't save. Check {name}.")
    status = 400 if form.errors else 200
    return _page(request, "settings/email.html", _email_context(form), status)


def _email_context(form):
    return {"title": "Email", "heading": "Change email", "form": form}


@login_required
@require_http_methods(["GET", "POST"])
def settings_email_sent(request):
    """Check your inbox. Resend posts here."""
    pending = pending_email(request.user)
    if pending is None:
        return redirect("accounts:settings_email")
    if request.method == "POST":
        if _send_email_change_link(request, pending):
            messages.success(request, "Link sent again")
        else:
            messages.error(request, WAIT_TO_RESEND)
        return redirect(request.path)
    return _page(request, "settings/email_sent.html", {"title": "Email", "pending": pending})


@require_http_methods(["GET", "POST"])
def settings_email_confirm(request, token):
    """The link in the new inbox. GET shows a button so mail scanners can't confirm; POST
    switches the login email. Works without logging in: the signed link is the proof."""
    found = read_email_change(token)
    if request.method == "POST" and found is not None:
        if finish_email_change(token):
            messages.success(request, "Email changed")
            if request.user.is_authenticated:
                return redirect("accounts:settings")
            return redirect("account_login")
        found = None
    context = {"title": "Email", "email": found[1] if found else None}
    return render(request, "settings/email_confirm.html", context, status=200 if found else 400)


@login_required
@require_http_methods(["GET", "POST"])
def settings_password(request):
    form = ChangePasswordForm(user=request.user, data=request.POST or None)
    if request.method == "POST" and not ratelimit.consume(
        request, action="change_password", user=request.user
    ):
        messages.error(request, TOO_MANY_TRIES)
        context = {"title": "Password", "heading": "Change password", "form": form}
        return _page(request, "settings/password.html", context, 429)
    if request.method == "POST" and form.is_valid():
        form.save()
        update_session_auth_hash(request, request.user)
        messages.success(request, "Password changed")
        return redirect("accounts:settings")
    if form.errors:
        first = next(iter(form.errors))
        name = {"oldpassword": "Current password", "password1": "New password"}.get(
            first, "Confirm new password"
        )
        messages.error(request, f"Couldn't save. Check {name}.")
    status = 400 if form.errors else 200
    return _page(
        request,
        "settings/password.html",
        {"title": "Password", "heading": "Change password", "form": form},
        status,
    )
