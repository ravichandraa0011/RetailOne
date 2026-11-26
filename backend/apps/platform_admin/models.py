import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan


class PlatformOperatorRole(models.TextChoices):
    PLATFORM_ADMIN = "PLATFORM_ADMIN", "Platform Administrator"
    COMPLIANCE_REVIEWER = "COMPLIANCE_REVIEWER", "Compliance & KYC Reviewer"


class PlatformTargetType(models.TextChoices):
    ORGANIZATION = "ORGANIZATION", "Organization"
    SHOP = "SHOP", "Shop"
    MALL = "MALL", "Mall"
    MERCHANT_KYC = "MERCHANT_KYC", "Seller Merchant KYC"


class PlatformAuditAction(models.TextChoices):
    ORG_SUSPENDED = "ORG_SUSPENDED", "Organization Suspended"
    ORG_REINSTATED = "ORG_REINSTATED", "Organization Reinstated"
    SHOP_SUSPENDED = "SHOP_SUSPENDED", "Shop Suspended"
    SHOP_REINSTATED = "SHOP_REINSTATED", "Shop Reinstated"
    MALL_SUSPENDED = "MALL_SUSPENDED", "Mall Suspended"
    MALL_REINSTATED = "MALL_REINSTATED", "Mall Reinstated"
    KYC_REVIEWED = "KYC_REVIEWED", "Seller KYC Reviewed"


class PlatformOperator(models.Model):
    """
    Explicit platform-level operator assignment decoupled from all tenant organizations, shops, and malls.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="platform_operator",
    )
    role = models.CharField(
        max_length=32,
        choices=PlatformOperatorRole.choices,
        default=PlatformOperatorRole.PLATFORM_ADMIN,
    )
    is_active = models.BooleanField(default=True, db_index=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="granted_platform_operators",
    )
    notes = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "platform_admin_operator"
        verbose_name = "Platform Operator"
        verbose_name_plural = "Platform Operators"
        ordering = ["user__email"]

    def __str__(self):
        return f"{self.user.email} ({self.role}, active={self.is_active})"


class PlatformSuspensionState(models.Model):
    """
    Records the pre-suspension lifecycle status of a suspended Organization, Shop, or Mall
    without altering existing Phase 3/4/11 model schemas so reinstatement restores prior inactive states safely.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    target_type = models.CharField(max_length=32, choices=PlatformTargetType.choices, db_index=True)
    target_id = models.UUIDField(db_index=True)
    prior_status = models.CharField(max_length=32)
    is_active = models.BooleanField(default=True, db_index=True)
    suspended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="platform_suspensions_created",
    )
    reinstated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="platform_suspensions_lifted",
    )
    suspended_at = models.DateTimeField(auto_now_add=True)
    reinstated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "platform_admin_suspension_state"
        constraints = [
            models.UniqueConstraint(
                fields=["target_type", "target_id"],
                name="unique_platform_suspension_state_target",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("prior_status")), 0),
                name="platform_suspension_prior_status_non_blank",
            ),
        ]

    def __str__(self):
        return f"{self.target_type}:{self.target_id} prior={self.prior_status} active={self.is_active}"


class PlatformAuditLogQuerySet(models.QuerySet):
    def update(self, *args, **kwargs):
        raise ValidationError("PlatformAuditLog records are immutable and cannot be updated.")

    def delete(self, *args, **kwargs):
        raise ValidationError("PlatformAuditLog records are immutable and cannot be deleted.")


class PlatformAuditLogManager(models.Manager):
    def get_queryset(self):
        return PlatformAuditLogQuerySet(self.model, using=self._db)


class PlatformAuditLog(models.Model):
    """
    Append-only immutable audit ledger for all platform governance mutations.
    Stores safe operational state snapshots only (never tokens, credentials, bank/card data, or PII secrets).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="platform_audit_logs",
    )
    actor_email = models.CharField(max_length=255)
    action = models.CharField(max_length=48, choices=PlatformAuditAction.choices, db_index=True)
    target_type = models.CharField(max_length=32, choices=PlatformTargetType.choices, db_index=True)
    target_id = models.UUIDField(db_index=True)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="platform_audit_logs",
    )
    reason = models.CharField(max_length=500)
    previous_state = models.JSONField(default=dict)
    new_state = models.JSONField(default=dict)
    request_id = models.CharField(max_length=128, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    objects = PlatformAuditLogManager()

    class Meta:
        db_table = "platform_admin_audit_log"
        verbose_name = "Platform Audit Log"
        verbose_name_plural = "Platform Audit Logs"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["target_type", "target_id"], name="plat_audit_target_idx"),
            models.Index(fields=["organization", "created_at"], name="plat_audit_org_dt_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("reason")), 0),
                name="platform_audit_reason_non_blank",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("actor_email")), 0),
                name="platform_audit_actor_email_non_blank",
            ),
        ]

    def clean(self):
        super().clean()
        if not (self.reason or "").strip():
            raise ValidationError({"reason": "A non-blank governance reason is required."})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("PlatformAuditLog records are immutable and cannot be modified after creation.")
        if not (self.reason or "").strip():
            raise ValidationError({"reason": "A non-blank governance reason is required."})
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("PlatformAuditLog records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.action} {self.target_type}:{self.target_id} by {self.actor_email}"
