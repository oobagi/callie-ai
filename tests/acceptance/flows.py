"""Shared browser steps for the acceptance scenarios. Selectors use roles, labels, and visible
text, so they track the design's words rather than its CSS."""

import re
from dataclasses import dataclass, field

from playwright.sync_api import expect

from .conftest import PASSWORD, new_email


@dataclass
class Person:
    name: str
    portion: str = "1"
    allergens: list[str] = field(default_factory=list)


@dataclass
class Household:
    """Onboarding answers. Defaults are the quickest valid path."""

    name: str = "Acceptance home"
    units: str = "Metric"  # or "US (cups, oz, lb)"
    people: list[Person] = field(default_factory=lambda: [Person("Alex")])
    goals: list[str] = field(default_factory=list)
    snacks: int = 0
    allergens: list[str] = field(default_factory=list)  # everyone's; empty means No allergies
    dislikes: list[str] = field(default_factory=list)
    equipment: list[str] = field(default_factory=lambda: ["Oven", "Stovetop"])
    cook_days: list[str] = field(default_factory=lambda: ["Sun"])
    effort: str = "Medium"
    repeat: str = ""  # first choice when empty


@dataclass
class Account:
    email: str
    password: str
    name: str


def pick(page, text):
    """Turn on a chip, selection row, tile, or day: a checkbox or radio inside its label."""
    box = page.get_by_label(text, exact=True)
    if not box.is_checked():
        box.locator("xpath=ancestor::label[1]").click()
    expect(box).to_be_checked()


def press_continue(page):
    page.get_by_role("button", name="Continue", exact=True).click()


def household_step(page, home: Household):
    expect(page.get_by_label("Household name")).to_be_visible()
    page.get_by_label("Household name").fill(home.name)
    page.locator("label").filter(has_text=home.units).click()
    press_continue(page)


def people_step(page, home: Household):
    for i, person in enumerate(home.people):
        if i > 0:
            page.get_by_role("button", name="Add a person").click()
        label = "Your name" if i == 0 else f"Person {i + 1} name"
        page.get_by_label(label, exact=True).fill(person.name)
        page.locator(f"input[name='portion-{i}']").fill(person.portion)
    press_continue(page)


def goals_step(page, home: Household):
    expect(page.get_by_role("group", name="Planning goals")).to_be_visible()
    for goal in home.goals:
        pick(page, goal)
    if home.goals:
        press_continue(page)
    else:
        page.get_by_role("button", name="Skip for now").click()


def meals_step(page, home: Household):
    expect(page.get_by_role("group", name="Meals")).to_be_visible()
    page.get_by_label("Snacks per day").fill(str(home.snacks))
    press_continue(page)


def diet_step(page, home: Household):
    expect(page).to_have_url(re.compile(r"/onboarding/diet/"))
    skip = page.get_by_role("button", name="Skip for now")
    if skip.count():
        skip.click()
    else:
        press_continue(page)


def allergens_step(page, home: Household):
    expect(page).to_have_url(re.compile(r"/onboarding/allergens/"))
    panel = page.get_by_role("group", name="Everyone")
    if home.allergens:
        for name in home.allergens:
            pick(panel, name)
    else:
        pick(panel, "No allergies")
    for person in home.people:
        if person.allergens:
            page.locator("label").filter(has_text=person.name).first.click()
            own = page.get_by_role("group", name=f"Only {person.name}")
            for name in person.allergens:
                pick(own, name)
    press_continue(page)


def dislikes_step(page, home: Household):
    expect(page).to_have_url(re.compile(r"/onboarding/dislikes/"))
    for name in home.dislikes:
        page.get_by_label("Foods you'd rather skip", exact=True).fill(name)
        page.get_by_role("button", name="Add food").click()
        expect(page.get_by_label(f"Keep {name} on the list")).to_be_checked()
    if home.dislikes:
        press_continue(page)
    else:
        page.get_by_role("button", name="Skip for now").click()


def cuisines_step(page, home: Household):
    expect(page).to_have_url(re.compile(r"/onboarding/cuisines/"))
    page.get_by_role("button", name="Skip for now").click()


def cooking_step(page, home: Household):
    expect(page.get_by_text("Equipment you have")).to_be_visible()
    for item in home.equipment:
        pick(page, item)
    for day in home.cook_days:
        pick(page, day)
    page.locator("label").filter(has_text=re.compile(rf"^\s*{home.effort}\s*$")).click()
    press_continue(page)


def repetition_step(page, home: Household):
    group = page.get_by_role("radiogroup", name="How often a meal can repeat")
    expect(group).to_be_visible()
    if home.repeat:
        pick(page, home.repeat)
    else:
        group.locator("label").first.click()
    press_continue(page)


STEPS = [
    household_step,
    people_step,
    goals_step,
    meals_step,
    diet_step,
    allergens_step,
    dislikes_step,
    cuisines_step,
    cooking_step,
    repetition_step,
]


