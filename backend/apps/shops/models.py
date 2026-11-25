import uuid
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class ShopStatus(models.TextChoices):
    PENDING_SETUP = "PENDING_SETUP", "Pending Setup"
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"
    SUSPENDED = "SUSPENDED", "Suspended"


class ShopType(models.TextChoices):
    APPAREL_BOUTIQUE = "APPAREL_BOUTIQUE", "Apparel Boutique"
    MULTI_BRAND = "MULTI_BRAND", "Multi-Brand Retail"
    DEPARTMENT_STORE = "DEPARTMENT_STORE", "Department Store"
    WHOLESALE = "WHOLESALE", "Wholesale & Showroom"
    OTHER = "OTHER", "Other"


class BranchStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"
    MAINTENANCE = "MAINTENANCE", "Maintenance"


class ShopRole(models.TextChoices):
    SHOP_OWNER = "SHOP_OWNER", "Shop Owner"
    SHOP_MANAGER = "SHOP_MANAGER", "Shop Manager"
    SHOP_STAFF = "SHOP_STAFF", "Shop Staff"
    SHOP_VIEWER = "SHOP_VIEWER", "Shop Viewer"


class BranchAccessScope(models.TextChoices):
    ALL_BRANCHES = "ALL_BRANCHES", "All Branches"
    ASSIGNED_BRANCHES = "ASSIGNED_BRANCHES", "Assigned Branches Only"


class BranchRole(models.TextChoices):
    BRANCH_MANAGER = "BRANCH_MANAGER", "Branch Manager"
    BRANCH_STAFF = "BRANCH_STAFF", "Branch Staff"
    BRANCH_VIEWER = "BRANCH_VIEWER", "Branch Viewer"


class AssignmentStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    SUSPENDED = "SUSPENDED", "Suspended"
    REMOVED = "REMOVED", "Removed"


SHOP_ROLE_LEVEL = {
    ShopRole.SHOP_VIEWER: 1,
    ShopRole.SHOP_STAFF: 2,
    ShopRole.SHOP_MANAGER: 3,
    ShopRole.SHOP_OWNER: 4,
}

BRANCH_ROLE_LEVEL = {
    BranchRole.BRANCH_VIEWER: 1,
    BranchRole.BRANCH_STAFF: 2,
    BranchRole.BRANCH_MANAGER: 3,
}


class Shop(models.Model):
    """
    Retail merchant storefront owned by exactly one Organization.
    Created in PENDING_SETUP by default; transitions to ACTIVE only via services.activate_shop().
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.CASCADE,
        related_name="shops",
    )
    name = models.CharField(max_length=255, verbose_name="Shop Name")
    slug = models.SlugField(max_length=255, unique=True, db_index=True, verbose_name="Slug")
    code = models.CharField(max_length=32, verbose_name="Shop Code")
    shop_type = models.CharField(
        max_length=32,
        choices=ShopType.choices,
        default=ShopType.APPAREL_BOUTIQUE,
        verbose_name="Shop Type",
    )
    description = models.TextField(blank=True, verbose_name="Description")
    contact_email = models.EmailField(blank=True, verbose_name="Contact Email")
    contact_phone = models.CharField(max_length=30, blank=True, verbose_name="Contact Phone")
    tax_identifier = models.CharField(
        max_length=50,
        blank=True,
        verbose_name="Shop Tax Identifier",
    )
    currency = models.CharField(max_length=3, default="INR", verbose_name="Currency")
    timezone = models.CharField(max_length=64, default="Asia/Kolkata", verbose_name="Timezone")
    is_marketplace_enabled = models.BooleanField(
        default=False,
        help_text="Indicates whether this shop has opted into the RetailOne consumer marketplace.",
    )
    status = models.CharField(
        max_length=20,
        choices=ShopStatus.choices,
        default=ShopStatus.PENDING_SETUP,
        db_index=True,
        verbose_name="Shop Status",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Created At")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Updated At")

    class Meta:
        db_table = "shops_shop"
        verbose_name = "Shop"
        verbose_name_plural = "Shops"
        ordering = ["organization", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "code"],
                name="unique_shop_code_per_org",
            ),
            models.UniqueConstraint(
                fields=["organization", "name"],
                name="unique_shop_name_per_org",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"


class Branch(models.Model):
    """
    Physical or operational store branch belonging to exactly one Shop.
    Enforces single active primary branch constraint at PostgreSQL level.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        Shop,
        on_delete=models.CASCADE,
        related_name="branches",
    )
    name = models.CharField(max_length=255, verbose_name="Branch Name")
    code = models.CharField(max_length=32, verbose_name="Branch Code")
    is_primary = models.BooleanField(
        default=False,
        help_text="Designates the primary branch for this shop. Must be ACTIVE.",
    )
    phone_number = models.CharField(max_length=30, blank=True, verbose_name="Phone Number")
    email = models.EmailField(blank=True, verbose_name="Branch Email")
    address_line1 = models.CharField(max_length=255, blank=True, verbose_name="Address Line 1")
    address_line2 = models.CharField(max_length=255, blank=True, verbose_name="Address Line 2")
    city = models.CharField(max_length=100, blank=True, verbose_name="City")
    state = models.CharField(max_length=100, blank=True, verbose_name="State")
    postal_code = models.CharField(max_length=20, blank=True, verbose_name="Postal Code")
    country = models.CharField(max_length=100, default="India", verbose_name="Country")
    status = models.CharField(
        max_length=20,
        choices=BranchStatus.choices,
        default=BranchStatus.ACTIVE,
        db_index=True,
        verbose_name="Branch Status",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Created At")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Updated At")

    class Meta:
        db_table = "shops_branch"
        verbose_name = "Branch"
        verbose_name_plural = "Branches"
        ordering = ["shop", "-is_primary", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "code"],
                name="unique_branch_code_per_shop",
            ),
            models.UniqueConstraint(
                fields=["shop", "name"],
                name="unique_branch_name_per_shop",
            ),
            models.UniqueConstraint(
                fields=["shop"],
                condition=Q(is_primary=True),
                name="unique_primary_branch_per_shop",
            ),
            models.CheckConstraint(
                condition=Q(is_primary=False) | Q(status=BranchStatus.ACTIVE),
                name="primary_branch_must_be_active",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code} / {self.name}"


