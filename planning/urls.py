from django.urls import path

from . import views

app_name = "planning"

urlpatterns = [
    path("planner/", views.PlannerView.as_view(), name="planner"),
    path("shopping/", views.ShoppingView.as_view(), name="shopping"),
    path("shopping/check/", views.shopping_check, name="shopping_check"),
    path("shopping/add/", views.shopping_add, name="shopping_add"),
    path("shopping/clear/", views.shopping_clear, name="shopping_clear"),
    path("shopping/edit/", views.shopping_edit, name="shopping_edit"),
    path("shopping/amount/", views.shopping_amount, name="shopping_amount"),
    path("nutrition/", views.NutritionView.as_view(), name="nutrition"),
]
