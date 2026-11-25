from rest_framework import serializers

from apps.organizations.models import OrganizationMembership
from .models import (
    AssignmentStatus,
    BRANCH_ROLE_LEVEL,
    Branch,
    BranchAccessScope,
    BranchAssignment,
    BranchRole,
    BranchStatus,
    SHOP_ROLE_LEVEL,
    Shop,
    ShopMembership,
    ShopRole,
    ShopType,
)


class ShopSerializer(serializers.ModelSerializer):
    """Read-only representation of a Shop with caller role metadata."""

    organization_name = serializers.CharField(source="organization.name", read_only=True)
    my_shop_role = serializers.SerializerMethodField()
    my_shop_scope = serializers.SerializerMethodField()
    primary_branch_id = serializers.SerializerMethodField()
    branches_count = serializers.SerializerMethodField()

    class Meta:
        model = Shop
        fields = [
            "id",
            "organization",
            "organization_name",
            "name",
            "slug",
            "code",
            "shop_type",
            "description",
            "contact_email",
            "contact_phone",
            "tax_identifier",
            "currency",
            "timezone",
            "is_marketplace_enabled",
            "status",
            "my_shop_role",
            "my_shop_scope",
            "primary_branch_id",
            "branches_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def _get_caller_membership(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return None
        return ShopMembership.objects.filter(
            shop=obj,
            organization_membership__user=request.user,
            status=AssignmentStatus.ACTIVE,
        ).first()

    def get_my_shop_role(self, obj):
        membership = self._get_caller_membership(obj)
        return membership.role if membership else None

    def get_my_shop_scope(self, obj):
        membership = self._get_caller_membership(obj)
        return membership.scope if membership else None

    def get_primary_branch_id(self, obj):
        primary = obj.branches.filter(is_primary=True, status=BranchStatus.ACTIVE).values_list("id", flat=True).first()
        return str(primary) if primary else None

    def get_branches_count(self, obj):
        return obj.branches.exclude(status=BranchStatus.INACTIVE).count()


class ShopCreateSerializer(serializers.Serializer):
    """Input validation for creating a Shop (always starts in PENDING_SETUP)."""

    name = serializers.CharField(max_length=255, required=True)
    code = serializers.CharField(max_length=32, required=True)
    shop_type = serializers.ChoiceField(choices=ShopType.choices, default=ShopType.APPAREL_BOUTIQUE)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    contact_email = serializers.EmailField(required=False, allow_blank=True, default="")
    contact_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    tax_identifier = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")
    currency = serializers.CharField(max_length=3, required=False, default="INR")
    timezone = serializers.CharField(max_length=64, required=False, default="Asia/Kolkata")
    is_marketplace_enabled = serializers.BooleanField(required=False, default=False)
    owner_membership_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs):
        for forbidden in ["status", "slug", "organization", "id"]:
            if forbidden in self.initial_data:
                raise serializers.ValidationError({forbidden: f"Field '{forbidden}' cannot be set directly during creation."})
        return attrs

    def validate_code(self, value):
        normalized = value.strip().upper()
        if not normalized:
            raise serializers.ValidationError("Shop code cannot be blank.")
        return normalized


