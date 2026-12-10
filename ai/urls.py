from django.urls import path

from . import views

app_name = "ai"

urlpatterns = [
    path("ai/runs/<int:run_id>/", views.run_status, name="run_status"),
    path("ai/runs/<int:run_id>/cancel/", views.run_cancel, name="run_cancel"),
]
