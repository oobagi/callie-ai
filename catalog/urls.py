from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("recipes/", views.RecipesView.as_view(), name="recipes"),
]
