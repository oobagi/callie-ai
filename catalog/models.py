"""Catalog: ingredients, equipment, storage rules, and recipes with immutable versions.

Shared reference rows have no owner. Household-only ingredients and household recipes have an
owner; edited versions of a shared recipe are private to the household that made them.
Field vocabulary follows the seed format (docs/recipes.md#seed-format).
"""

import hashlib
import json
from decimal import Decimal

from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from accounts.models import Household

SLUG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"


class Dimension(models.TextChoices):
    MASS = "mass", "Mass"
    VOLUME = "volume", "Volume"
    COUNT = "count", "Count"


class Unit(models.TextChoices):
    GRAM = "g", "g"
    MILLILITRE = "mL", "mL"
    COUNT = "count", "count"


UNIT_FOR_DIMENSION = {
    Dimension.MASS: Unit.GRAM,
    Dimension.VOLUME: Unit.MILLILITRE,
    Dimension.COUNT: Unit.COUNT,
}


class Category(models.TextChoices):
    PRODUCE = "produce", "Produce"
    MEAT_SEAFOOD = "meat-seafood", "Meat and seafood"
    DAIRY_EGGS = "dairy-eggs", "Dairy and eggs"
    GRAINS_PASTA = "grains-pasta", "Grains and pasta"
    BAKERY = "bakery", "Bakery"
    CANNED_JARRED = "canned-jarred", "Canned and jarred"
    CONDIMENTS_SAUCES = "condiments-sauces", "Condiments and sauces"
    OILS_VINEGARS = "oils-vinegars", "Oils and vinegars"
    SPICES_SEASONINGS = "spices-seasonings", "Spices and seasonings"
    BAKING = "baking", "Baking"
    FROZEN = "frozen", "Frozen"
    OTHER = "other", "Other"


class ExclusionTag(models.TextChoices):
    MILK = "milk", "Milk"
    EGG = "egg", "Egg"
    FISH = "fish", "Fish"
    CRUSTACEAN_SHELLFISH = "crustacean-shellfish", "Crustacean shellfish"
    TREE_NUT = "tree-nut", "Tree nut"
    PEANUT = "peanut", "Peanut"
    WHEAT = "wheat", "Wheat"
    SOY = "soy", "Soy"
    SESAME = "sesame", "Sesame"
    GLUTEN = "gluten", "Gluten"
    MOLLUSC = "mollusc", "Mollusc"
    MEAT = "meat", "Meat"
    PORK = "pork", "Pork"
    BEEF = "beef", "Beef"
    POULTRY = "poultry", "Poultry"
    ALCOHOL = "alcohol", "Alcohol"
    ANIMAL_PRODUCT = "animal-product", "Animal product"


class FdcDataType(models.TextChoices):
    FOUNDATION = "foundation", "Foundation"
    SR_LEGACY = "sr_legacy", "SR Legacy"


class RecipeKind(models.TextChoices):
    DISH = "dish", "Dish"
    COMPONENT = "component", "Component"
    SNACK = "snack", "Snack"


class ProvenanceSource(models.TextChoices):
    ORIGINAL = "original", "Original"
    ADAPTED = "adapted", "Adapted"
    AI = "ai", "Written by Callie"
    USER = "user", "Written by the household"


def _slug_check(model):
    return models.CheckConstraint(
        condition=Q(slug__regex=SLUG_PATTERN), name=f"catalog_{model}_slug_format"
    )


def _owned_slug_constraints(model):
    """Shared rows have unique slugs; a household's own rows are unique within it."""
    return [
        models.UniqueConstraint(
            fields=["slug"],
            condition=Q(owner__isnull=True),
            name=f"catalog_{model}_shared_slug_unique",
            violation_error_message="A shared record with this slug already exists.",
        ),
        models.UniqueConstraint(
            fields=["owner", "slug"],
            condition=Q(owner__isnull=False),
            name=f"catalog_{model}_owner_slug_unique",
            violation_error_message="This household already has a record with this slug.",
        ),
    ]


class OwnedQuerySet(models.QuerySet):
    def shared(self):
        return self.filter(owner__isnull=True)

    def visible_to(self, household):
        """Shared rows plus this household's own. Never another household's."""
        return self.filter(Q(owner__isnull=True) | Q(owner=household))


AMOUNT = {"max_digits": 12, "decimal_places": 3}
NUTRIENT = {"max_digits": 10, "decimal_places": 4, "null": True, "blank": True}
NUTRIENT_FIELDS = ("kcal", "carbs_g", "protein_g", "fat_g")


