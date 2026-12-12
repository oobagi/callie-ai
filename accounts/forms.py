from decimal import Decimal
from fractions import Fraction
from zoneinfo import available_timezones

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from pydantic import ValidationError as SchemaError

from .onboarding import (
    MAX_PEOPLE,
    MAX_SNACKS,
    Goal,
    Level,
    MealSlot,
    OnboardingAnswers,
    Step,
    Units,
)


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


# --- Onboarding steps --------------------------------------------------------------------------
#
# Each step reads its fields from POST, checks them, and merges them into the session answers.
# The merged answers go through `OnboardingAnswers` again, so the server rules in
# accounts/onboarding.py always apply. An invalid step saves nothing and keeps what was typed.

ADD = "add"
REMOVE = "remove"

GOAL_CHOICES = [
    (Goal.SAVE_TIME, "Save time", "timer"),
    (Goal.COOK_FEWER, "Cook fewer times", "chef-hat"),
    (Goal.REDUCE_WASTE, "Reduce waste", "recycle"),
    (Goal.BUDGET, "Stick to a budget", "piggy-bank"),
    (Goal.VARIETY, "More variety", "shuffle"),
]
MEAL_CHOICES = [
    (MealSlot.BREAKFAST, "Breakfast", "coffee"),
    (MealSlot.LUNCH, "Lunch", "sandwich"),
    (MealSlot.DINNER, "Dinner", "utensils"),
]
DIET_PRESETS = [
    "Vegetarian",
    "Vegan",
    "Pescatarian",
    "Halal",
    "Kosher",
    "Gluten-free",
    "Dairy-free",
    "Low-carb",
]
ALLERGEN_PRESETS = [
    "Peanuts",
    "Tree nuts",
    "Shellfish",
    "Fish",
    "Eggs",
    "Milk",
    "Soy",
    "Wheat",
    "Sesame",
]
DISLIKE_PRESETS = ["Olives", "Blue cheese", "Eggplant", "Beets", "Raisins", "Liver"]
CUISINE_PRESETS = [
    "Japanese",
    "Korean",
    "Thai",
    "Mexican",
    "Italian",
    "Indian",
    "Chinese",
    "American",
    "Mediterranean",
]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
EFFORT_CHOICES = [
    (Level.LOW, "Low", "Simple recipes and short cook days."),
    (Level.MEDIUM, "Medium", "A mix of quick and bigger recipes."),
    (Level.HIGH, "High", "Bigger recipes and longer cook days."),
]
REPEAT_CHOICES = [
    (Level.HIGH, "Same meal all week is fine", "repeat"),
    (Level.MEDIUM, "A few times a week", "repeat-2"),
    (Level.LOW, "Rarely, keep it fresh", "sparkles"),
]

FRACTIONS = {"¼": "1/4", "½": "1/2", "¾": "3/4", "⅓": "1/3", "⅔": "2/3"}
PORTION_STEP = Decimal("0.25")


def format_amount(value) -> str:
    """1.75 -> "1¾", 0.5 -> "½", 2 -> "2". Other values keep their decimals."""
    value = Decimal(value)
    whole, part = divmod(value, 1)
    glyph = {Decimal("0.25"): "¼", Decimal("0.5"): "½", Decimal("0.75"): "¾"}.get(part)
    if not part:
        return str(int(whole))
    if glyph is None:
        return format(value.normalize(), "f")
    return f"{int(whole) or ''}{glyph}"


def parse_amount(text: str) -> Decimal | None:
    """Read "¾", "1½", "1 1/2", "3/4", or "0.75". None when it isn't a number."""
    text = (text or "").strip()
    for glyph, ratio in FRACTIONS.items():
        text = text.replace(glyph, f" {ratio}")
    try:
        total = sum((Fraction(part) for part in text.split()), Fraction(0))
    except ValueError, ZeroDivisionError:
        return None
    if not text.split():
        return None
    return (Decimal(total.numerator) / Decimal(total.denominator)).quantize(Decimal("0.01"))


