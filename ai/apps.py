from django.apps import AppConfig


class AIConfig(AppConfig):
    name = "ai"

    def ready(self):
        from . import (
            build_tools,  # noqa: F401  Registers the build, generate, and rework tools.
            generation,  # noqa: F401  Registers the plan runners.
            household_tools,  # noqa: F401  Registers the household tools.
            library_tools,  # noqa: F401  Registers library, calendar, shopping, prep tools.
            nutrition_tools,  # noqa: F401  Registers read_nutrition.
            plan_tools,  # noqa: F401  Registers Callie's read and plan-edit tools.
            turns,  # noqa: F401  Registers the agent-turn runner.
        )
