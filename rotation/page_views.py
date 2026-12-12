"""The Rotation page (#45): rows and their weeks, the switch, Add a plan, row menu, Past weeks,
and reviewing a Callie row's draft (docs/schedules.md).

Every edit goes through `rotation.services`. Pages call `sync_callie_weeks` before showing
results, so a failed or ended draft shows right away.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch, prefetch_related_objects
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.decorators.vary import vary_on_headers

from accounts.scoping import get_for_household_or_404, get_household
from ai.drafts import DraftNotReady, discard_draft, save_draft
from ai.models import GenerationRun, RunState
from catalog.services import recipes as recipe_service
from planning.models import ChangeSource, MealSlot, PlanTemplate, TemplateMeal
from planning.services.edits import Actor, EditError
from planning.templatetags.plans import date_range
from planning.views import ROTATION_ADDED, ROTATION_RESTORE, ROTATION_UNDO
from planning.views_generate import _preview
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services import edits
from rotation.services.callie import approve_rotation_draft, can_retry, sync_callie_weeks
from rotation.services.weeks import household_today, row_weeks, week_end, week_start

CALLIE_NAME = "New plan from Callie"
MOVE_FAILED = "Couldn't move that plan. Try again."
REMOVED_KEY = "rotation_removed"  # session: the last few removed rows, for their Undo toasts
REMOVED_KEPT = 5


def _actor(request):
    return Actor(request.user, ChangeSource.MANUAL)


def _page(title, **context):
    return {"nav_section": "rotation", "page_title": title, **context}


def _rotation(household):
    """The household's rotation for an edit; 404 before anything was ever added."""
    return get_for_household_or_404(Rotation, household)


def _next(request, default):
    url = request.POST.get("next") or ""
    if url and url_has_allowed_host_and_scheme(url, {request.get_host()}, request.is_secure()):
        return url
    return default


@dataclass(frozen=True)
class Week:
    start: datetime.date

    @property
    def end(self):
        return week_end(self.start)

    def __str__(self):
        return date_range(self)


@dataclass
class Row:
    """One row of the Rotation page or Past weeks."""

    entry: RotationEntry | None
    week: Week | None
    run: RotationRun | None
    status: str = ""
    dim: bool = False
    failed: bool = False
    can_retry: bool = False
    can_skip: bool = False
    can_unskip: bool = False
    on_planner: bool = False
    review_url: str = ""
    open_url: str = ""

    @property
    def is_callie(self):
        return self.entry is not None and self.entry.is_callie

    @property
    def name(self):
        if self.entry is None:
            plan = self.run.meal_plan if self.run else None
            return plan.name if plan else "Removed plan"
        return CALLIE_NAME if self.entry.is_callie else self.entry.template.name

    @property
    def version(self):
        """The recipe whose picture stands for the row's plan."""
        template = self.entry.template if self.entry and not self.entry.is_callie else None
        if template is None:
            return None
        meals = template.meals.all()
        return meals[0].recipe_version if meals else None


def _meals(lookup):
    """Prefetch a plan's meals in day order with their recipes, for the row's picture."""
    meals = TemplateMeal.objects.select_related("recipe_version__recipe")
    return Prefetch(lookup, queryset=meals.order_by("day", "slot", "slot_index"))


def _open_url(entry, run):
    if entry.is_callie:
        ai_run = run.generation_run if run else None
        if ai_run and ai_run.state == RunState.READY and run.result == RunResult.DRAFT_WAITING:
            return reverse("rotation:review", args=[run.pk])
        return ""
    template = entry.template
    if template.is_hidden:
        meals = template.meals.all()
        return reverse("catalog:recipe", args=[meals[0].recipe_version.recipe_id]) if meals else ""
    return reverse("planning:plan", args=[template.pk])