def serving_label(value) -> str:
    return f"{format_amount(value)} serving{'' if Decimal(value) <= 1 else 's'}"


def _canonical(name: str, presets: list[str]) -> tuple[str, bool]:
    """A preset's own spelling when the text matches one, ignoring case; else custom text."""
    for preset in presets:
        if preset.casefold() == name.casefold():
            return preset, False
    return name, True


def _merge_names(names, presets) -> list[tuple[str, bool]]:
    """Unique (name, custom) pairs in order; presets and custom text never repeat."""
    seen, merged = set(), []
    for raw in names:
        name = " ".join(raw.split())
        if not name:
            continue
        name, custom = _canonical(name, presets)
        if name.casefold() not in seen:
            seen.add(name.casefold())
            merged.append((name, custom))
    return merged


def _add_new(shared, own):
    """The shared names, then the person's own that aren't already there (ignoring case)."""
    seen = {name.casefold() for name in shared}
    return shared + [name for name in own if name.casefold() not in seen]


def restrictions(answers):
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


# Picked chips get a color from their step's palette, in order.
TONES = {
    "diet": ["teal", "blue", "pink", "purple", "yellow", "green", "blue", "orange"],
    "cuisines": ["pink", "blue", "teal", "yellow", "purple", "orange", "green", "teal", "blue"],
}


def _options(presets, selected: list[tuple[str, bool]], palette=()):
    """Chip options: every preset, then custom entries, each marked selected or not."""
    chosen = {name.casefold() for name, _ in selected}
    options = [{"name": p, "selected": p.casefold() in chosen, "custom": False} for p in presets]
    options += [{"name": n, "selected": True, "custom": True} for n, custom in selected if custom]
    for index, option in enumerate(options):
        option["tone"] = palette[index % len(palette)] if palette else ""
    return options


def schema_errors(error: SchemaError) -> dict[str, str]:
    """Pydantic errors as {field key: message}. People keys look like "people.1.name"."""
    errors = {}
    for item in error.errors():
        loc = [str(part) for part in item["loc"]]
        if loc[:1] == ["people"] and len(loc) >= 3:
            key = f"allergens.p{loc[1]}" if loc[2] == "allergens" else ".".join(loc[:3])
        elif loc[:1] == ["allergens"]:
            key = "allergens.everyone"
        else:
            key = loc[0] if loc else "__all__"
        if item["type"] == "string_too_long":
            message = "Keep it under 80 characters."
        else:
            message = item["msg"].removeprefix("Value error, ")
        errors.setdefault(key, message)
    return errors


class StepForm:
    """One onboarding step. `values` drives the template; `result` is the merged answers."""

    step: Step
    optional = False

    def __init__(self, answers: OnboardingAnswers, data=None, **extra):
        self.answers = answers
        self.data = data
        self.extra = extra
        self.errors: dict[str, str] = {}
        self.rerender = False  # an Add or Remove press: show the change, save nothing
        self.result: OnboardingAnswers | None = None
        self.values = self.read(data) if data is not None else self.initial()
        if self.rerender:
            self.errors = {}  # only the press is shown; errors wait for Continue

    def initial(self) -> dict:
        raise NotImplementedError

    def read(self, data) -> dict:
        """Parse POST into display values and `self.updates`; add errors as found."""
        raise NotImplementedError

    def skipped(self) -> dict:
        """Answers for "Skip for now": unanswered, not "none"."""
        raise NotImplementedError

    def is_valid(self) -> bool:
        if self.data is None or self.rerender or self.errors:
            return False
        return self._merge(self.updates)

    def skip(self) -> bool:
        return self.optional and self._merge(self.skipped())

    def _merge(self, updates) -> bool:
        data = self.answers.model_dump(mode="json")
        data.update(updates)
        data["completed_steps"] = [*data["completed_steps"], self.step.value]
        try:
            self.result = OnboardingAnswers.model_validate(data)
        except SchemaError as error:
            self.errors.update(schema_errors(error))
            return False
        return True