class Ingredient(models.Model):
    """Shared catalog ingredient (no owner), or household-only when created for an AI recipe.

    Nutrient values are per 100 g, 100 mL, or 1 count, matching `unit_dimension`, and exist only
    on shared rows. A volume or count basis records the FDC portion weight it came from.
    """

    owner = models.ForeignKey(
        Household,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ingredients",
        help_text="Empty for the shared catalog.",
    )
    slug = models.SlugField(max_length=80)
    name = models.CharField(max_length=120)
    aliases = ArrayField(models.CharField(max_length=120), default=list, blank=True)
    category = models.CharField(max_length=24, choices=Category.choices)
    unit_dimension = models.CharField(max_length=8, choices=Dimension.choices)
    exclusion_tags = ArrayField(
        models.CharField(max_length=24, choices=ExclusionTag.choices), default=list, blank=True
    )
    shoppable = models.BooleanField(default=True)
    kcal = models.DecimalField(**NUTRIENT)
    carbs_g = models.DecimalField(**NUTRIENT)
    protein_g = models.DecimalField(**NUTRIENT)
    fat_g = models.DecimalField(**NUTRIENT)
    fdc_id = models.PositiveIntegerField(null=True, blank=True)
    fdc_data_type = models.CharField(max_length=16, choices=FdcDataType.choices, blank=True)
    fdc_description = models.CharField(max_length=255, blank=True)
    portion_description = models.CharField(max_length=120, blank=True)
    portion_grams = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    portion_ml = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    provenance = models.JSONField(default=dict, blank=True)
    reviewed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OwnedQuerySet.as_manager()

    class Meta:
        ordering = ["name"]
        constraints = [
            _slug_check("ingredient"),
            *_owned_slug_constraints("ingredient"),
            models.CheckConstraint(
                condition=Q(owner__isnull=True)
                | Q(
                    kcal__isnull=True,
                    carbs_g__isnull=True,
                    protein_g__isnull=True,
                    fat_g__isnull=True,
                    fdc_id__isnull=True,
                ),
                name="catalog_ingredient_nutrients_shared_only",
                violation_error_message="Household-only ingredients have no nutrient values.",
            ),
            models.CheckConstraint(
                condition=Q(kcal__isnull=True, carbs_g__isnull=True)
                & Q(protein_g__isnull=True, fat_g__isnull=True)
                | Q(kcal__isnull=False, carbs_g__isnull=False)
                & Q(protein_g__isnull=False, fat_g__isnull=False),
                name="catalog_ingredient_nutrients_all_or_none",
                violation_error_message="Set all four nutrient values or none.",
            ),
            models.CheckConstraint(
                condition=Q(kcal__isnull=True) | Q(fdc_id__isnull=False) & ~Q(fdc_data_type=""),
                name="catalog_ingredient_nutrients_need_fdc",
                violation_error_message="Nutrient values need an FDC ID and data type.",
            ),
            models.CheckConstraint(
                condition=Q(kcal__isnull=True)
                | Q(unit_dimension=Dimension.MASS)
                | Q(portion_grams__isnull=False, portion_grams__gt=0),
                name="catalog_ingredient_portion_grams",
                violation_error_message="Per-mL or per-count values need the FDC portion weight.",
            ),
            models.CheckConstraint(
                condition=Q(kcal__isnull=True)
                | ~Q(unit_dimension=Dimension.VOLUME)
                | Q(portion_ml__isnull=False, portion_ml__gt=0),
                name="catalog_ingredient_portion_ml",
                violation_error_message="Per-mL values need the FDC portion volume.",
            ),
            models.CheckConstraint(
                condition=Q(kcal__isnull=True)
                | Q(kcal__gte=0, carbs_g__gte=0, protein_g__gte=0, fat_g__gte=0),
                name="catalog_ingredient_nutrients_not_negative",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def unit(self):
        return UNIT_FOR_DIMENSION[self.unit_dimension]

    @property
    def has_nutrients(self):
        return self.kcal is not None


class Equipment(models.Model):
    """Shared equipment list. Households mark what they have through OwnedEquipment."""

    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=120)
    provenance = models.JSONField(default=dict, blank=True)
    reviewed = models.BooleanField(default=False)
    owners = models.ManyToManyField(
        Household, through="OwnedEquipment", related_name="equipment", blank=True
    )

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "equipment"
        constraints = [_slug_check("equipment")]

    def __str__(self):
        return self.name


class OwnedEquipment(models.Model):
    """A household has this piece of equipment. No row means it doesn't."""

    household = models.ForeignKey(Household, on_delete=models.CASCADE)
    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE)

    class Meta:
        verbose_name_plural = "owned equipment"
        constraints = [
            models.UniqueConstraint(
                fields=["household", "equipment"], name="catalog_owned_equipment_unique"
            ),
        ]

    def __str__(self):
        return f"{self.household}: {self.equipment}"


