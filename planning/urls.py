from django.urls import path

from . import prep_views, views, views_place, views_plan
from .views_plan import DATED, SAVED

app_name = "planning"

urlpatterns = [
    path("planner/", views.PlannerView.as_view(), name="planner"),
    path("planner/calendar/", views.CalendarView.as_view(), name="calendar"),
    path("planner/saved/", views.saved_plans, name="saved_plans"),
    path("planner/place/", views_place.place, name="place"),
    path("planner/meals/<int:pk>/clash/", views_place.resolve_clash, name="meal_clash"),
    path("planner/meals/<int:pk>/cook-day/", views_place.add_cook_day, name="meal_cook_day"),
    # Placeholders until their issues land; those issues keep the names.
    path("generate/", views.GenerateView.as_view(), name="generate"),
    path("plans/new/", views.NewPlanView.as_view(), name="plan_new"),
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
    path("shopping/edit/", views.shopping_edit, name="shopping_edit"),
    path("shopping/amount/", views.shopping_amount, name="shopping_amount"),
    path("nutrition/", views.NutritionView.as_view(), name="nutrition"),
    path("prep/", prep_views.PrepView.as_view(), name="prep"),
    path("prep/tasks/<int:pk>/check/", prep_views.PrepCheckView.as_view(), name="prep_check"),
]
