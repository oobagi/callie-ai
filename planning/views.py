from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView


class PlaceholderView(LoginRequiredMixin, TemplateView):
    """Stand-in for a page that isn't built yet. Replace the view body; keep the route name."""

    template_name = "pages/placeholder.html"


class PlannerView(PlaceholderView):
    extra_context = {"page_title": "Planner", "nav_section": "planner"}


class ShoppingView(PlaceholderView):
    extra_context = {"page_title": "Shopping", "nav_section": "shopping"}


class NutritionView(PlaceholderView):
    extra_context = {"page_title": "Nutrition", "nav_section": "nutrition"}