class StorageRule(models.Model):
    """Reviewed fridge and freezer times. `freezer_days` empty means don't freeze."""

    slug = models.SlugField(max_length=80, unique=True)
    food_type = models.CharField(max_length=120)
    fridge_days = models.PositiveSmallIntegerField()
    freezer_days = models.PositiveSmallIntegerField(null=True, blank=True)
    reheat_note = models.CharField(max_length=255, blank=True)
    reviewed = models.BooleanField(default=False)

    class Meta:
        ordering = ["food_type"]
        constraints = [
            _slug_check("storagerule"),
            models.CheckConstraint(
                condition=Q(fridge_days__gt=0), name="catalog_storagerule_fridge_days_positive"
            ),
            models.CheckConstraint(
                condition=Q(freezer_days__isnull=True) | Q(freezer_days__gt=0),
                name="catalog_storagerule_freezer_days_positive",
            ),
        ]

    def __str__(self):
        return self.food_type

    @property
    def can_freeze(self):
        return self.freezer_days is not None


class StorageSource(models.Model):
    """One cited source for a storage rule. `says` quotes the times."""

    rule = models.ForeignKey(StorageRule, on_delete=models.CASCADE, related_name="sources")
    position = models.PositiveSmallIntegerField(default=0)
    title = models.CharField(max_length=255)
    url = models.URLField(max_length=500)
    says = models.TextField()

    class Meta:
        ordering = ["rule", "position", "id"]

    def __str__(self):
        return self.title


class Recipe(models.Model):
    """A recipe's identity. Its content lives in immutable RecipeVersion rows.

    Seeds and other shared recipes have no owner and a stable slug. A household's own recipes
    (AI-written or user-made) are private to it.
    """

    owner = models.ForeignKey(
        Household,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="recipes",
        help_text="Empty for shared seed recipes.",
    )
    slug = models.SlugField(max_length=80)
    kind = models.CharField(max_length=12, choices=RecipeKind.choices)
    provenance_source = models.CharField(max_length=12, choices=ProvenanceSource.choices)
    provenance_reference = models.CharField(
        max_length=500, blank=True, help_text="URL or title of the reference it was adapted from."
    )
    provenance_author = models.CharField(max_length=120, blank=True)
    provenance_notes = models.TextField(blank=True, help_text="What changed from the reference.")
    reviewed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OwnedQuerySet.as_manager()

    class Meta:
        ordering = ["slug"]
        constraints = [
            _slug_check("recipe"),
            *_owned_slug_constraints("recipe"),
            models.CheckConstraint(
                condition=~Q(provenance_source=ProvenanceSource.ADAPTED)
                | ~Q(provenance_reference="") & ~Q(provenance_notes=""),
                name="catalog_recipe_adapted_needs_reference",
                violation_error_message="An adapted recipe needs its reference and notes.",
            ),
        ]

    def __str__(self):
        return self.slug

    def latest_version(self):
        """Newest shared (seed) version. For `load_seed`; pages and placement use
        `current_version_for` instead."""
        return self.versions.visible_to(None).order_by("-number").first()

    def current_version_for(self, household):
        """The version a household uses now: its own newest edit if it has one, else the newest
        shared version. A seed update never hides a household's own edit. Unsealed drafts
        are skipped, since plans accept only sealed versions."""
        if household is not None:
            mine = (
                self.versions.filter(household=household, sealed=True).order_by("-number").first()
            )
            if mine is not None:
                return mine
        return self.latest_version()


class ImmutableVersionError(Exception):
    """A saved recipe version and its lines never change. Make a new version instead."""


class ImmutableQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ImmutableVersionError(f"{self.model.__name__} rows can't be updated.")

    update.queryset_only = True


class VersionLineQuerySet(ImmutableQuerySet):
    """Lines of a sealed version can't be added or removed either."""

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj.check_version_open()
        return super().bulk_create(objs, *args, **kwargs)

    def delete(self):
        if self.filter(**{f"{self.model.VERSION_FIELD}__sealed": True}).exists():
            raise ImmutableVersionError(f"{self.model.__name__} rows of a saved version stay.")
        return super().delete()

    delete.queryset_only = True


class VersionQuerySet(ImmutableQuerySet):
    def visible_to(self, household):
        """Shared versions plus this household's private ones. Never another household's."""
        if household is None:
            return self.filter(household__isnull=True)
        return self.filter(Q(household__isnull=True) | Q(household=household))


