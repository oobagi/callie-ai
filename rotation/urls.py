from django.urls import path

from . import page_views

app_name = "rotation"

urlpatterns = [
    path("rotation/", page_views.rotation_page, name="rotation"),
    path("rotation/past/", page_views.past, name="past"),
    path("rotation/switch/", page_views.switch, name="switch"),
    path("rotation/add/", page_views.add, name="add"),
    path("rotation/rows/<int:pk>/remove/", page_views.remove, name="remove"),
    path("rotation/rows/<int:pk>/restore/", page_views.restore, name="restore"),
    path("rotation/rows/<int:pk>/move/", page_views.move, name="move"),
    path("rotation/weeks/<str:week>/skip/", page_views.skip, name="skip"),
    path("rotation/weeks/<str:week>/unskip/", page_views.unskip, name="unskip"),
    path("rotation/weeks/<str:week>/retry/", page_views.retry, name="retry"),
    path("rotation/runs/<int:pk>/review/", page_views.review, name="review"),
    path("rotation/runs/<int:pk>/approve/", page_views.approve, name="approve"),
    path("rotation/runs/<int:pk>/discard/", page_views.discard, name="discard"),
]
