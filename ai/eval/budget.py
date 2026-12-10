"""The provider eval's spending cap, checked before every model request.

`Budget` prices each response as it lands: from an explicit price for that model string
(`--price MODEL=IN,OUT`, USD per million tokens), else from genai-prices, which PydanticAI uses
too. The test model costs nothing unless a test gives it a price. A real model neither prices,
or prices at zero for both input and output, is refused before the eval starts (`unpriced`), so
nothing is ever counted as free.

While the eval runs, `ai.agents.eval_wrapper` wraps every agent's model in `CappedModel`, which
refuses the next request once the budget is spent. Requests that start together (generation
writes recipe chunks at once) can each finish, so one step can pass the cap by its own size.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from genai_prices import calc_price
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.models import Model
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.usage import RequestUsage

from .. import agents
from ..agents import TEST

MILLION = Decimal(1_000_000)
SPENT = "The eval's spending cap is spent."
# A request cut off before its response (a run timeout, or a failed recipe chunk cancelling the
# other) has usually been billed anyway, so it is charged as if it had used this much output.
WORST_OUTPUT_TOKENS = 8_000
# A million tokens each way: any real price makes this cost more than zero.
_SAMPLE = RequestUsage(input_tokens=1_000_000, output_tokens=1_000_000)


@dataclass(frozen=True)
class Price:
    """USD per million input and output tokens."""

    input: Decimal
    output: Decimal

    @classmethod
    def parse(cls, text: str) -> tuple[str, Price]:
        """`MODEL=IN,OUT`, for example `openai:new-model=0.5,2`."""
        model, sep, prices = text.rpartition("=")
        parts = prices.split(",")
        try:
            values = [Decimal(part.strip()) for part in parts]
        except ArithmeticError:
            values = []
        if not sep or not model.strip() or len(values) != 2:
            raise ValueError(f"Write a price as MODEL=IN,OUT (USD per 1M tokens), not {text!r}.")
        if not all(value.is_finite() and value >= 0 for value in values):
            raise ValueError(f"Prices must be numbers, zero or more: {text!r}.")
        return model.strip(), cls(*values)

    def of(self, usage: RequestUsage) -> Decimal:
        return (usage.input_tokens * self.input + usage.output_tokens * self.output) / MILLION

    @property
    def free(self) -> bool:
        return self.input == 0 and self.output == 0


def _split(model: str) -> tuple[str | None, str]:
    provider, _, name = model.rpartition(":")
    return provider or None, name


def known_price(model: str) -> bool:
    """genai-prices has a price above zero for this "provider:model" string."""
    provider, name = _split(model)
    try:
        price = calc_price(_SAMPLE, name, provider_id=provider)
    except LookupError:
        return False
    return price.total_price > 0


def unpriced(models: Iterable[str], prices: dict[str, Price]) -> list[str]:
    """The real models with no price, or a price of zero, so the eval can't cap what they spend."""

    def priced(model: str) -> bool:
        if model in prices:
            return not prices[model].free
        return known_price(model)

    return sorted({m for m in models if m != TEST and not priced(m)})


@dataclass
class Budget:
    """What the eval may spend and has spent, in USD. `limit` None means no cap."""

    limit: Decimal | None = None
    prices: dict[str, Price] = field(default_factory=dict)
    spent: Decimal = Decimal(0)

    @property
    def done(self) -> bool:
        return self.limit is not None and self.spent >= self.limit

    def check(self) -> None:
        if self.done:
            raise UsageLimitExceeded(SPENT)

    def add(self, model: str, usage: RequestUsage) -> None:
        self.spent += self.cost(model, usage)

    def cost(self, model: str, usage: RequestUsage) -> Decimal:
        if model in self.prices:
            return self.prices[model].of(usage)
        if model == TEST:
            return Decimal(0)
        provider, name = _split(model)
        try:
            return Decimal(calc_price(usage, name, provider_id=provider).total_price)
        except LookupError:
            # `unpriced` refuses these before the eval starts; never count one as free.
            raise UsageLimitExceeded(f"No price for {model}.") from None


class CappedModel(WrapperModel):
    """Checks the budget before each request and adds each response's cost to it. `name` is the
    configured model string, which prices are keyed by."""

    def __init__(self, wrapped: Model | str, name: str, budget: Budget):
        super().__init__(wrapped)
        self.name = name
        self.budget = budget

    def _charge_cut_off(self, messages: Any, settings: Any) -> None:
        """Charge a request that never returned a response at its worst case: its prompt (about
        3 characters a token) and its output limit."""
        prompt = sum(len(str(message)) for message in messages or ()) // 3
        output = (settings or {}).get("max_tokens") or WORST_OUTPUT_TOKENS
        self.budget.add(self.name, RequestUsage(input_tokens=prompt, output_tokens=output))

    async def request(self, *args: Any, **kwargs: Any):
        self.budget.check()
        try:
            response = await super().request(*args, **kwargs)
        except BaseException:
            self._charge_cut_off(*_messages_and_settings(args, kwargs))
            raise
        self.budget.add(self.name, response.usage)
        return response

    @asynccontextmanager
    async def request_stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        self.budget.check()
        stream = None
        try:
            async with super().request_stream(*args, **kwargs) as stream:
                yield stream
        except BaseException:
            if stream is None:
                self._charge_cut_off(*_messages_and_settings(args, kwargs))
            else:
                self.budget.add(self.name, stream.usage)
            raise
        self.budget.add(self.name, stream.usage)


def _messages_and_settings(args: tuple, kwargs: dict) -> tuple[Any, Any]:
    messages = kwargs.get("messages", args[0] if args else None)
    settings = kwargs.get("model_settings", args[1] if len(args) > 1 else None)
    return messages, settings


@contextmanager
def capped(budget: Budget):
    """Wrap every agent's model in `CappedModel` while the block runs."""

    def wrap(model: Model | str, name: str) -> Model:
        return CappedModel(model, name, budget)

    previous = agents.eval_wrapper
    agents.eval_wrapper = wrap
    try:
        yield budget
    finally:
        agents.eval_wrapper = previous