def _row(row_week, rotation, today) -> Row:
    entry, run = row_week.entry, row_week.run
    start = row_week.week_start
    row = Row(entry=entry, week=Week(start) if start else None, run=run)
    row.open_url = _open_url(entry, run)
    if start is None:
        return row
    this_week = week_start(today)
    result = run.result if run else ""
    if result == RunResult.SKIPPED:
        row.status, row.dim = "Skipped", True
        row.can_unskip = edits.can_unskip(run, today)
    elif result == RunResult.FAILED:
        row.status, row.failed = "Couldn't make this week's plan", True
        row.can_retry = can_retry(run, today)
    elif result == RunResult.DRAFT_WAITING and run.generation_run and run.generation_run.is_active:
        row.status = "Callie is drafting it"
    elif result == RunResult.DRAFT_WAITING:
        row.status = "Draft waiting"
        row.review_url = row.open_url
    elif result == RunResult.NOT_APPROVED:
        row.status, row.dim = "Not approved", True
        row.can_retry = can_retry(run, today)
    elif result == RunResult.PLACED:
        row.status = "This week" if start == this_week else "On your planner"
        row.on_planner = edits.on_planner(run)
    elif start == this_week:
        row.status = "This week"
    elif entry.is_callie:
        row.status = "Callie drafts it a week ahead"
    row.can_skip = (
        rotation.started_on is not None
        and result != RunResult.SKIPPED
        and (start > today or row.on_planner)  # so Don't skip can undo it
    )
    return row


def _rows(rotation, today):
    weeks = row_weeks(rotation, today)
    prefetch_related_objects([w.entry for w in weeks], "template", _meals("template__meals"))
    prefetch_related_objects([w.run for w in weeks if w.run], "generation_run", "meal_plan")
    return [_row(week, rotation, today) for week in weeks]


def _picker_plans(household):
    """Saved plans that can join: not drafts, archived, or hidden. Favorites first."""
    rows = PlanTemplate.objects.filter(
        household=household, is_hidden=False, is_draft=False, is_archived=False
    )
    return list(rows.order_by("-is_favorite", "name", "id").prefetch_related(_meals("meals")))


def _list_context(household):
    rotation = Rotation.objects.filter(household=household).first()
    rows = []
    if rotation is not None:
        today = household_today(household)
        sync_callie_weeks(rotation, today)
        rows = _rows(rotation, today)
    return {
        "rotation": rotation,
        "rows": rows,
        "is_on": bool(rows) and rotation.is_on,
        "first_name": rows[0].name if rows else "",
    }


@vary_on_headers("HX-Request")
@login_required
def rotation_page(request):
    household = get_household(request)
    context = _list_context(household)
    if request.htmx:
        return render(request, "rotation/_list.html", context)
    context["plans"] = _picker_plans(household)
    return render(request, "rotation/page.html", _page("Rotation", **context))


@login_required
@require_POST
def switch(request):
    household = get_household(request)
    rotation = _rotation(household)
    try:
        if request.POST.get("on") == "1":
            placed = edits.turn_on(rotation)
            if placed.error:
                messages.error(request, placed.error)
        else:
            edits.turn_off(rotation)
    except EditError as error:
        messages.error(request, str(error))
    return redirect("rotation:rotation")


def _callie_request(household, prompt):
    meals = [slot for slot in MealSlot.values if slot in (household.meals or [])]
    if household.snacks and MealSlot.SNACK not in meals:
        meals.append(MealSlot.SNACK)
    return {"prompt": prompt, "days": 7, "meals": meals or [MealSlot.DINNER.value]}