class HouseholdStep(StepForm):
    step = Step.HOUSEHOLD

    def initial(self):
        a = self.answers
        return {"household_name": a.household_name, "timezone": a.timezone, "units": a.units}

    def read(self, data):
        values = {
            "household_name": data.get("household_name", "").strip(),
            "timezone": data.get("timezone", ""),
            "units": data.get("units", ""),
        }
        if values["timezone"] not in available_timezones():
            self.errors["timezone"] = "Choose a valid time zone."
        if values["units"] not in set(Units):
            self.errors["units"] = "Choose metric or US units."
        self.updates = values
        return values


class PeopleStep(StepForm):
    step = Step.PEOPLE

    def initial(self):
        return {
            "rows": [
                {
                    "key": str(i),
                    "name": p.name,
                    "portion": format_amount(p.portion_size),
                    "label": serving_label(p.portion_size),
                }
                for i, p in enumerate(self.answers.people)
            ]
        }

    def read(self, data):
        try:
            count = min(max(int(data.get("people_count", 1)), 1), MAX_PEOPLE)
        except ValueError:
            count = 1
        rows = [
            {
                "key": data.get(f"key-{i}", ""),
                "name": data.get(f"name-{i}", "").strip(),
                "portion": data.get(f"portion-{i}", "").strip(),
            }
            for i in range(count)
        ]
        action = data.get("action", "")
        if action == ADD:
            if len(rows) < MAX_PEOPLE:
                rows.append({"key": "", "name": "", "portion": "1"})
            self.rerender = True
        elif action.startswith(f"{REMOVE}-"):
            index = action.removeprefix(f"{REMOVE}-")
            if index.isdigit() and 0 < int(index) < len(rows):
                rows.pop(int(index))
            self.rerender = True
        old = self.answers.people
        people = []
        for i, row in enumerate(rows):
            portion = parse_amount(row["portion"])
            row["label"] = serving_label(portion) if portion and portion > 0 else ""
            # An Add or Remove press shows the change with no errors.
            if not self.rerender and not row["name"]:
                row["name_error"] = self.errors[f"people.{i}.name"] = "Enter a name."
            if not self.rerender and (portion is None or not 0 < portion <= 5):
                row["portion_error"] = self.errors[f"people.{i}.portion_size"] = (
                    "Use a portion from ¼ to 5."
                )
            # Keep each person's own allergens when their row moves.
            key = row["key"]
            known = key.isdigit() and int(key) < len(old)
            kept = old[int(key)].model_dump(mode="json") if known else {}
            people.append({**kept, "name": row["name"], "portion_size": str(portion or 0)})
        self.updates = {"people": people}
        return {"rows": rows}


class GoalsStep(StepForm):
    step = Step.GOALS
    optional = True

    def initial(self):
        return {"goals": [str(g) for g in self.answers.goals or []]}

    def read(self, data):
        goals = [g for g in data.getlist("goals") if g in set(Goal)]
        self.updates = {"goals": goals}
        return {"goals": goals}

    def skipped(self):
        return {"goals": None}


class MealsStep(StepForm):
    step = Step.MEALS

    def initial(self):
        return {"meals": [str(m) for m in self.answers.meals], "snacks": str(self.answers.snacks)}

    def read(self, data):
        meals = [m for m in data.getlist("meals") if m in set(MealSlot)]
        snacks = data.get("snacks", "").strip()
        if not meals:
            self.errors["meals"] = "Pick at least one meal."
        if not snacks.isdigit() or int(snacks) > MAX_SNACKS:
            self.errors["snacks"] = f"Enter a whole number from 0 to {MAX_SNACKS}."
        self.updates = {"meals": meals, "snacks": int(snacks) if snacks.isdigit() else 0}
        return {"meals": meals, "snacks": snacks}


