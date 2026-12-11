from django.urls import path
from django.views.generic import RedirectView

from . import nutrition_views, prep_views, views, views_generate, views_place, views_plan
from .views_plan import DATED, SAVED

app_name = "planning"

urlpatterns = [
    path("planner/", views.PlannerView.as_view(), name="planner"),
    path("planner/calendar/", views.CalendarView.as_view(), name="calendar"),
    path("planner/saved/", views.saved_plans, name="saved_plans"),
    path("planner/place/", views_place.place, name="place"),
    path("planner/meals/<int:pk>/clash/", views_place.resolve_clash, name="meal_clash"),
    path("planner/meals/<int:pk>/cook-day/", views_place.add_cook_day, name="meal_cook_day"),
    path("planner/meals/<int:pk>/remove/", views_place.remove_meal, name="meal_remove"),
    path("plans/dated/<int:pk>/restore/", views_place.restore_plan, name="restore_plan"),
    path("generate/", views_generate.new_plan, name="generate"),
    path("generate/<int:run_id>/", views_generate.run_page, name="generate_run"),
    path("generate/<int:run_id>/status/", views_generate.run_status, name="generate_status"),
    path("generate/<int:run_id>/cancel/", views_generate.run_cancel, name="generate_cancel"),
    path("generate/<int:run_id>/retry/", views_generate.run_retry, name="generate_retry"),
    path("generate/<int:run_id>/save/", views_generate.run_save, name="generate_save"),
    path("generate/<int:run_id>/discard/", views_generate.run_discard, name="generate_discard"),
    path("plans/new/", RedirectView.as_view(pattern_name="planning:generate"), name="plan_new"),
    path("plans/<int:pk>/", views_plan.saved_plan, name="plan"),
    path("plans/dated/<int:pk>/unplace/", views_place.unplace, name="unplace"),
    path("plans/<int:pk>/place/", views_place.plan_place, name="plan_place"),
    path("plans/<int:pk>/favorite/", views.plan_favorite, name="plan_favorite"),
    path("plans/<int:pk>/duplicate/", views.plan_duplicate, name="plan_duplicate"),
    path("plans/<int:pk>/archive/", views.plan_archive, name="plan_archive"),
    path("plans/<int:pk>/unarchive/", views.plan_unarchive, name="plan_unarchive"),
    path("plans/<int:pk>/rename/", views.plan_rename, name="plan_rename"),
    # The plan page's edits (#37): the same routes for a saved plan or draft and a dated plan.
    path("plans/<int:pk>/undo/", views_plan.plan_undo, {"kind": SAVED}, name="plan_undo"),
    path(
        "plans/<int:pk>/undo/<int:change>/",
        views_plan.plan_undo_to,
        {"kind": SAVED},
        name="plan_undo_to",
    ),
    path(
        "plans/<int:pk>/meals/<int:meal>/<slug:action>/",
        views_plan.meal_edit,
        {"kind": SAVED},
        name="plan_meal",
    ),
    path("plans/<int:pk>/cook-day/", views_plan.cook_day, {"kind": SAVED}, name="plan_cook_day"),
    path("plans/dated/<int:pk>/", views_plan.dated_plan, name="dated_plan"),
    path(
        "plans/dated/<int:pk>/undo/",
        views_plan.plan_undo,
        {"kind": DATED},
        name="dated_plan_undo",
    ),
    path(
        "plans/dated/<int:pk>/undo/<int:change>/",
        views_plan.plan_undo_to,
        {"kind": DATED},
        name="dated_plan_undo_to",
    ),
    path(
        "plans/dated/<int:pk>/meals/<int:meal>/<slug:action>/",
        views_plan.meal_edit,
        {"kind": DATED},
        name="dated_plan_meal",
    ),
    path(
        "plans/dated/<int:pk>/cook-day/",
        views_plan.cook_day,
        {"kind": DATED},
        name="dated_plan_cook_day",
    ),
    path("plans/dated/<int:pk>/remove/", views_plan.dated_plan_remove, name="dated_plan_remove"),
    path("plans/dated/<int:pk>/save/", views_plan.dated_plan_save, name="dated_plan_save"),
    path("shopping/", views.ShoppingView.as_view(), name="shopping"),
    path("shopping/check/", views.shopping_check, name="shopping_check"),
    path("shopping/add/", views.shopping_add, name="shopping_add"),
    path("shopping/clear/", views.shopping_clear, name="shopping_clear"),
    path("shopping/remove/", views.shopping_remove, name="shopping_remove"),
    path("shopping/edit/", views.shopping_edit, name="shopping_edit"),
    path("shopping/amount/", views.shopping_amount, name="shopping_amount"),
    path("nutrition/", nutrition_views.nutrition_page, name="nutrition"),
    path("prep/", prep_views.PrepView.as_view(), name="prep"),
    path("prep/tasks/<int:pk>/check/", prep_views.PrepCheckView.as_view(), name="prep_check"),
]