@login_required
@require_POST
def add(request):
    """Add one row: a saved plan (`template`), a recipe (`recipe`), a preview's draft saved first
    (`run`), or a Callie request (`prompt`). From the Rotation page (`here`) the toast reads
    "Added for <week> · Undo"; elsewhere "Added to your rotation · <week> · View · Undo"."""
    household = get_household(request)
    post = request.POST
    here = post.get("here") == "1"
    fallback = reverse("rotation:rotation")
    try:
        if post.get("template"):
            rows = PlanTemplate.objects.filter(is_hidden=False)
            template = get_for_household_or_404(rows, household, pk=post["template"])
            added = edits.add_to_rotation(household, template=template)
        elif post.get("recipe"):
            recipe, _version = recipe_service.get_recipe(household, post["recipe"])
            added = edits.add_to_rotation(household, recipe=recipe)
        elif post.get("run"):
            run = get_for_household_or_404(GenerationRun, household, pk=post["run"])
            template = save_draft(run, _actor(request))
            fallback = reverse("planning:plan", args=[template.pk])
            added = edits.add_to_rotation(household, template=template)
        elif "prompt" in post:
            added = edits.add_to_rotation(
                household, callie_request=_callie_request(household, post["prompt"])
            )
        else:
            raise Http404
    except (EditError, DraftNotReady) as error:
        messages.error(request, str(error))
        return redirect(_next(request, fallback))
    except PlanTemplate.DoesNotExist, GenerationRun.DoesNotExist:
        raise Http404 from None
    week = str(Week(added.week_start)) if added.week_start else ""
    if here:
        text = f"Added for {week}" if week else "Added"
        messages.success(request, text, extra_tags=f"action-{ROTATION_UNDO}-{added.entry.pk}")
        return redirect("rotation:rotation")
    text = f"Added to your rotation · {week}" if week else "Added to your rotation"
    messages.success(request, text, extra_tags=f"action-{ROTATION_ADDED}-{added.entry.pk}")
    return redirect(_next(request, fallback) if not post.get("run") else fallback)


def _entry(household, pk):
    return get_for_household_or_404(
        RotationEntry.objects.select_related("rotation"),
        household,
        via="rotation__household",
        pk=pk,
    )


@login_required
@require_POST
def remove(request, pk):
    """Remove from rotation, and Undo on an Add toast. Undo on a row that's already gone (a
    second tap) does nothing and says so. Remove from the row menu shows a toast whose Undo puts
    the row back (`restore`)."""
    household = get_household(request)
    undo = request.POST.get("undo") == "1"
    try:
        removed = edits.remove_entry(_entry(household, pk))
    except Http404, RotationEntry.DoesNotExist:
        if not undo:
            raise Http404 from None
        messages.info(request, "Already removed from your rotation")
    else:
        if undo:
            messages.success(request, "Removed from your rotation")
        else:
            kept = request.session.get(REMOVED_KEY, {})
            kept = dict(list(kept.items())[-(REMOVED_KEPT - 1) :])
            kept[str(removed.entry_id)] = removed.to_dict()
            request.session[REMOVED_KEY] = kept
            tag = f"action-{ROTATION_RESTORE}-{removed.entry_id}"
            messages.success(request, "Removed from your rotation", extra_tags=tag)
    return redirect(_next(request, reverse("rotation:rotation")))


@login_required
@require_POST
def restore(request, pk):
    """Undo on a Remove from rotation toast: the row goes back where it was."""
    household = get_household(request)
    kept = request.session.get(REMOVED_KEY, {})
    data = kept.get(str(pk))
    if data is None:
        if RotationEntry.objects.filter(pk=pk, rotation__household=household).exists():
            messages.info(request, "Already back in your rotation")
        else:
            messages.error(request, "This can't be undone anymore.")
        return redirect("rotation:rotation")
    try:
        edits.restore_entry(_rotation(household), edits.Removed.from_dict(data))
    except EditError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Back in your rotation")
    kept.pop(str(pk), None)
    request.session[REMOVED_KEY] = kept
    return redirect("rotation:rotation")


@vary_on_headers("HX-Request")
@login_required
@require_POST
def move(request, pk):
    """Drag a row to `position` (0 is first). htmx gets the list back, so the weeks update. A
    move that fails answers 400 to htmx; rotation.js puts the row back and shows the error."""
    household = get_household(request)
    entry = _entry(household, pk)
    try:
        edits.move_entry(entry, int(request.POST.get("position", "")))
    except ValueError, RotationEntry.DoesNotExist:  # EditError is a ValueError
        if request.htmx:
            return HttpResponse(MOVE_FAILED, status=400)
        messages.error(request, MOVE_FAILED)
        return redirect("rotation:rotation")
    if request.htmx:
        return render(request, "rotation/_list.html", _list_context(household))
    return redirect("rotation:rotation")


