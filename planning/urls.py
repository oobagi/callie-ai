from django.urls import path

from . import views

app_name = "planning"

urlpatterns = [
    path("planner/", views.PlannerView.as_view(), name="planner"),
    path("shopping/", views.ShoppingView.as_view(), name="shopping"),
    path("nutrition/", views.NutritionView.as_view(), name="nutrition"),
]
