import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan
from django.utils.text import slugify


class MallStatus(models.TextChoices):
    PENDING_SETUP = "PENDING_SETUP", "Pending Setup"
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"
    SUSPENDED = "SUSPENDED", "Suspended"


class MallUnitStatus(models.TextChoices):
    VACANT = "VACANT", "Vacant"
    OCCUPIED = "OCCUPIED", "Occupied"
    MAINTENANCE = "MAINTENANCE", "Maintenance"


class MallRole(models.TextChoices):
    MALL_ADMIN = "MALL_ADMIN", "Mall Administrator"
    LEASING_MANAGER = "LEASING_MANAGER", "Leasing Manager"
    MALL_STAFF = "MALL_STAFF", "Mall Staff"
    MALL_VIEWER = "MALL_VIEWER", "Mall Viewer"


class MallMembershipStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    SUSPENDED = "SUSPENDED", "Suspended"
    REMOVED = "REMOVED", "Removed"


class MallLeaseStatus(models.TextChoices):
    """
    Occupancy lease lifecycle (metadata-only in Phase 11, no automated billing).

    Pending states (`REQUESTED`, `INVITED`) do NOT mark a unit `OCCUPIED` and do NOT reserve it:
    - `INVITED` is unique per unit (`unique_pending_invite_per_mall_unit`) so a mall cannot
      simultaneously promise the same unit to multiple tenants.
    - Multiple branches may submit separate `REQUESTED` inquiries on a vacant unit (at most one
      open request/invite per `(unit, branch)` via `unique_pending_lease_per_unit_branch`).
    - Only transition to `ACTIVE` occupies the unit (`unique_active_lease_per_mall_unit`).
    """

    REQUESTED = "REQUESTED", "Requested by Shop"
    INVITED = "INVITED", "Invited by Mall"
    ACTIVE = "ACTIVE", "Active"
    REJECTED = "REJECTED", "Rejected"
    CANCELLED = "CANCELLED", "Cancelled"
    TERMINATED = "TERMINATED", "Terminated"
    EXPIRED = "EXPIRED", "Expired"


class Mall(models.Model):
    """
    Physical shopping mall or retail center operated by an Organization.
    Per ADR 04, Mall entities and operators never gain access to occupying shops'
    private SaaS catalogs, costs, margins, POS sales, or stock levels.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.PROTECT,
        related_name="malls",
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True, db_index=True)
    code = models.CharField(max_length=32)
    description = models.TextField(blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    contact_phone = models.CharField(max_length=30, blank=True, default="")
    address_line1 = models.CharField(max_length=255, blank=True, default="")
    address_line2 = models.CharField(max_length=255, blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    state = models.CharField(max_length=100, blank=True, default="")
    postal_code = models.CharField(max_length=20, blank=True, default="")
    country = models.CharField(max_length=100, default="India")
    timezone = models.CharField(max_length=64, default="Asia/Kolkata")
    operating_hours = models.CharField(max_length=255, blank=True, default="")
    is_public_directory_enabled = models.BooleanField(default=True)
    status = models.CharField(
        max_length=20,
        choices=MallStatus.choices,
        default=MallStatus.PENDING_SETUP,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "malls_mall"
        verbose_name = "Mall"
        verbose_name_plural = "Malls"
        ordering = ["organization", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "code"],
                name="unique_mall_code_per_org",
            ),
            models.UniqueConstraint(
                fields=["organization", "name"],
                name="unique_mall_name_per_org",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("code")), 0),
                name="mall_code_non_blank",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("name")), 0),
                name="mall_name_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.name) or "mall"
            slug = base_slug
            counter = 1
            while Mall.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code})"


class MallFloor(models.Model):
    """Physical floor/level inside a Mall (e.g., LG, G, 1F, 2F)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    mall = models.ForeignKey(
        Mall,
        on_delete=models.CASCADE,
        related_name="floors",
    )
    code = models.CharField(max_length=16)
    name = models.CharField(max_length=100)
    level_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "malls_floor"
        verbose_name = "Mall Floor"
        verbose_name_plural = "Mall Floors"
        ordering = ["mall", "level_order", "code"]
        constraints = [
            models.UniqueConstraint(
                fields=["mall", "code"],
                name="unique_floor_code_per_mall",
            ),
            models.UniqueConstraint(
                fields=["mall", "name"],
                name="unique_floor_name_per_mall",
            ),
            # Supports composite same-mall FK enforcement from MallUnit -> MallFloor
            models.UniqueConstraint(
                fields=["id", "mall"],
                name="unique_floor_id_mall",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("code")), 0),
                name="mall_floor_code_non_blank",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("name")), 0),
                name="mall_floor_name_non_blank",
            ),
        ]

    def __str__(self):
        return f"{self.mall.code} / {self.code} ({self.name})"