class ShopUpdateSerializer(serializers.Serializer):
    """Input validation for updating Shop details. Rejects immutable code, slug, and status."""

    name = serializers.CharField(max_length=255, required=False)
    shop_type = serializers.ChoiceField(choices=ShopType.choices, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    contact_email = serializers.EmailField(required=False, allow_blank=True)
    contact_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    tax_identifier = serializers.CharField(max_length=50, required=False, allow_blank=True)
    currency = serializers.CharField(max_length=3, required=False)
    timezone = serializers.CharField(max_length=64, required=False)
    is_marketplace_enabled = serializers.BooleanField(required=False)

    def validate(self, attrs):
        for immutable in ["code", "slug", "organization", "status", "id"]:
            if immutable in self.initial_data:
                raise serializers.ValidationError({immutable: f"Field '{immutable}' is immutable or managed via lifecycle actions."})
        return attrs


class AssignShopOwnerSerializer(serializers.Serializer):
    organization_membership_id = serializers.UUIDField(required=True)


class TransferShopOwnershipSerializer(serializers.Serializer):
    target_organization_membership_id = serializers.UUIDField(required=True)
    demote_current_owner = serializers.BooleanField(required=False, default=False)


class ReactivateShopSerializer(serializers.Serializer):
    primary_branch_id = serializers.UUIDField(required=False, allow_null=True)


class ShopMemberUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrganizationMembership
        fields = ["id", "role", "status"]


class ShopMembershipSerializer(serializers.ModelSerializer):
    user_id = serializers.UUIDField(source="organization_membership.user.id", read_only=True)
    email = serializers.EmailField(source="organization_membership.user.email", read_only=True)
    first_name = serializers.CharField(source="organization_membership.user.first_name", read_only=True)
    last_name = serializers.CharField(source="organization_membership.user.last_name", read_only=True)
    organization_role = serializers.CharField(source="organization_membership.role", read_only=True)

    class Meta:
        model = ShopMembership
        fields = [
            "id",
            "shop",
            "organization_membership",
            "user_id",
            "email",
            "first_name",
            "last_name",
            "organization_role",
            "role",
            "scope",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class AddShopMemberSerializer(serializers.Serializer):
    organization_membership_id = serializers.UUIDField(required=True)
    role = serializers.ChoiceField(choices=ShopRole.choices, default=ShopRole.SHOP_STAFF)
    scope = serializers.ChoiceField(choices=BranchAccessScope.choices, required=False)


class UpdateShopMemberSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=ShopRole.choices, required=False)
    scope = serializers.ChoiceField(choices=BranchAccessScope.choices, required=False)
    status = serializers.ChoiceField(choices=AssignmentStatus.choices, required=False)


class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = [
            "id",
            "shop",
            "name",
            "code",
            "is_primary",
            "phone_number",
            "email",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "postal_code",
            "country",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class BranchCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=True)
    code = serializers.CharField(max_length=32, required=True)
    is_primary = serializers.BooleanField(required=False, default=False)
    phone_number = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    address_line1 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    state = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    country = serializers.CharField(max_length=100, required=False, default="India")
    status = serializers.ChoiceField(choices=BranchStatus.choices, required=False, default=BranchStatus.ACTIVE)

    def validate_code(self, value):
        normalized = value.strip().upper()
        if not normalized:
            raise serializers.ValidationError("Branch code cannot be blank.")
        return normalized


class BranchUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False)
    phone_number = serializers.CharField(max_length=30, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    address_line1 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    state = serializers.CharField(max_length=100, required=False, allow_blank=True)
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    country = serializers.CharField(max_length=100, required=False)
    status = serializers.ChoiceField(choices=BranchStatus.choices, required=False)

    def validate(self, attrs):
        for immutable in ["code", "shop", "is_primary", "id"]:
            if immutable in self.initial_data:
                msg = (
                    "Primary branch must be updated via the set-primary endpoint."
                    if immutable == "is_primary"
                    else f"Field '{immutable}' is immutable."
                )
                raise serializers.ValidationError({immutable: msg})
        return attrs


class BranchAssignmentSerializer(serializers.ModelSerializer):
    user_id = serializers.UUIDField(source="shop_membership.organization_membership.user.id", read_only=True)
    email = serializers.EmailField(source="shop_membership.organization_membership.user.email", read_only=True)
    first_name = serializers.CharField(source="shop_membership.organization_membership.user.first_name", read_only=True)
    last_name = serializers.CharField(source="shop_membership.organization_membership.user.last_name", read_only=True)
    shop_role = serializers.CharField(source="shop_membership.role", read_only=True)
    role = serializers.SerializerMethodField()

    class Meta:
        model = BranchAssignment
        fields = [
            "id",
            "branch",
            "shop_membership",
            "user_id",
            "email",
            "first_name",
            "last_name",
            "shop_role",
            "role",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_role(self, obj):
        shop_level = SHOP_ROLE_LEVEL.get(obj.shop_membership.role, 1)
        branch_level = BRANCH_ROLE_LEVEL.get(obj.role, 1)
        effective_level = min(shop_level, branch_level)
        for role_name, lvl in BRANCH_ROLE_LEVEL.items():
            if lvl == effective_level:
                return role_name
        return BranchRole.BRANCH_VIEWER


class AddBranchStaffSerializer(serializers.Serializer):
    shop_membership_id = serializers.UUIDField(required=True)
    role = serializers.ChoiceField(choices=BranchRole.choices, default=BranchRole.BRANCH_STAFF)


class UpdateBranchStaffSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=BranchRole.choices, required=False)
    status = serializers.ChoiceField(choices=AssignmentStatus.choices, required=False)
