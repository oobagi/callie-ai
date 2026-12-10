"""`manage.py load_seed`: validate the seed YAML, then load reviewed records (docs/recipes.md)."""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from catalog.services.seed_loader import KINDS, SeedInvalid, check_seed, load_seed


class Command(BaseCommand):
    help = "Validate the seed YAML and load reviewed records into the shared catalog."

    def add_arguments(self, parser):
        parser.add_argument(
            "--seed-dir",
            type=Path,
            default=Path(settings.BASE_DIR) / "seed",
            help="Folder with the seed YAML (default: seed/).",
        )
        parser.add_argument("--check", action="store_true", help="Validate only. Writes nothing.")

    def handle(self, *args, seed_dir, check, **options):
        try:
            result = check_seed(seed_dir) if check else load_seed(seed_dir)
        except SeedInvalid as exc:
            for error in exc.errors:
                self.stderr.write(str(error))
            raise CommandError(f"Seed has {len(exc.errors)} error(s). Nothing was loaded.") from exc

        if check:
            reviewed = result.total("reviewed")
            skipped = result.total("skipped")
            self.stdout.write(
                f"Seed is valid: {reviewed} reviewed, {skipped} skipped (not reviewed)."
            )
            return
        for kind in KINDS:
            c = result.counts[kind]
            self.stdout.write(
                f"{kind}: {c['created']} created, {c['updated']} updated, "
                f"{c['unchanged']} unchanged, {c['skipped']} skipped"
            )
        self.stdout.write(
            self.style.SUCCESS(
                f"Total: {result.total('created')} created, {result.total('updated')} updated, "
                f"{result.total('unchanged')} unchanged, {result.total('skipped')} skipped"
            )
        )