def start_onboarding(page):
    page.goto("/join/")
    expect(page).to_have_url(re.compile(r"/onboarding/$"))
    page.get_by_role("link", name="Continue").click()


def finish_onboarding(page, home: Household, steps=STEPS) -> None:
    for step in steps:
        step(page, home)
    expect(page.get_by_role("button", name="Looks good")).to_be_visible()
    page.get_by_role("button", name="Looks good").click()


def create_account(page, home: Household | None = None) -> Account:
    """Onboard a new household and create its account; ends on the "You're all set" page."""
    home = home or Household()
    start_onboarding(page)
    finish_onboarding(page, home)
    account = Account(email=new_email(), password=PASSWORD, name=home.people[0].name)
    fill_join(page, account)
    return account


def fill_join(page, account: Account):
    expect(page.get_by_role("button", name="Create account")).to_be_visible()
    page.get_by_label("Your name").fill(account.name)
    page.get_by_label("Email").fill(account.email)
    page.get_by_label("Password", exact=True).fill(account.password)
    page.get_by_role("button", name="Create account").click()
    expect(page).to_have_url(re.compile(r"/onboarding/done/"))


def log_in(page, account: Account, password: str | None = None):
    page.goto("/login/")
    page.get_by_label("Email").fill(account.email)
    page.get_by_label("Password", exact=True).fill(password or account.password)
    page.get_by_role("button", name="Log in").click()
    expect(page).to_have_url(re.compile(r"/planner/"))


def log_out(page):
    page.goto("/logout/")
    page.get_by_role("button", name="Log out").click()
    expect(page).to_have_url(re.compile(r"/$"))


# --- Plans (generation #163, placement #164) ----------------------------------------------------

GENERATION_TIMEOUT = 240_000  # a real model on the live site takes a while


def generate_plan(site, page, prompt: str = "", snacks: bool = False, save: bool = True) -> str:
    """New plan -> Generate -> wait for the preview -> Save. Returns the saved plan's URL
    (or the preview's, with save=False)."""
    page.goto("/generate/")
    if prompt:
        page.get_by_label("Notes for this plan (optional)").fill(prompt)
    if snacks:
        page.get_by_role("button", name=re.compile(r"^Meals")).click()
        dialog = page.get_by_role("dialog", name="Meals")
        dialog.get_by_label("Snacks").check()
        dialog.get_by_role("button", name="Done").click()
    page.get_by_role("button", name="Generate plan").click()
    expect(page).to_have_url(re.compile(r"/generate/\d+/"))
    site.run_worker()
    save_button = page.get_by_role("button", name="Save", exact=True).first
    expect(save_button).to_be_visible(timeout=GENERATION_TIMEOUT)
    if not save:
        return page.url
    save_button.click()
    expect(page).to_have_url(re.compile(r"/plans/\d+/$"))
    return page.url


def plan_id(url: str) -> int:
    return int(re.search(r"/plans/(?:dated/)?(\d+)/", url).group(1))


def place_plan(page, plan_url: str, start, choice: str = "") -> None:
    """Place a saved plan starting on `start`. `choice` answers every clash ("Keep existing",
    "Replace", "Keep both")."""
    page.goto(f"{plan_url}place/?start={start:%Y-%m-%d}")
    _choose_and_place(page, choice)


def recipe_pk(page, title: str) -> int:
    page.goto(f"/recipes/?q={title}")
    page.get_by_role("link", name=title).first.click()
    return int(re.search(r"/recipes/(\d+)/", page.url).group(1))


def place_recipe(page, pk: int, day, slot: str = "dinner", choice: str = "") -> None:
    page.goto(f"/planner/place/?tab=recipe&recipe={pk}&date={day:%Y-%m-%d}&slot={slot}")
    _choose_and_place(page, choice)


def _choose_and_place(page, choice: str):
    if choice:
        options = page.locator("label").filter(has_text=re.compile(rf"^\s*{choice}\s*$"))
        expect(options.first).to_be_visible()
        for i in range(options.count()):
            options.nth(i).click()
    page.get_by_role("button", name="Place", exact=True).last.click()
    expect(page).not_to_have_url(re.compile(r"/place/"))


def planner_day(page, day):
    """The planner's day view for `day`; returns the main region."""
    page.goto(f"/planner/?date={day:%Y-%m-%d}")
    return page.get_by_role("main")


def pick_cell(page, day, slot: str = ""):
    """Click a placement grid cell by its spoken name: "Monday, December 14, Dinner: ..."."""
    name = f"{day:%A}, {day:%B} {day.day},"
    if slot:
        name += f" {slot}:"
    for _ in range(6):
        cell = page.get_by_role("link", name=re.compile("^" + re.escape(name)))
        if cell.count():
            cell.first.click()
            return
        page.get_by_role("link", name=re.compile(r"Next week", re.I)).first.click()
    raise AssertionError(f"No placement cell for {name}")


