from django.contrib import admin

from .models import (
    Equipment,
    FavoriteRecipe,
    Ingredient,
    OwnedEquipment,
    PrepStep,
    Recipe,
    RecipeComponent,
    RecipeIngredient,
    RecipeVersion,
    StorageRule,
    StorageSource,
)


@admin.register(Ingredient)
class IngredientAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "owner", "category", "unit_dimension", "shoppable", "reviewed"]
    list_filter = ["category", "unit_dimension", "shoppable", "reviewed"]
    search_fields = ["name", "slug"]


@admin.register(Equipment)
class EquipmentAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "reviewed"]
    search_fields = ["name", "slug"]


@admin.register(OwnedEquipment)
class OwnedEquipmentAdmin(admin.ModelAdmin):
    list_display = ["household", "equipment"]


class StorageSourceInline(admin.TabularInline):
    model = StorageSource
    extra = 0


@admin.register(StorageRule)
class StorageRuleAdmin(admin.ModelAdmin):
    list_display = ["food_type", "slug", "fridge_days", "freezer_days", "reviewed"]
    search_fields = ["food_type", "slug"]
    inlines = [StorageSourceInline]


class VersionInline(admin.TabularInline):
    """Read-only: versions never change after they are saved."""

    model = RecipeVersion
    fields = ["number", "title", "household", "content_hash", "created_at"]
    readonly_fields = fields
    extra = 0
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Recipe)
class RecipeAdmin(admin.ModelAdmin):
    list_display = ["slug", "kind", "owner", "provenance_source", "reviewed"]
    list_filter = ["kind", "provenance_source", "reviewed"]
    search_fields = ["slug", "versions__title"]
    inlines = [VersionInline]


class ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class RecipeIngredientInline(ReadOnlyInline):
    model = RecipeIngredient


class RecipeComponentInline(ReadOnlyInline):
    model = RecipeComponent
    fk_name = "parent"


class PrepStepInline(ReadOnlyInline):
    model = PrepStep
    exclude = ["after"]


@admin.register(RecipeVersion)
class RecipeVersionAdmin(admin.ModelAdmin):
    """Versions are immutable, so the admin only shows them."""

    list_display = ["__str__", "recipe", "household", "created_at"]
    search_fields = ["title", "recipe__slug"]
    inlines = [RecipeIngredientInline, RecipeComponentInline, PrepStepInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(FavoriteRecipe)
class FavoriteRecipeAdmin(admin.ModelAdmin):
    list_display = ["household", "recipe", "created_at"]
