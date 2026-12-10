from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView


class RotationView(LoginRequiredMixin, TemplateView):
    """Placeholder until the rotation page lands; keep the route name."""

    template_name = "pages/placeholder.html"
    extra_context = {"page_title": "Rotation", "nav_section": "rotation"}
