import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan


class SubscriptionStatus(models.TextChoices):
    TRIALING = "TRIALING", "Trialing"
    ACTIVE = "ACTIVE", "Active"
    PAST_DUE = "PAST_DUE", "Past Due"
    SUSPENDED = "SUSPENDED", "Suspended"
    EXPIRED = "EXPIRED", "Expired"
    CANCELLED = "CANCELLED", "Cancelled"


OPEN_SUBSCRIPTION_STATUSES = (
    SubscriptionStatus.TRIALING,
    SubscriptionStatus.ACTIVE,
    SubscriptionStatus.PAST_DUE,
    SubscriptionStatus.SUSPENDED,
)

TERMINAL_SUBSCRIPTION_STATUSES = (
    SubscriptionStatus.EXPIRED,
    SubscriptionStatus.CANCELLED,
)

ALLOWED_SUBSCRIPTION_TRANSITIONS = {
    SubscriptionStatus.TRIALING: {
        SubscriptionStatus.ACTIVE,
        SubscriptionStatus.PAST_DUE,
        SubscriptionStatus.SUSPENDED,
        SubscriptionStatus.EXPIRED,
        SubscriptionStatus.CANCELLED,
    },
    SubscriptionStatus.ACTIVE: {
        SubscriptionStatus.PAST_DUE,
        SubscriptionStatus.SUSPENDED,
        SubscriptionStatus.EXPIRED,
        SubscriptionStatus.CANCELLED,
    },
    SubscriptionStatus.PAST_DUE: {
        SubscriptionStatus.ACTIVE,
        SubscriptionStatus.SUSPENDED,
        SubscriptionStatus.EXPIRED,
        SubscriptionStatus.CANCELLED,
    },
    SubscriptionStatus.SUSPENDED: {
        SubscriptionStatus.ACTIVE,
        SubscriptionStatus.EXPIRED,
        SubscriptionStatus.CANCELLED,
    },
    SubscriptionStatus.EXPIRED: set(),
    SubscriptionStatus.CANCELLED: set(),
}


class SubscriptionPlan(models.Model):
    """
    Configurable SaaS subscription tier defining resource quotas (`None` = unlimited, integer >= 0 = capped).
    No hardcoded commercial billing prices in Phase 12B.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128, unique=True)
    description = models.TextField(blank=True, default="")
    max_shops = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum non-inactive shops per organization. NULL indicates unlimited.",
    )
    max_branches = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum non-inactive branches across the organization's shops. NULL indicates unlimited.",
    )
    max_malls = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum non-inactive malls per organization. NULL indicates unlimited.",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "subscriptions_plan"
        verbose_name = "Subscription Plan"
        verbose_name_plural = "Subscription Plans"
        ordering = ["name", "code"]
        constraints = [
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("code")), 0),
                name="subscriptions_plan_code_non_blank",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("name")), 0),
                name="subscriptions_plan_name_non_blank",
            ),
            models.CheckConstraint(
                condition=Q(max_shops__isnull=True) | Q(max_shops__gte=0),
                name="subscriptions_plan_max_shops_non_neg",
            ),
            models.CheckConstraint(
                condition=Q(max_branches__isnull=True) | Q(max_branches__gte=0),
                name="subscriptions_plan_max_branches_non_neg",
            ),
            models.CheckConstraint(
                condition=Q(max_malls__isnull=True) | Q(max_malls__gte=0),
                name="subscriptions_plan_max_malls_non_neg",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"


class OrganizationSubscription(models.Model):
    """
    Organization-level SaaS subscription assignment & lifecycle history.
    At most one non-terminal (TRIALING/ACTIVE/PAST_DUE/SUSPENDED) subscription may exist
    per organization at a time; historical EXPIRED/CANCELLED rows are never deleted.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.PROTECT,
        related_name="subscriptions",
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name="organization_subscriptions",
    )
    status = models.CharField(
        max_length=20,
        choices=SubscriptionStatus.choices,
        default=SubscriptionStatus.ACTIVE,
        db_index=True,
    )
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True, default="")
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_org_subscriptions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "subscriptions_org_subscription"
        verbose_name = "Organization Subscription"
        verbose_name_plural = "Organization Subscriptions"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["organization", "status"], name="subs_org_status_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["organization"],
                condition=Q(status__in=list(OPEN_SUBSCRIPTION_STATUSES)),
                name="unique_open_subscription_per_org",
            ),
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="subscriptions_org_date_range_valid",
            ),
        ]

    def clean(self):
        super().clean()
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot precede start date."})

    def __str__(self):
        return f"{self.organization.name} -> {self.plan.code} [{self.status}]"