def _week(value):
    try:
        return datetime.date.fromisoformat(value)
    except TypeError, ValueError:
        raise Http404 from None


@login_required
@require_POST
def skip(request, week):
    household = get_household(request)
    start = _week(week)
    try:
        edits.skip_week(
            _rotation(household),
            start,
            confirm=request.POST.get("confirm") == "1",
            actor=_actor(request),
        )
    except edits.OnPlanner as asked:
        messages.error(request, f"Skip {Week(start)}? {asked}")
    except EditError as error:
        messages.error(request, str(error))
    return redirect("rotation:rotation")


@login_required
@require_POST
def unskip(request, week):
    household = get_household(request)
    try:
        edits.unskip_week(_rotation(household), _week(week), actor=_actor(request))
    except EditError as error:
        messages.error(request, str(error))
    return redirect("rotation:rotation")


@login_required
@require_POST
def retry(request, week):
    household = get_household(request)
    try:
        edits.retry_week(_rotation(household), _week(week))
    except EditError as error:
        messages.error(request, str(error))
    return redirect(_next(request, reverse("rotation:rotation")))


def _waiting_run(household, pk):
    run = get_for_household_or_404(
        RotationRun.objects.select_related("generation_run", "rotation"),
        household,
        via="rotation__household",
        pk=pk,
    )
    sync_callie_weeks(run.rotation)
    run.refresh_from_db()
    return run


@login_required
def review(request, pk):
    """A Callie week's draft, previewed like any AI draft, with Approve and Discard."""
    household = get_household(request)
    run = _waiting_run(household, pk)
    ai_run = run.generation_run
    if run.result != RunResult.DRAFT_WAITING or ai_run is None or ai_run.state != RunState.READY:
        messages.error(request, "This week has no draft waiting.")
        return redirect("rotation:rotation")
    try:
        return _preview(
            request,
            household,
            ai_run,
            start=run.week_start,
            review={
                "save_url": reverse("rotation:approve", args=[run.pk]),
                "discard_url": reverse("rotation:discard", args=[run.pk]),
            },
        )
    except DraftNotReady:
        messages.error(request, "This week has no draft waiting.")
        return redirect("rotation:rotation")


@login_required
@require_POST
def approve(request, pk):
    household = get_household(request)
    run = _waiting_run(household, pk)
    try:
        plan = approve_rotation_draft(run, _actor(request))
    except (EditError, DraftNotReady) as error:
        messages.error(request, str(error))
        return redirect("rotation:rotation")
    except RotationRun.DoesNotExist:
        raise Http404 from None
    messages.success(request, f"Placed on {Week(run.week_start)}")
    return redirect("planning:dated_plan", pk=plan.pk)


@login_required
@require_POST
def discard(request, pk):
    household = get_household(request)
    run = _waiting_run(household, pk)
    ai_run = run.generation_run
    if ai_run is not None and ai_run.state == RunState.READY:
        try:
            discard_draft(ai_run, _actor(request))
        except DraftNotReady as error:
            messages.error(request, str(error))
            return redirect("rotation:rotation")
        sync_callie_weeks(run.rotation)
        messages.success(request, "Draft discarded")
    return redirect("rotation:rotation")


@login_required
def past(request):
    """Earlier weeks and their results, newest first."""
    household = get_household(request)
    rotation = Rotation.objects.filter(household=household).first()
    if rotation is None:
        return render(request, "rotation/past.html", _page("Past weeks", rows=[]))
    today = household_today(household)
    sync_callie_weeks(rotation, today)
    runs = (
        rotation.runs.filter(week_start__lt=week_start(today))
        .select_related("entry__template", "meal_plan")
        .prefetch_related(_meals("entry__template__meals"))
        .order_by("-week_start")
    )
    rows = []
    for run in runs:
        label = run.get_result_display() or "No result"
        dim = run.result in (RunResult.SKIPPED, RunResult.NOT_APPROVED)
        rows.append(Row(entry=run.entry, week=Week(run.week_start), run=run, status=label, dim=dim))
    return render(request, "rotation/past.html", _page("Past weeks", rows=rows))
