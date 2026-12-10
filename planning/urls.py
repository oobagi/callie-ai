from django.urls import path

from . import views

app_name = "planning"

urlpatterns = [
    path("planner/", views.PlannerView.as_view(), name="planner"),
    path("planner/calendar/", views.CalendarView.as_view(), name="calendar"),
    # Placeholders until their issues land; those issues keep the names.
    path("planner/place/", views.PlaceView.as_view(), name="place"),
    path("planner/saved/", views.SavedPlansView.as_view(), name="saved_plans"),
    path("plans/<int:pk>/", views.PlanDetailView.as_view(), name="plan"),
    path("generate/", views.GenerateView.as_view(), name="generate"),
    path("prep/", views.PrepView.as_view(), name="prep"),
    path("shopping/", views.ShoppingView.as_view(), name="shopping"),
    path("shopping/check/", views.shopping_check, name="shopping_check"),
    path("shopping/add/", views.shopping_add, name="shopping_add"),
    path("shopping/clear/", views.shopping_clear, name="shopping_clear"),
    path("shopping/edit/", views.shopping_edit, name="shopping_edit"),
    path("shopping/amount/", views.shopping_amount, name="shopping_amount"),
    path("nutrition/", views.NutritionView.as_view(), name="nutrition"),
]
