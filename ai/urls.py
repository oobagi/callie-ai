from django.urls import path

from planning.views import PlaceholderView

from . import views

app_name = "ai"

urlpatterns = [
    # The Ask Callie dock sends here. The chat screen itself is #66.
    path(
        "callie/",
        PlaceholderView.as_view(
            template_name="pages/callie.html", extra_context={"page_title": "Callie"}
        ),
        name="callie",
    ),
    path("ai/runs/<int:run_id>/", views.run_status, name="run_status"),
    path("ai/runs/<int:run_id>/cancel/", views.run_cancel, name="run_cancel"),
    path("ai/chat/", views.chat, name="chat"),
    path("ai/chat/turns/", views.turn_start, name="turn_start"),
    path("ai/chat/turns/<int:run_id>/", views.turn_detail, name="turn_detail"),
    path("ai/chat/turns/<int:run_id>/confirm/", views.turn_confirm, name="turn_confirm"),
    path("ai/chat/turns/<int:run_id>/undo/", views.turn_undo, name="turn_undo"),
    # HTML for the Callie panel (#66).
    path("ai/chat/thread/", views.chat_thread, name="chat_thread"),
    path("ai/chat/send/", views.chat_send, name="chat_send"),
    path("ai/chat/turns/<int:run_id>/view/", views.chat_turn, name="chat_turn"),
    path("ai/chat/turns/<int:run_id>/answer/", views.chat_answer, name="chat_answer"),
    path("ai/chat/turns/<int:run_id>/undo/view/", views.chat_undo, name="chat_undo"),
]