class ChipStep(StepForm):
    """A chip list with presets and an "Add your own" box. Pressing Add saves nothing."""

    field: str
    presets: list[str]

    def _read_names(self, data, name, new_name):
        names = data.getlist(name)
        new = data.get(new_name, "").strip()
        if data.get("action") == f"{ADD}-{name}":
            self.rerender = True
        return _merge_names([*names, new], self.presets)


class DietStep(ChipStep):
    step = Step.DIET
    presets = DIET_PRESETS

    def _view(self, entries):
        firm = {e["name"].casefold(): e["firm"] for e in entries}
        pairs = [(e["name"], e["custom"]) for e in entries]
        options = _options(self.presets, pairs, TONES["diet"])
        for option in options:
            option["firm"] = firm.get(option["name"].casefold(), True)
        return {"options": options}

    def initial(self):
        return self._view([e.model_dump() for e in self.answers.diet or []])

    def read(self, data):
        entries = [
            {"name": name, "custom": custom, "firm": data.get(f"strict-{name}", "must") != "prefer"}
            for name, custom in self._read_names(data, "diet", "diet_new")
        ]
        self.updates = {"diet": entries}
        return self._view(entries)


class AllergensStep(ChipStep):
    """Allergens for everyone and for each person. Nothing picked for a person means "same as
    everyone"; "No allergies" is an explicit none. Everyone needs an answer."""

    step = Step.ALLERGENS
    presets = ALLERGEN_PRESETS

    def is_valid(self):
        valid = super().is_valid()
        for target in self.values["targets"]:
            target["error"] = self.errors.get(f"allergens.{target['key']}", "")
        flagged = [t["key"] for t in self.values["targets"] if t["error"]]
        if flagged:
            self.values["active"] = flagged[0]
        return valid

    def _targets(self, people):
        return [("everyone", "Everyone")] + [(f"p{i}", p["name"]) for i, p in enumerate(people)]

    def _view(self, people, picks):
        targets = []
        for key, label in self._targets(people):
            entries = picks[key]
            targets.append(
                {
                    "key": key,
                    "label": label,
                    "none": entries == [],
                    "options": _options(self.presets, entries or []),
                }
            )
        return {"targets": targets, "active": "everyone"}

    def initial(self):
        people = [p.model_dump(mode="json") for p in self.answers.people]
        picks = {"everyone": self._pairs(self.answers.allergens)}
        for i, person in enumerate(self.answers.people):
            picks[f"p{i}"] = self._pairs(person.allergens)
        return self._view(people, picks)

    @staticmethod
    def _pairs(entries):
        return None if entries is None else [(e.name, e.custom) for e in entries]

    def read(self, data):
        people = [p.model_dump(mode="json") for p in self.answers.people]
        picks = {}
        for key, _label in self._targets(people):
            names = self._read_names(data, f"allergens-{key}", f"allergen_new-{key}")
            none = bool(data.get(f"none-{key}"))
            if none and names:
                self.errors[f"allergens.{key}"] = "Pick No allergies or choose allergens, not both."
            elif key == "everyone" and not none and not names:
                self.errors[f"allergens.{key}"] = "Pick what everyone avoids, or No allergies."
            picks[key] = [] if none and not names else (names or None)
        for i, person in enumerate(people):
            person["allergens"] = _exclusions(picks[f"p{i}"])
        self.updates = {"allergens": _exclusions(picks["everyone"]), "people": people}
        view = self._view(people, picks)
        view["active"] = data.get("target", "everyone")  # reopen the tab in use
        return view


def _exclusions(pairs):
    return None if pairs is None else [{"name": n, "custom": c} for n, c in pairs]


class DislikesStep(ChipStep):
    step = Step.DISLIKES
    presets = DISLIKE_PRESETS
    optional = True

    def _view(self, names):
        chosen = {n.casefold() for n in names}
        return {
            "chosen": names,
            "common": [p for p in self.presets if p.casefold() not in chosen],
        }

    def initial(self):
        return self._view(list(self.answers.dislikes or []))

    def read(self, data):
        names = [name for name, _ in self._read_names(data, "dislikes", "dislike_new")]
        self.updates = {"dislikes": names}
        return self._view(names)

    def skipped(self):
        return {"dislikes": None}


