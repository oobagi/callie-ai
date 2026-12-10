"""Compare model providers on the fixed eval scenarios (docs/ai.md#provider-evaluation).

    manage.py eval_providers --dry-run
    manage.py eval_providers --max-cost 5 \
        --provider "a=CHAT_MODEL,PLAN_MODEL" --provider "b=CHAT_MODEL,PLAN_MODEL"

`--dry-run` runs every provider on the test model: no network, no keys, no cost. Without it each
provider runs on its own model strings (PydanticAI's "provider:model" names), so the run spends
money and needs `--max-cost`, which every model request checks first. A real model genai-prices
can't price, or prices at zero, needs `--price MODEL=IN,OUT` (USD per million tokens, not both
zero), or the run won't start.

With no `--provider`, it runs the configured AI_MODEL and AI_PLAN_MODEL. Nothing the scenarios
write is kept. Prints the results table as Markdown; `--output` also writes every result, with
sample recipes, prep sessions, and replies for the human review, as JSON.
"""

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from ai.agents import TEST
from ai.eval import budget, harness, scenarios
from catalog.models import Recipe


class Command(BaseCommand):
    help = "Run the provider eval scenarios and print the results table."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Run on the test model: no network, no keys, no cost.",
        )
        parser.add_argument(
            "--provider",
            action="append",
            default=[],
            metavar="LABEL=CHAT_MODEL[,PLAN_MODEL]",
            help="A provider to compare. Repeat for more. Default: the configured models.",
        )
        parser.add_argument(
            "--scenario",
            action="append",
            default=[],
            metavar="KEY",
            help="Run only this scenario. Repeat for more. Default: all of them.",
        )
        parser.add_argument(
            "--max-cost",
            metavar="USD",
            help=(
                "Spending cap in USD, like 5 or 2.50. Each model request checks it first and is "
                "refused once the eval has spent this much. Up to 2 requests can already be "
                "running then, so the total can pass the cap by about $0.50, or $2 on the "
                "priciest models. Required on real models, optional with --dry-run. No default."
            ),
        )
        parser.add_argument(
            "--price",
            action="append",
            default=[],
            metavar="MODEL=IN,OUT",
            help=(
                "Price for MODEL in USD per million tokens: IN for input, OUT for output, like "
                "openai:new-model=0.5,2. Needed for a real model genai-prices doesn't price or "
                "prices at zero. Not both zero. Repeat for more models. Default: genai-prices."
            ),
        )
        parser.add_argument("--output", metavar="PATH", help="Also write every result as JSON.")

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        try:
            providers = [harness.Provider.parse(text) for text in options["provider"]]
            prices = dict(budget.Price.parse(text) for text in options["price"])
            fixtures = scenarios.load()
            picked = fixtures.pick(options["scenario"])
        except ValueError as error:
            raise CommandError(str(error)) from None
        if not providers:
            label = TEST if dry_run else "configured"
            providers = [harness.Provider(label, settings.AI_MODEL, settings.AI_PLAN_MODEL)]
        if len({provider.label for provider in providers}) != len(providers):
            raise CommandError("Give each provider its own label.")

        max_cost = _cost(options["max_cost"])
        if not dry_run and max_cost is None and any(p.live for p in providers):
            raise CommandError("Set --max-cost for a run on real models, or use --dry-run.")
        if not dry_run:
            models = [m for p in providers for m in (p.chat_model, p.plan_model)]
            if missing := budget.unpriced(models, prices):
                raise CommandError(
                    f"No price for {', '.join(missing)}, so the cap can't count it. "
                    "Pass --price MODEL=IN,OUT in USD per million tokens, not both zero."
                )
        if not Recipe.objects.filter(owner=None).exists():
            raise CommandError("The recipe library is empty. Run manage.py load_seed first.")

        mode = "dry run on the test model" if dry_run else "real models"
        self.stderr.write(f"{len(picked)} scenarios x {len(providers)} providers, {mode}.")
        results = harness.run_all(
            fixtures,
            picked,
            providers,
            max_cost=max_cost,
            prices=prices,
            dry_run=dry_run,
            report=lambda r: self.stderr.write(f"{r.provider} {r.scenario}: {r.outcome}"),
        )
        self.stdout.write(harness.render(results), ending="")
        if options["output"]:
            data = {
                "dry_run": dry_run,
                "providers": [vars(provider) for provider in providers],
                "results": [result.as_json() for result in results],
            }
            Path(options["output"]).write_text(json.dumps(data, indent=2, default=str) + "\n")

        broke = [r for r in results if r.outcome == harness.ERROR]
        if broke:
            names = ", ".join(f"{r.provider} {r.scenario}" for r in broke)
            raise CommandError(f"The eval itself broke on {names}. See the log.")


def _cost(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        cost = Decimal(value)
    except InvalidOperation:
        raise CommandError("--max-cost takes a dollar amount, like 5 or 2.50.") from None
    if not cost.is_finite() or cost <= 0:
        raise CommandError("--max-cost must be more than 0.")
    return cost
