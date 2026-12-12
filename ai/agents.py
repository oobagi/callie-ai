"""The agent factory. Every Callie agent is made here, so the model comes from settings.

With `AI_MODEL=test` (the default) agents run PydanticAI's `TestModel`, or the per-agent
`test_model` the caller passes (usually a scripted `FunctionModel`), and never touch the network.
`AI_TEST_DELAY_MS` makes each test-model step wait, so a local run shows its progress.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from django.conf import settings
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.models.test import TestModel
from pydantic_ai.models.wrapper import WrapperModel

TEST = "test"

# Set only while the provider eval runs (`ai.eval.budget.capped`): wraps each agent's model, given
# the configured model string, to cap spending per request. None everywhere else.
eval_wrapper: Callable[[Model | str, str], Model] | None = None


class SlowModel(WrapperModel):
    """Waits `delay` seconds before each request to the wrapped model."""

    def __init__(self, wrapped: Model, delay: float):
        super().__init__(wrapped)
        self.delay = delay

    async def request(self, *args: Any, **kwargs: Any):
        await asyncio.sleep(self.delay)
        return await super().request(*args, **kwargs)

    @asynccontextmanager
    async def request_stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        await asyncio.sleep(self.delay)
        async with super().request_stream(*args, **kwargs) as stream:
            yield stream


def model_name(*, plan: bool = False) -> str:
    """The configured model: AI_PLAN_MODEL for generation and reworks, else AI_MODEL."""
    return settings.AI_PLAN_MODEL if plan else settings.AI_MODEL


def make_model(*, plan: bool = False, test_model: Model | None = None) -> Model | str:
    name = model_name(plan=plan)
    if name != TEST:
        model = name
    else:
        model = test_model or TestModel()
        if settings.AI_TEST_DELAY_MS > 0:
            model = SlowModel(model, settings.AI_TEST_DELAY_MS / 1000)
    return eval_wrapper(model, name) if eval_wrapper else model


def make_agent(
    name: str, *, plan: bool = False, test_model: Model | None = None, **options: Any
) -> Agent:
    """A PydanticAI agent named `name` on the configured model.

    `plan=True` picks the stronger plan model. `test_model` replaces `TestModel` for this agent
    when the model is "test", and is ignored otherwise. Other options go to `Agent`.
    """
    model = make_model(plan=plan, test_model=test_model)
    return Agent(model, name=name, defer_model_check=True, **options)