class CuisinesStep(ChipStep):
    step = Step.CUISINES
    presets = CUISINE_PRESETS
    optional = True

    def initial(self):
        names = self.answers.cuisines or []
        return {
            "options": _options(self.presets, _merge_names(names, self.presets), TONES["cuisines"]),
            "cuisine_notes": self.answers.cuisine_notes,
        }

    def read(self, data):
        pairs = self._read_names(data, "cuisines", "cuisine_new")
        notes = data.get("cuisine_notes", "").strip()
        if len(notes) > 500:
            self.errors["cuisine_notes"] = "Keep it under 500 characters."
        self.updates = {"cuisines": [n for n, _ in pairs], "cuisine_notes": notes}
        options = _options(self.presets, pairs, TONES["cuisines"])
        return {"options": options, "cuisine_notes": notes}

    def skipped(self):
        return {"cuisines": None, "cuisine_notes": ""}


class CookingStep(StepForm):
    """Equipment comes from the shared catalog list; pass it as `equipment`."""

    step = Step.COOKING

    def initial(self):
        a = self.answers
        return {
            "equipment": list(a.equipment or []),
            "cook_days": [str(d) for d in a.cook_days or []],
            "effort": str(a.effort or ""),
        }

    def read(self, data):
        known = {item.slug for item in self.extra.get("equipment", [])}
        equipment = [slug for slug in data.getlist("equipment") if slug in known]
        days = [d for d in data.getlist("cook_days") if d.isdigit() and int(d) < 7]
        effort = data.get("effort", "")
        if not days:
            self.errors["cook_days"] = "Pick at least one cook day."
        if effort not in set(Level):
            self.errors["effort"] = "Pick an effort level."
        self.updates = {
            "equipment": equipment,
            "cook_days": sorted({int(d) for d in days}),
            "effort": effort or None,
        }
        return {"equipment": equipment, "cook_days": days, "effort": effort}


class RepetitionStep(StepForm):
    step = Step.REPETITION

    def initial(self):
        a = self.answers
        return {"repeat_tolerance": str(a.repeat_tolerance or ""), "leftovers": bool(a.leftovers)}

    def read(self, data):
        tolerance = data.get("repeat_tolerance", "")
        leftovers = bool(data.get("leftovers"))
        if tolerance not in set(Level):
            self.errors["repeat_tolerance"] = "Pick how often a meal can repeat."
        self.updates = {"repeat_tolerance": tolerance or None, "leftovers": leftovers}
        return {"repeat_tolerance": tolerance, "leftovers": leftovers}


STEP_FORMS = {
    form.step: form
    for form in (
        HouseholdStep,
        PeopleStep,
        GoalsStep,
        MealsStep,
        DietStep,
        AllergensStep,
        DislikesStep,
        CuisinesStep,
        CookingStep,
        RepetitionStep,
    )
}


# --- Settings ------------------------------------------------------------------------------------
#
# Settings reuse the step forms above on the saved answers, so every rule matches onboarding.
# Onboarding's Cooking step is three Settings pages; each part keeps the other two as saved.


class CookingPart(CookingStep):
    """Checks only the part it owns, so a household that never answered the other two can still
    save this one (#233). Only the owned answer is saved."""

    owns: tuple[str, ...] = ()

    def read(self, data):
        current = self.initial()
        merged = data.copy()
        for key in ("equipment", "cook_days", "effort"):
            if key not in self.owns:
                value = current[key]
                merged.setlist(key, value if isinstance(value, list) else [value])
        values = super().read(merged)
        self.errors = {key: error for key, error in self.errors.items() if key in self.owns}
        return values


class EquipmentPart(CookingPart):
    owns = ("equipment",)


