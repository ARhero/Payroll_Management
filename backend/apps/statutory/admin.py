"""Platform Super Admin edits statutory rules here (Django admin)."""

from typing import Any

from django.contrib import admin, messages
from django.http import HttpRequest

from .models import ESIRule, LWFRule, PFRule, PTSlab, WageDefinitionRule

BANNER = (
    "Verify rates before production use: every row without a 'verified on' date was seeded "
    "from defaults and must be checked against the current official notification."
)


class RuleAdmin(admin.ModelAdmin):
    readonly_fields = ("version", "updated_at")
    actions = ["mark_verified"]

    def changelist_view(self, request: HttpRequest, extra_context: Any = None) -> Any:
        if self.model.objects.filter(verified_on__isnull=True).exists():
            messages.warning(request, BANNER)
        return super().changelist_view(request, extra_context)

    @admin.action(description="Mark selected rules as verified today")
    def mark_verified(self, request: HttpRequest, queryset: Any) -> None:
        from django.utils import timezone

        for rule in queryset:
            rule.verified_on = timezone.localdate()
            rule.verified_by = request.user
            rule.save()


@admin.register(PFRule)
class PFRuleAdmin(RuleAdmin):
    list_filter = ("verified_on",)
    list_display = (
        "effective_from",
        "effective_to",
        "employee_rate",
        "wage_ceiling",
        "version",
        "verified_on",
    )


@admin.register(ESIRule)
class ESIRuleAdmin(RuleAdmin):
    list_filter = ("verified_on",)
    list_display = (
        "effective_from",
        "effective_to",
        "employee_rate",
        "employer_rate",
        "wage_ceiling",
        "version",
        "verified_on",
    )


@admin.register(PTSlab)
class PTSlabAdmin(RuleAdmin):
    list_display = (
        "state",
        "gender",
        "basis",
        "wage_from",
        "wage_to",
        "amount",
        "effective_from",
        "version",
        "verified_on",
    )
    list_filter = ("state", "verified_on")


@admin.register(LWFRule)
class LWFRuleAdmin(RuleAdmin):
    list_display = (
        "state",
        "wage_from",
        "wage_to",
        "basis",
        "employee_value",
        "employer_value",
        "deduction_months",
        "version",
        "verified_on",
    )
    list_filter = ("state", "verified_on")


@admin.register(WageDefinitionRule)
class WageDefinitionRuleAdmin(RuleAdmin):
    list_filter = ("verified_on",)
    list_display = (
        "effective_from",
        "effective_to",
        "exclusion_cap_percent",
        "version",
        "verified_on",
    )
