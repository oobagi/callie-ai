from django.urls import path

from . import views

app_name = "rotation"

urlpatterns = [
    path("rotation/", views.RotationView.as_view(), name="rotation"),
]
