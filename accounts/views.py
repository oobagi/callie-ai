from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import redirect
from django.views.generic import TemplateView


class LandingView(TemplateView):
    """Public landing page. Signed-in visitors go to the Planner, which is home."""

    template_name = "pages/landing.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect("planning:planner")
        return super().dispatch(request, *args, **kwargs)


class AboutView(TemplateView):
    template_name = "pages/about.html"


class SettingsView(LoginRequiredMixin, TemplateView):
    """Placeholder until the settings pages land; keep the route name."""

    template_name = "pages/placeholder.html"
    extra_context = {"page_title": "Settings", "nav_section": "settings"}


class ComponentsView(TemplateView):
    """Every shared control on one page, for builders and design checks. DEBUG only."""

    template_name = "pages/components.html"

    def dispatch(self, request, *args, **kwargs):
        if not settings.DEBUG:
            raise Http404
        return super().dispatch(request, *args, **kwargs)