class ImmutableModel(models.Model):
    """Rows can be created and deleted, never changed."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ImmutableVersionError(f"{type(self).__name__} {self.pk} can't be changed.")
        super().save(*args, **kwargs)


class VersionLine(ImmutableModel):
    """A row that belongs to a version: it can be added only until the version is sealed."""

    VERSION_FIELD = "version"

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.check_version_open()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.check_version_open()
        return super().delete(*args, **kwargs)

    def _version(self):
        return getattr(self, self.VERSION_FIELD)

    def check_version_open(self):
        if self._version().sealed:
            raise ImmutableVersionError(f"Version {self._version().pk} is saved; make a new one.")


def _normalize_numbers(value):
    """Same number, same form: `2`, `2.0`, and `Decimal("2.00")` all become 2."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float | Decimal):
        number = Decimal(str(value))
        if not number.is_finite():
            return str(value)
        number = number.normalize()
        return int(number) if number == number.to_integral_value() else float(number)
    if isinstance(value, dict):
        return {key: _normalize_numbers(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_normalize_numbers(item) for item in value]
    return value


def hash_content(content):
    """Stable SHA-256 of a recipe's content, so `load_seed` can tell when a recipe changed.

    `content` is any JSON-serializable structure. Numbers hash by value, so `2` and `2.0` match.
    """
    payload = json.dumps(
        _normalize_numbers(content), sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class RecipeVersion(ImmutableModel):
    """One immutable snapshot of a recipe. Edits create a new version.

    `household` is empty for shared versions and set for a household's private edit. Meals keep
    the version they were placed with; their foreign key must use RESTRICT (#53), so deleting a
    household still cascades. Build a version, add its lines, then call `seal()`; after that
    nothing about it changes. #53 accepts only sealed versions.
    """

    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name="versions")
    household = models.ForeignKey(
        Household,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="recipe_versions",
        help_text="Empty for shared versions.",
    )
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=160)
    summary = models.TextField(blank=True)
    yield_amount = models.DecimalField(**AMOUNT)
    yield_unit = models.CharField(max_length=8, choices=Unit.choices)
    serving_amount = models.DecimalField(
        **AMOUNT,
        null=True,
        blank=True,
        help_text="Components only: one serving, in the yield unit.",
    )
    storage_rule = models.ForeignKey(
        StorageRule, on_delete=models.PROTECT, related_name="recipe_versions"
    )
    equipment = models.ManyToManyField(Equipment, blank=True, related_name="recipe_versions")
    cuisine_tags = ArrayField(models.CharField(max_length=40), default=list, blank=True)
    category_tags = ArrayField(models.CharField(max_length=40), default=list, blank=True)
    content_hash = models.CharField(max_length=64)
    sealed = models.BooleanField(
        default=False, help_text="Set once the lines are in. A sealed version never changes."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = VersionQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        ordering = ["recipe", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["recipe", "number"], name="catalog_recipeversion_number_unique"
            ),
            models.CheckConstraint(
                condition=Q(yield_amount__gt=0), name="catalog_recipeversion_yield_positive"
            ),
            models.CheckConstraint(
                condition=Q(serving_amount__isnull=True) | Q(serving_amount__gt=0),
                name="catalog_recipeversion_serving_positive",
            ),
            models.CheckConstraint(
                condition=Q(number__gt=0), name="catalog_recipeversion_number_positive"
            ),
        ]
        indexes = [models.Index(fields=["recipe", "content_hash"], name="catalog_version_hash_idx")]

    def __str__(self):
        return f"{self.title} (v{self.number})"

    def seal(self):
        """Lock the version and its lines. The only write allowed after insert."""
        models.QuerySet(RecipeVersion).filter(pk=self.pk, sealed=False).update(sealed=True)
        self.sealed = True

    def clean(self):
        recipe = self.recipe
        if recipe.owner_id is not None and self.household_id != recipe.owner_id:
            raise ValidationError("A household recipe's versions belong to that household.")
        if recipe.kind == RecipeKind.COMPONENT:
            if self.serving_amount is None:
                raise ValidationError({"serving_amount": "A component needs a serving amount."})
        else:
            if self.yield_unit != Unit.COUNT:
                raise ValidationError({"yield_unit": "Dishes and snacks yield servings (count)."})
            if self.serving_amount is not None:
                raise ValidationError({"serving_amount": "Only components have a serving amount."})


