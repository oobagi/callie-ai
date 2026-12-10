from django.urls import path

from . import views

app_name = "ai"

urlpatterns = [
    path("ai/runs/<int:run_id>/", views.run_status, name="run_status"),
    path("ai/runs/<int:run_id>/cancel/", views.run_cancel, name="run_cancel"),
    path("ai/chat/", views.chat, name="chat"),
    path("ai/chat/turns/", views.turn_start, name="turn_start"),
    path("ai/chat/turns/<int:run_id>/", views.turn_detail, name="turn_detail"),
    path("ai/chat/turns/<int:run_id>/confirm/", views.turn_confirm, name="turn_confirm"),
]
