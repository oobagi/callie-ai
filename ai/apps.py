from django.apps import AppConfig


class AIConfig(AppConfig):
    name = "ai"

    def ready(self):
        from . import (
            generation,  # noqa: F401  Registers the plan runners.
            turns,  # noqa: F401  Registers the agent-turn runner.
        )
