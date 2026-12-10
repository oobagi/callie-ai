from django.urls import path

from config import job_views

app_name = "jobs"

urlpatterns = [
    path("", job_views.smoke_page, name="smoke"),
    path("start/", job_views.smoke_start, name="smoke_start"),
    path("<int:job_id>/", job_views.smoke_status, name="smoke_status"),
]
