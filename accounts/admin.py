from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Household, HouseholdMember, User

admin.site.register(User, UserAdmin)


class HouseholdMemberInline(admin.TabularInline):
    model = HouseholdMember
    extra = 0


@admin.register(Household)
class HouseholdAdmin(admin.ModelAdmin):
    list_display = ["__str__", "owner", "units", "theme", "onboarding_step"]
    inlines = [HouseholdMemberInline]
