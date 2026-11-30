"""Platform Super Admin edits income-tax rules here (Django admin)."""

from django.contrib import admin

from apps.statutory.admin import RuleAdmin

from .models import DeductionGroup, DeductionHead, TaxRegime, TaxSlab, TaxSurcharge


class SlabInline(admin.TabularInline):
    model = TaxSlab
    extra = 0


class SurchargeInline(admin.TabularInline):
    model = TaxSurcharge
    extra = 0


@admin.register(TaxRegime)
class TaxRegimeAdmin(RuleAdmin):
    """Editing slabs inline saves the regime too, which bumps its version."""

    inlines = [SlabInline, SurchargeInline]
    list_filter = ("fy_start_year", "code", "verified_on")
    list_display = (
        "fy_start_year",
        "code",
        "act_label",
        "standard_deduction",
        "rebate_income_ceiling",
        "is_default",
        "version",
        "verified_on",
    )


@admin.register(DeductionGroup)
class DeductionGroupAdmin(RuleAdmin):
    list_filter = ("fy_start_year", "verified_on")
    list_display = ("fy_start_year", "code", "label", "max_amount", "version", "verified_on")


@admin.register(DeductionHead)
class DeductionHeadAdmin(RuleAdmin):
    list_filter = ("fy_start_year", "kind", "verified_on")
    list_display = (
        "fy_start_year",
        "code",
        "name",
        "section_label",
        "kind",
        "max_amount",
        "group",
        "version",
        "verified_on",
    )