class CookDaysPart(CookingPart):
    owns = ("cook_days",)


class EffortPart(CookingPart):
    owns = ("effort",)


class PersonForm(StepForm):
    """One eater's name, portion, and food rules, on their own Settings page.

    `index` is the person's place in `answers.people`, or None to add a person. Their rules add
    to the household's and never remove one. Nothing picked for allergens means "same as
    everyone"; "None known" is an explicit none.
    """

    step = Step.PEOPLE

    def __init__(self, answers, data=None, *, index=None, **extra):
        self.index = index
        super().__init__(answers, data, **extra)

    def _person(self):
        if self.index is None:
            return {"name": "", "portion_size": "1", "diet": None, "allergens": None}
        return self.answers.people[self.index].model_dump(mode="json")

    def _view(self, name, portion, diet, allergens, none, dislikes):
        amount = parse_amount(portion)
        return {
            "name": name,
            "portion": portion,
            "label": serving_label(amount) if amount and amount > 0 else "",
            "diet": diet,
            "allergens": [n for n, _ in allergens],
            "none": none,
            "dislikes": dislikes,
        }

    def initial(self):
        person = self._person()
        allergens = person["allergens"]
        return self._view(
            person["name"],
            format_amount(person["portion_size"]),
            person.get("diet") or [],
            [(e["name"], e["custom"]) for e in allergens or []],
            allergens == [],
            person.get("dislikes") or [],
        )

    def read(self, data):
        action = data.get("action", "")
        if action.startswith(f"{ADD}-"):
            self.rerender = True
        name = data.get("name", "").strip()
        text = data.get("portion", "").strip()
        portion = parse_amount(text)
        if not name:
            self.errors["name"] = "Enter a name."
        if portion is None or not 0 < portion <= 5:
            self.errors["portion_size"] = "Use a portion from ¼ to 5."
        names = _merge_names([*data.getlist("diet"), data.get("diet_new", "")], DIET_PRESETS)
        diet = [
            {"name": n, "custom": c, "firm": data.get(f"strict-{n}", "must") != "prefer"}
            for n, c in names
        ]
        allergens = _merge_names(
            [*data.getlist("allergens"), data.get("allergen_new", "")], ALLERGEN_PRESETS
        )
        none = bool(data.get("none"))
        if none and allergens:
            self.errors["allergens"] = "Pick None known or choose allergens, not both."
        dislikes = [
            n for n, _ in _merge_names([*data.getlist("dislikes"), data.get("dislike_new", "")], [])
        ]
        person = {
            **self._person(),
            "name": name,
            "portion_size": str(portion or 0),
            "diet": diet or None,
            "allergens": [] if none and not allergens else _exclusions(allergens or None),
            "dislikes": dislikes or None,
        }
        people = [p.model_dump(mode="json") for p in self.answers.people]
        if self.index is None:
            people.append(person)
        else:
            people[self.index] = person
        self.updates = {"people": people}
        return self._view(name, text, diet, allergens, none, dislikes)

    def _merge(self, updates):
        valid = super()._merge(updates)
        position = len(self.answers.people) if self.index is None else self.index
        for key in list(self.errors):
            if key.startswith(f"people.{position}."):
                self.errors.setdefault(key.rsplit(".", 1)[1], self.errors.pop(key))
            elif key == f"allergens.p{position}":
                self.errors.setdefault("allergens", self.errors.pop(key))
            elif key == "people":
                self.errors["name"] = f"A household can have up to {MAX_PEOPLE} people."
        return valid


class EmailChangeForm(forms.Form):
    """A new email and the current password. The change waits for the link in the new inbox."""

    email = forms.EmailField(label="New email", max_length=254)
    password = forms.CharField(label="Current password", strip=False, widget=forms.PasswordInput)

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if email == self.user.email.lower():
            raise forms.ValidationError("That's already your email.")
        return email

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError("That isn't your current password.")
        return password