class ShopMembership(models.Model):
    """
    Shop-scoped membership linking an existing OrganizationMembership to a Shop.
    Reuses OrganizationMembership without duplicating user identity or org enrollment.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        Shop,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    organization_membership = models.ForeignKey(
        "organizations.OrganizationMembership",
        on_delete=models.CASCADE,
        related_name="shop_memberships",
    )
    role = models.CharField(
        max_length=20,
        choices=ShopRole.choices,
        default=ShopRole.SHOP_STAFF,
        verbose_name="Shop Role",
    )
    scope = models.CharField(
        max_length=24,
        choices=BranchAccessScope.choices,
        default=BranchAccessScope.ASSIGNED_BRANCHES,
        verbose_name="Branch Access Scope",
    )
    status = models.CharField(
        max_length=20,
        choices=AssignmentStatus.choices,
        default=AssignmentStatus.ACTIVE,
        verbose_name="Membership Status",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Created At")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Updated At")

    class Meta:
        db_table = "shops_membership"
        verbose_name = "Shop Membership"
        verbose_name_plural = "Shop Memberships"
        ordering = ["shop", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "organization_membership"],
                name="unique_shop_org_membership",
            )
        ]

    def clean(self):
        super().clean()
        if (
            self.shop_id
            and self.organization_membership_id
            and self.organization_membership.organization_id != self.shop.organization_id
        ):
            raise ValidationError(
                "Organization membership must belong to the same organization as the shop."
            )
        if self.role == ShopRole.SHOP_OWNER and self.scope != BranchAccessScope.ALL_BRANCHES:
            raise ValidationError("Shop Owners must always have ALL_BRANCHES access scope.")

    def __str__(self):
        return f"{self.organization_membership.user.email} - {self.shop.name} ({self.role})"


class BranchAssignment(models.Model):
    """
    Branch-specific role assignment attached to a ShopMembership.
    Strictly restrictive: never grants permissions exceeding the linked ShopMembership role.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    branch = models.ForeignKey(
        Branch,
        on_delete=models.CASCADE,
        related_name="staff_assignments",
    )
    shop_membership = models.ForeignKey(
        ShopMembership,
        on_delete=models.CASCADE,
        related_name="branch_assignments",
    )
    role = models.CharField(
        max_length=20,
        choices=BranchRole.choices,
        default=BranchRole.BRANCH_STAFF,
        verbose_name="Branch Role",
    )
    status = models.CharField(
        max_length=20,
        choices=AssignmentStatus.choices,
        default=AssignmentStatus.ACTIVE,
        verbose_name="Assignment Status",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Created At")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Updated At")

    class Meta:
        db_table = "shops_branch_assignment"
        verbose_name = "Branch Assignment"
        verbose_name_plural = "Branch Assignments"
        ordering = ["branch", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "shop_membership"],
                name="unique_branch_shop_membership",
            )
        ]

    def clean(self):
        super().clean()
        if (
            self.branch_id
            and self.shop_membership_id
            and self.branch.shop_id != self.shop_membership.shop_id
        ):
            raise ValidationError(
                "Branch assignment must link a branch and shop membership from the same shop."
            )
        if self.shop_membership_id:
            max_level = SHOP_ROLE_LEVEL.get(self.shop_membership.role, 0)
            req_level = BRANCH_ROLE_LEVEL.get(self.role, 0)
            if req_level > max_level:
                raise ValidationError(
                    "Branch role cannot exceed the user's ShopMembership role ceiling."
                )

    def __str__(self):
        return f"{self.shop_membership.organization_membership.user.email} - {self.branch.name} ({self.role})"
