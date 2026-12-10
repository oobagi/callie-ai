"""Usage and tool-call records on a run. Both lock the run's row, so concurrent writers add up."""

import logging
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from django.db import transaction
from pydantic_ai.usage import RunUsage

from .agents import TEST
from .models import GenerationRun

logger = logging.getLogger(__name__)

COST_PLACES = Decimal("0.000001")

USAGE_FIELDS = [
    "requests",
    "tool_call_count",
    "input_tokens",
    "output_tokens",
    "cost",
    "model_names",
]


def record_usage(run: GenerationRun, usage: RunUsage, *, model_names: Iterable[str] = ()) -> None:
    """Add `usage` (requests, tool calls, tokens, cost) to the run, and the models it used.

    Cost comes from PydanticAI (genai-prices). A real model it can't price is logged and counted
    as zero, so add its price before using it.
    """
    names = [name for name in model_names if name]
    with transaction.atomic():
        locked = GenerationRun.objects.select_for_update().filter(pk=run.pk).first()
        if locked is None:  # The household was deleted mid-run.
            return
        cost = usage.cost
        if cost is None:
            if usage.requests and any(name != TEST for name in names):
                logger.warning("No price for %s; run %s cost counted as 0", names, run.pk)
            cost = Decimal(0)
        locked.requests += usage.requests
        locked.tool_call_count += usage.tool_calls
        locked.input_tokens += usage.input_tokens
        locked.output_tokens += usage.output_tokens
        locked.cost += Decimal(cost).quantize(COST_PLACES)
        locked.model_names = [
            *locked.model_names,
            *(n for n in names if n not in locked.model_names),
        ]
        locked.save(update_fields=USAGE_FIELDS)
    for field in USAGE_FIELDS:
        setattr(run, field, getattr(locked, field))


def log_tool_call(
    run: GenerationRun,
    *,
    tool: str,
    arguments: Any,
    result: Any,
    caller: str,
    summary: str = "",
    changed: Iterable[str] = (),
) -> None:
    """Append one tool call to the run's log. `caller` says who called it (Callie, or a
    connected agent's name). Arguments and results must be JSON values.

    `summary` is the step in plain words the chat shows ("Changed Tuesday dinner to tofu
    stir-fry"); empty for calls the chat doesn't list (a failed call). `changed` names what a
    write touched ("plan", "shopping", "rotation"), so a call with it is a write that landed."""
    entry = {
        "tool": tool,
        "arguments": arguments,
        "result": result,
        "caller": caller,
        "summary": summary,
        "changed": list(changed),
    }
    with transaction.atomic():
        locked = GenerationRun.objects.select_for_update().filter(pk=run.pk).first()
        if locked is None:
            return
        locked.tool_calls = [*locked.tool_calls, entry]
        locked.save(update_fields=["tool_calls"])
    run.tool_calls = locked.tool_calls
