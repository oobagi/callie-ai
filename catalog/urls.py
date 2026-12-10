from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("recipes/", views.recipe_list, name="recipes"),
    path("recipes/new/", views.recipe_new, name="recipe_new"),
    path("recipes/<int:pk>/", views.recipe_detail, name="recipe"),
    path("recipes/<int:pk>/edit/", views.recipe_edit, name="recipe_edit"),
    path("recipes/<int:pk>/favorite/", views.recipe_favorite, name="recipe_favorite"),
    path("ingredients/<int:pk>/edit/", views.ingredient_edit, name="ingredient_edit"),
]