class MallUnit(models.Model):
    """Discrete physical retail unit on a specific floor inside a Mall."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    mall = models.ForeignKey(
        Mall,
        on_delete=models.PROTECT,
        related_name="units",
    )
    floor = models.ForeignKey(
        MallFloor,
        on_delete=models.PROTECT,
        related_name="units",
    )
    unit_number = models.CharField(max_length=32)
    zone_label = models.CharField(max_length=64, blank=True, default="")
    area_sqft = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=MallUnitStatus.choices,
        default=MallUnitStatus.VACANT,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "malls_unit"
        verbose_name = "Mall Unit"
        verbose_name_plural = "Mall Units"
        ordering = ["mall", "floor__level_order", "unit_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["mall", "unit_number"],
                name="unique_unit_number_per_mall",
            ),
            # Supports composite same-mall FK enforcement from MallLease -> MallUnit
            models.UniqueConstraint(
                fields=["id", "mall"],
                name="unique_unit_id_mall",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("unit_number")), 0),
                name="mall_unit_number_non_blank",
            ),
            models.CheckConstraint(
                condition=Q(area_sqft__isnull=True) | Q(area_sqft__gt=0),
                name="mall_unit_area_positive_if_set",
            ),
        ]

    def clean(self):
        super().clean()
        if self.mall_id and self.floor_id and self.floor.mall_id != self.mall_id:
            raise ValidationError("MallUnit floor must belong to the same Mall.")

    def __str__(self):
        return f"{self.mall.code} / Unit {self.unit_number} ({self.status})"


class MallMembership(models.Model):
    """
    Mall-scoped operator membership linking an OrganizationMembership to a Mall.
    Grants access strictly to mall topology, leases, and directory metadata (never shop SaaS internals).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    mall = models.ForeignKey(
        Mall,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    organization_membership = models.ForeignKey(
        "organizations.OrganizationMembership",
        on_delete=models.CASCADE,
        related_name="mall_memberships",
    )
    role = models.CharField(
        max_length=24,
        choices=MallRole.choices,
        default=MallRole.MALL_STAFF,
    )
    status = models.CharField(
        max_length=20,
        choices=MallMembershipStatus.choices,
        default=MallMembershipStatus.ACTIVE,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "malls_membership"
        verbose_name = "Mall Membership"
        verbose_name_plural = "Mall Memberships"
        ordering = ["mall", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["mall", "organization_membership"],
                name="unique_mall_org_membership",
            ),
        ]

    def clean(self):
        super().clean()
        if (
            self.mall_id
            and self.organization_membership_id
            and self.organization_membership.organization_id != self.mall.organization_id
        ):
            raise ValidationError(
                "Organization membership must belong to the same organization as the mall."
            )

    def __str__(self):
        return f"{self.organization_membership.user.email} - {self.mall.name} ({self.role})"


class MallLease(models.Model):
    """
    Contractual physical occupancy relationship linking a tenant Shop Branch to a MallUnit.
    Metadata-only in Phase 11 (no rent invoicing or automated payment collection).

    Invariants:
    - Each MallUnit may have at most one ACTIVE lease (PostgreSQL partial unique constraint).
    - Each MallUnit may have at most one pending INVITED lease (PostgreSQL partial unique constraint).
    - Each (unit, branch) pair may have at most one pending REQUESTED/INVITED lease (PostgreSQL partial unique constraint).
    - Unit must belong to the specified Mall (clean() + PostgreSQL composite FK constraint).
    - Branch must belong to the specified Shop (clean() + Phase 11B service validation).
    - One physical Branch may hold ACTIVE leases in at most one Mall at a time, while allowed
      to occupy multiple units within that same Mall (clean() + Phase 11B locked service validation).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lease_number = models.CharField(max_length=32, unique=True)
    mall = models.ForeignKey(
        Mall,
        on_delete=models.PROTECT,
        related_name="leases",
    )
    unit = models.ForeignKey(
        MallUnit,
        on_delete=models.PROTECT,
        related_name="leases",
    )
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="mall_leases",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="mall_leases",
    )
    status = models.CharField(
        max_length=20,
        choices=MallLeaseStatus.choices,
        default=MallLeaseStatus.REQUESTED,
        db_index=True,
    )
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    directory_name_snapshot = models.CharField(max_length=255, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="requested_mall_leases",
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="invited_mall_leases",
    )
    approved_by_mall_at = models.DateTimeField(null=True, blank=True)
    approved_by_shop_at = models.DateTimeField(null=True, blank=True)
    terminated_at = models.DateTimeField(null=True, blank=True)
    termination_reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "malls_lease"
        verbose_name = "Mall Lease"
        verbose_name_plural = "Mall Leases"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["mall", "status"], name="malls_lease_mall_st_idx"),
            models.Index(fields=["shop", "status"], name="malls_lease_shop_st_idx"),
            models.Index(fields=["branch", "status"], name="malls_lease_branch_st_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["unit"],
                condition=Q(status=MallLeaseStatus.ACTIVE),
                name="unique_active_lease_per_mall_unit",
            ),
            models.UniqueConstraint(
                fields=["unit"],
                condition=Q(status=MallLeaseStatus.INVITED),
                name="unique_pending_invite_per_mall_unit",
            ),
            models.UniqueConstraint(
                fields=["unit", "branch"],
                condition=Q(status__in=[MallLeaseStatus.REQUESTED, MallLeaseStatus.INVITED]),
                name="unique_pending_lease_per_unit_branch",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("lease_number")), 0),
                name="mall_lease_number_non_blank",
            ),
            models.CheckConstraint(
                condition=Q(start_date__isnull=True) | Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="mall_lease_date_range_valid",
            ),
        ]

    def clean(self):
        super().clean()
        if self.mall_id and self.unit_id and self.unit.mall_id != self.mall_id:
            raise ValidationError("MallLease unit must belong to the specified Mall.")
        if self.shop_id and self.branch_id and self.branch.shop_id != self.shop_id:
            raise ValidationError("MallLease branch must belong to the specified Shop.")
        if self.status == MallLeaseStatus.ACTIVE and self.branch_id and self.mall_id:
            conflicting = (
                MallLease.objects.filter(branch_id=self.branch_id, status=MallLeaseStatus.ACTIVE)
                .exclude(pk=self.pk)
                .exclude(mall_id=self.mall_id)
                .exists()
            )
            if conflicting:
                raise ValidationError(
                    "One physical Branch may hold active leases in only one Mall at a time."
                )

    def __str__(self):
        return f"{self.lease_number}: {self.shop.code}/{self.branch.code} -> {self.mall.code}:{self.unit.unit_number} [{self.status}]"


class MallOperationScope(models.TextChoices):
    MALL = "MALL", "Mall"
    SHOP = "SHOP", "Shop"


class MallOperationType(models.TextChoices):
    LEASE_INVITE = "LEASE_INVITE", "Lease Invite by Mall"
    LEASE_REQUEST = "LEASE_REQUEST", "Lease Request by Shop"
    LEASE_APPROVE = "LEASE_APPROVE", "Lease Approve by Mall"
    LEASE_ACCEPT = "LEASE_ACCEPT", "Lease Accept by Shop"
    LEASE_REJECT = "LEASE_REJECT", "Lease Reject"
    LEASE_TERMINATE = "LEASE_TERMINATE", "Lease Terminate or Vacate"


class MallLeaseCounter(models.Model):
    """Locked singleton counter allocating deterministic lease numbers."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    next_seq = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "malls_lease_counter"
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="malls_lease_counter_singleton"),
            models.CheckConstraint(condition=Q(next_seq__gte=1), name="malls_lease_counter_positive"),
        ]


class MallOperation(models.Model):
    """Persisted idempotency envelope for mall and shop lease workflows."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope_type = models.CharField(max_length=16, choices=MallOperationScope.choices)
    scope_id = models.UUIDField(db_index=True)
    operation_type = models.CharField(max_length=24, choices=MallOperationType.choices, db_index=True)
    idempotency_key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    is_finalized = models.BooleanField(default=False, db_index=True)
    response_status = models.PositiveSmallIntegerField(default=200)
    response_payload = models.JSONField(default=dict)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="mall_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "malls_operation"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["scope_type", "scope_id", "idempotency_key"],
                name="unique_mall_op_idempotency",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("idempotency_key")), 0),
                name="mall_op_idempotency_key_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("MallOperation records are immutable and cannot be updated via save().")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("MallOperation records are immutable and cannot be deleted.")
