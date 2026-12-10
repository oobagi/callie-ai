from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView


class RecipesView(LoginRequiredMixin, TemplateView):
    """Placeholder until the recipes pages land; keep the route name."""

    template_name = "pages/placeholder.html"
    extra_context = {"page_title": "Recipes", "nav_section": "recipes"}
