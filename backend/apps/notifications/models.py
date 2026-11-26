import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan


class NotificationCategory(models.TextChoices):
    ORDER = "ORDER", "Order"
    LEASE = "LEASE", "Lease"
    SUBSCRIPTION = "SUBSCRIPTION", "Subscription"
    GOVERNANCE = "GOVERNANCE", "Governance"
    SYSTEM = "SYSTEM", "System"


class NotificationType(models.TextChoices):
    ORDER_PLACED = "ORDER_PLACED", "Order Placed"
    ORDER_STATUS_CHANGED = "ORDER_STATUS_CHANGED", "Order Status Changed"
    ORDER_CANCELLED = "ORDER_CANCELLED", "Order Cancelled"
    LEASE_REQUESTED = "LEASE_REQUESTED", "Lease Requested"
    LEASE_INVITED = "LEASE_INVITED", "Lease Invited"
    LEASE_APPROVED = "LEASE_APPROVED", "Lease Approved"
    LEASE_REJECTED = "LEASE_REJECTED", "Lease Rejected"
    LEASE_TERMINATED = "LEASE_TERMINATED", "Lease Terminated"
    SUBSCRIPTION_ASSIGNED = "SUBSCRIPTION_ASSIGNED", "Subscription Assigned"
    SUBSCRIPTION_STATUS_CHANGED = "SUBSCRIPTION_STATUS_CHANGED", "Subscription Status Changed"
    SYSTEM_ALERT = "SYSTEM_ALERT", "System Alert"


class NotificationEntityType(models.TextChoices):
    MARKETPLACE_ORDER = "MARKETPLACE_ORDER", "Marketplace Order"
    SHOP_ORDER = "SHOP_ORDER", "Shop Order"
    MALL_LEASE = "MALL_LEASE", "Mall Lease"
    ORGANIZATION_SUBSCRIPTION = "ORGANIZATION_SUBSCRIPTION", "Organization Subscription"
    ORGANIZATION = "ORGANIZATION", "Organization"
    SHOP = "SHOP", "Shop"
    MALL = "MALL", "Mall"


class NotificationRouteKey(models.TextChoices):
    BUYER_ORDER_DETAIL = "BUYER_ORDER_DETAIL", "Marketplace Buyer Order"
    SHOP_ORDERS = "SHOP_ORDERS", "Shop Marketplace Orders"
    SHOP_MALL_LEASES = "SHOP_MALL_LEASES", "Shop Mall Leases"
    MALL_LEASES = "MALL_LEASES", "Mall Leases"
    ORG_SUBSCRIPTION = "ORG_SUBSCRIPTION", "Organization Subscription"
    PLATFORM_GOVERNANCE = "PLATFORM_GOVERNANCE", "Platform Governance"


class Notification(models.Model):
    """
    User-scoped in-app notification with optional tenant organization boundary,
    structured entity link, safe route key metadata, and optional event idempotency key.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notifications",
        help_text="Authoritative tenant organization scope for tenant-scoped notifications; NULL for personal/buyer notices.",
    )
    category = models.CharField(
        max_length=32,
        choices=NotificationCategory.choices,
        db_index=True,
    )
    notification_type = models.CharField(
        max_length=64,
        choices=NotificationType.choices,
        db_index=True,
    )
    title = models.CharField(max_length=160)
    message = models.TextField()
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    entity_type = models.CharField(
        max_length=64,
        choices=NotificationEntityType.choices,
        blank=True,
        default="",
    )
    entity_id = models.UUIDField(null=True, blank=True)
    action_route = models.CharField(
        max_length=64,
        choices=NotificationRouteKey.choices,
        blank=True,
        default="",
    )
    metadata = models.JSONField(default=dict, blank=True)
    dedupe_key = models.CharField(max_length=160, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "notifications_notification"
        verbose_name = "Notification"
        verbose_name_plural = "Notifications"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["recipient", "-created_at"], name="notif_recip_created_idx"),
            models.Index(fields=["recipient", "is_read", "-created_at"], name="notif_recip_read_crt_idx"),
            models.Index(fields=["recipient", "organization", "is_read"], name="notif_recip_org_read_idx"),
            models.Index(fields=["entity_type", "entity_id"], name="notif_entity_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["recipient", "dedupe_key"],
                condition=Q(dedupe_key__isnull=False),
                name="unique_notification_recipient_dedupe_key",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("title")), 0),
                name="notification_title_non_blank",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("message")), 0),
                name="notification_message_non_blank",
            ),
            models.CheckConstraint(
                condition=Q(is_read=False, read_at__isnull=True) | Q(is_read=True, read_at__isnull=False),
                name="notification_read_at_consistency",
            ),
            models.CheckConstraint(
                condition=Q(dedupe_key__isnull=True) | GreaterThan(Length(Trim("dedupe_key")), 0),
                name="notification_dedupe_key_non_blank",
            ),
            models.CheckConstraint(
                condition=(
                    Q(entity_type="", entity_id__isnull=True)
                    | (~Q(entity_type="") & Q(entity_id__isnull=False))
                ),
                name="notification_entity_pair_consistency",
            ),
        ]

    def clean(self):
        super().clean()
        if not (self.title or "").strip():
            raise ValidationError({"title": "Notification title cannot be blank."})
        if not (self.message or "").strip():
            raise ValidationError({"message": "Notification message cannot be blank."})
        if self.is_read and self.read_at is None:
            raise ValidationError({"read_at": "Read notifications must record a read_at timestamp."})
        if not self.is_read and self.read_at is not None:
            raise ValidationError({"read_at": "Unread notifications cannot set read_at."})
        if (self.entity_type == "") != (self.entity_id is None):
            raise ValidationError({"entity_type": "entity_type and entity_id must either both be set or both be omitted."})
        if self.dedupe_key is not None and not str(self.dedupe_key).strip():
            raise ValidationError({"dedupe_key": "dedupe_key must be None or a non-blank string."})
        if not isinstance(self.metadata, dict):
            raise ValidationError({"metadata": "metadata must be a JSON object."})

    def __str__(self):
        state = "READ" if self.is_read else "UNREAD"
        return f"[{state}] {self.notification_type} -> {self.recipient_id}"