def next_monday(weeks_ahead: int = 1):
    import datetime

    today = datetime.date.today()
    return today + datetime.timedelta(days=(7 - today.weekday()) + 7 * (weeks_ahead - 1))


def csrf_post(page, path: str, data: dict | None = None) -> int:
    """POST from this browser with its own CSRF token, the way a crafted form would. Returns the
    HTTP status."""
    return page.evaluate(
        """async ([path, data]) => {
            const token = (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || "";
            const body = new URLSearchParams(data);
            const r = await fetch(path, {method: "POST", body, headers: {"X-CSRFToken": token},
                                         redirect: "manual"});
            return r.status;
        }""",
        [path, data or {}],
    )


# --- Seeded plans -------------------------------------------------------------------------------

RICE_PROMPT = "Rice bowls all week: one pot of rice for several dinners."
SAMPLE_RICE = "White rice"


def plan_account(site, page, home: Household | None = None) -> tuple[Account, str]:
    """An account that owns a saved plan. Returns (account, saved plan URL).

    Locally this loads the `sample_plan` fixture (docs/data.md#components: one Sunday rice batch
    feeds a chicken bowl and a tofu bowl; Jo 1, Max 1½, Lily ½) and gives its owner a throwaway
    login. Hosted it onboards and generates, so tests that use it are marked `costly`."""
    if site.hosted:
        account = create_account(page, home)
        return account, generate_plan(site, page, prompt=RICE_PROMPT)
    from allauth.account.models import EmailAddress

    from planning.models import MealPlan
    from tests.helpers import sample_plan

    sample = sample_plan()
    MealPlan.objects.filter(pk=sample.plan.pk).delete()  # place it fresh through the UI
    user = sample.household.owner
    account = Account(email=new_email(), password=PASSWORD, name="Jo")
    user.email = account.email
    user.set_password(account.password)
    user.save()
    EmailAddress.objects.filter(user=user).delete()
    EmailAddress.objects.create(user=user, email=account.email, primary=True, verified=True)
    log_in(page, account)
    return account, f"/plans/{sample.template.pk}/"


def next_sunday(weeks_ahead: int = 1):
    import datetime

    today = datetime.date.today()
    return (
        today
        + datetime.timedelta(days=(6 - today.weekday()) % 7 or 7)
        + datetime.timedelta(weeks=weeks_ahead - 1)
    )


def meal(main, title):
    """A meal on the planner's day view. The week strip's links carry the slot in front, so the
    exact title only matches the day's own list."""
    return main.get_by_role("link", name=title, exact=True)


def open_prep(page, day):
    page.goto(f"/prep/?date={day:%Y-%m-%d}")
    return page.get_by_role("region", name="Steps")


def open_shopping(page, day=None):
    page.goto(f"/shopping/?week={day:%Y-%m-%d}" if day else "/shopping/")
    return page.get_by_role("main")


# Raw rice on the list: "White rice" in the sample plan; any "... rice" but rice vinegar hosted.
RICE_LINE = re.compile(r"^Edit amount for (?!Rice vinegar)[^,]*\brice\b[^,]*, ", re.I)
RICE_BOX = re.compile(r"^(?!Rice vinegar)[^,]*\brice\b", re.I)


def ask_callie(page, text):
    """Open Callie with Ctrl+K, wait for its thread to load, and send `text`."""
    page.keyboard.press("ControlOrMeta+k")
    panel = page.locator("#callie")
    expect(panel).to_be_visible()
    # The thread loads on first open and replaces #callie-turns; a turn sent before that is
    # swapped away. Loaded means old turns or the empty-state hello are there.
    expect(panel.locator("#callie-turns > *").first).to_be_attached()
    box = panel.get_by_role("textbox", name="Message Callie")
    expect(box).to_be_focused()
    box.fill(text)
    box.press("Enter")
    expect(panel.get_by_text(text).last).to_be_visible()
    return panel


def assert_replaced(before: list[str], after: list[str], new: str) -> None:
    """Replace swapped exactly one of the day's meals for `new`. The sample plan has only a
    dinner that day; a generated plan also has breakfast and lunch, which stay."""
    assert len(after) == len(before) and new in after, (before, after)
    gone = list(before)
    for title in after:
        if title in gone:
            gone.remove(title)
    assert len(gone) == 1, (before, after)


def day_meals(page, day) -> list[str]:
    """Meal titles on the planner's day view for `day`, in order."""
    page.goto(f"/planner/?date={day:%Y-%m-%d}")
    add = page.get_by_role("link", name="Add a meal")
    meals = page.get_by_role("main").get_by_role("list").filter(has=add)
    if not meals.count():
        return []
    names = [name.strip() for name in meals.first.get_by_role("link").all_inner_texts()]
    return [name for name in names if name and name != "Add a meal"]