class RecipeIngredient(VersionLine):
    """An ingredient amount for one batch of the version's yield, in the ingredient's unit."""

    version = models.ForeignKey(RecipeVersion, on_delete=models.CASCADE, related_name="ingredients")
    # RESTRICT, not PROTECT: a household delete still cascades through its own recipes.
    ingredient = models.ForeignKey(Ingredient, on_delete=models.RESTRICT, related_name="uses")
    position = models.PositiveSmallIntegerField(default=0)
    amount = models.DecimalField(**AMOUNT)
    unit = models.CharField(max_length=8, choices=Unit.choices)

    objects = VersionLineQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        ordering = ["version", "position", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="catalog_recipeingredient_amount_positive"
            ),
        ]

    def __str__(self):
        return f"{self.amount} {self.unit} {self.ingredient}"

    def clean(self):
        if self.unit != UNIT_FOR_DIMENSION[self.ingredient.unit_dimension]:
            raise ValidationError({"unit": "Use the ingredient's own unit."})
        owner = self.ingredient.owner_id
        if owner is not None and owner != self.version.household_id:
            raise ValidationError({"ingredient": "That ingredient belongs to another household."})


class RecipeComponent(VersionLine):
    VERSION_FIELD = "parent"

    """The parent needs `amount` of the child component's output, in the child's yield unit."""

    parent = models.ForeignKey(RecipeVersion, on_delete=models.CASCADE, related_name="components")
    child = models.ForeignKey(RecipeVersion, on_delete=models.RESTRICT, related_name="used_in")
    position = models.PositiveSmallIntegerField(default=0)
    amount = models.DecimalField(**AMOUNT)
    unit = models.CharField(max_length=8, choices=Unit.choices)

    objects = VersionLineQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        ordering = ["parent", "position", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="catalog_recipecomponent_amount_positive"
            ),
            models.CheckConstraint(
                condition=~Q(parent=models.F("child")), name="catalog_recipecomponent_not_self"
            ),
        ]

    def __str__(self):
        return f"{self.amount} {self.unit} {self.child}"

    def clean(self):
        if self.child.recipe.kind != RecipeKind.COMPONENT:
            raise ValidationError({"child": "Only component recipes can be used as components."})
        if self.unit != self.child.yield_unit:
            raise ValidationError({"unit": "Use the component's yield unit."})


class PrepStep(VersionLine):
    """An ordered step. `after` lists earlier steps of the same version it depends on."""

    version = models.ForeignKey(RecipeVersion, on_delete=models.CASCADE, related_name="steps")
    key = models.SlugField(max_length=60, help_text="Step id from the seed, unique per version.")
    position = models.PositiveSmallIntegerField()
    text = models.TextField()
    active_minutes = models.PositiveSmallIntegerField(default=0)
    hands_off_minutes = models.PositiveSmallIntegerField(default=0)
    after = models.ManyToManyField("self", symmetrical=False, blank=True, related_name="dependents")

    objects = VersionLineQuerySet.as_manager()

    class Meta:
        base_manager_name = "objects"
        ordering = ["version", "position"]
        constraints = [
            models.UniqueConstraint(fields=["version", "key"], name="catalog_prepstep_key_unique"),
            models.UniqueConstraint(
                fields=["version", "position"], name="catalog_prepstep_position_unique"
            ),
        ]

    def __str__(self):
        return f"{self.position}. {self.text[:40]}"

    @property
    def total_minutes(self):
        return self.active_minutes + self.hands_off_minutes


class FavoriteRecipe(models.Model):
    """Points at the recipe, so a favorite opens its latest version."""

    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="favorites")
    recipe = models.ForeignKey(Recipe, on_delete=models.CASCADE, related_name="favorited_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["household", "recipe"], name="catalog_favoriterecipe_unique"
            ),
        ]

    def __str__(self):
        return f"{self.household}: {self.recipe}"


@receiver(m2m_changed, sender=RecipeVersion.equipment.through)
def _guard_version_equipment(sender, instance, action, reverse, pk_set, **kwargs):
    if not action.startswith("pre_"):
        return
    if not reverse:
        versions = [instance]
    elif pk_set:
        versions = RecipeVersion.objects.filter(pk__in=pk_set)
    else:
        versions = instance.recipe_versions.all()
    if any(version.sealed for version in versions):
        raise ImmutableVersionError("A saved version's equipment can't change.")


@receiver(m2m_changed, sender=PrepStep.after.through)
def _guard_step_after(sender, instance, action, reverse, pk_set, **kwargs):
    if not action.startswith("pre_"):
        return
    steps = [instance]
    if pk_set:
        steps += list(PrepStep.objects.filter(pk__in=pk_set).select_related("version"))
    if reverse and action == "pre_clear":
        steps += list(instance.dependents.select_related("version"))
    if any(step.version.sealed for step in steps):
        raise ImmutableVersionError("A saved version's step order can't change.")
