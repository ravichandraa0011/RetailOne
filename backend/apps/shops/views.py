import uuid
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.organizations.models import MembershipStatus, OrganizationMembership, OrganizationRole
from apps.organizations.permissions import IsOrganizationMember, get_active_membership
from . import services
from .models import (
    AssignmentStatus,
    Branch,
    BranchAccessScope,
    BranchAssignment,
    BranchRole,
    BranchStatus,
    Shop,
    ShopMembership,
    ShopRole,
    ShopStatus,
)
from .permissions import (
    CanAccessBranch,
    CanAccessShop,
    CanManageBranch,
    CanManageShop,
    IsShopOrOrgOwner,
)
from .serializers import (
    AddBranchStaffSerializer,
    AddShopMemberSerializer,
    AssignShopOwnerSerializer,
    BranchAssignmentSerializer,
    BranchCreateSerializer,
    BranchSerializer,
    BranchUpdateSerializer,
    ReactivateShopSerializer,
    ShopCreateSerializer,
    ShopMembershipSerializer,
    ShopSerializer,
    ShopUpdateSerializer,
    TransferShopOwnershipSerializer,
    UpdateBranchStaffSerializer,
    UpdateShopMemberSerializer,
)


def _enforce_optional_org_header(request, expected_org_id):
    org_header = request.headers.get("X-Organization-ID")
    if org_header and str(org_header) != str(expected_org_id):
        raise PermissionDenied("X-Organization-ID header does not match target organization.")


def _visible_shops_q(user, admin_org_ids, org_mem=None):
    """
    Matches CanAccessShop authorization policy cleanly:
    - Org OWNER / ADMIN: all statuses in their admin orgs
    - SHOP_OWNER: all statuses on their assigned shop
    - ALL_BRANCHES SHOP_MANAGER: ACTIVE and PENDING_SETUP only
    - ASSIGNED_BRANCHES SHOP_MANAGER, SHOP_STAFF, SHOP_VIEWER: ACTIVE only
    """
    mem_filter = (
        {"memberships__organization_membership": org_mem}
        if org_mem is not None
        else {
            "memberships__organization_membership__user": user,
            "memberships__organization_membership__status": MembershipStatus.ACTIVE,
        }
    )
    return (
        Q(organization_id__in=admin_org_ids)
        | Q(
            memberships__status=AssignmentStatus.ACTIVE,
            memberships__role=ShopRole.SHOP_OWNER,
            **mem_filter,
        )
        | Q(
            status__in=[ShopStatus.ACTIVE, ShopStatus.PENDING_SETUP],
            memberships__status=AssignmentStatus.ACTIVE,
            memberships__role=ShopRole.SHOP_MANAGER,
            memberships__scope=BranchAccessScope.ALL_BRANCHES,
            **mem_filter,
        )
        | Q(
            status=ShopStatus.ACTIVE,
            memberships__status=AssignmentStatus.ACTIVE,
            **mem_filter,
        )
    )


class OrganizationShopListCreateView(APIView):
    """
    List shops belonging to an organization or create a new shop in PENDING_SETUP.
    GET /api/v1/organizations/<pk>/shops/
    POST /api/v1/organizations/<pk>/shops/
    """

    permission_classes = [IsAuthenticated, IsOrganizationMember]

    def get(self, request, pk):
        _enforce_optional_org_header(request, pk)
        org_mem = request.membership
        admin_org_ids = [org_mem.organization_id] if org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] else []
        qs = (
            Shop.objects.filter(organization_id=pk)
            .filter(_visible_shops_q(request.user, admin_org_ids, org_mem=org_mem))
            .select_related("organization")
        )

        serializer = ShopSerializer(qs.distinct(), many=True, context={"request": request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request, pk):
        _enforce_optional_org_header(request, pk)
        serializer = ShopCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        owner_membership_id = serializer.validated_data.pop("owner_membership_id", None)
        shop = services.create_shop(
            organization_id=pk,
            actor=request.user,
            validated_data=serializer.validated_data,
            owner_membership_id=owner_membership_id,
        )
        return Response(
            ShopSerializer(shop, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class ShopListView(APIView):
    """
    List all accessible shops across active organizations.
    GET /api/v1/shops/?organization_id=<uuid>
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        org_filter = request.query_params.get("organization_id")
        org_header = request.headers.get("X-Organization-ID")

        if org_filter and org_header and str(org_filter) != str(org_header):
            raise PermissionDenied("X-Organization-ID header contradicts requested organization_id filter.")

        target_org = org_filter or org_header
        if target_org:
            try:
                uuid.UUID(str(target_org))
            except ValueError:
                raise ValidationError({"organization_id": "Invalid organization UUID."})
            mem = get_active_membership(request.user, target_org)
            if not mem:
                raise PermissionDenied("You do not hold active membership in the specified organization.")
            admin_org_ids = [mem.organization_id] if mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] else []
            qs = Shop.objects.filter(organization_id=mem.organization_id).filter(
                _visible_shops_q(request.user, admin_org_ids, org_mem=mem)
            )
        else:
            active_mems = OrganizationMembership.objects.filter(
                user=request.user,
                status=MembershipStatus.ACTIVE,
                organization__is_active=True,
            )
            admin_org_ids = list(
                active_mems.filter(role__in=[OrganizationRole.OWNER, OrganizationRole.ADMIN]).values_list(
                    "organization_id", flat=True
                )
            )
            qs = Shop.objects.filter(organization__is_active=True).filter(
                _visible_shops_q(request.user, admin_org_ids)
            )

        shops = qs.select_related("organization").distinct()
        return Response(
            ShopSerializer(shops, many=True, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class ShopDetailView(APIView):
    """
    Retrieve or update a Shop.
    GET /api/v1/shops/<shop_id>/
    PATCH /api/v1/shops/<shop_id>/
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), CanAccessShop()]
        return [IsAuthenticated(), CanManageShop()]

    def get(self, request, shop_id):
        return Response(
            ShopSerializer(request.shop, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    def patch(self, request, shop_id):
        serializer = ShopUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = services.update_shop_details(shop_id, request.user, serializer.validated_data)
        return Response(
            ShopSerializer(updated, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class ShopAssignOwnerView(APIView):
    """POST /api/v1/shops/<shop_id>/assign-owner/"""

    permission_classes = [IsAuthenticated, IsShopOrOrgOwner]

    def post(self, request, shop_id):
        serializer = AssignShopOwnerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = services.assign_shop_owner(
            shop_id=shop_id,
            actor=request.user,
            target_org_membership_id=serializer.validated_data["organization_membership_id"],
        )
        return Response(ShopMembershipSerializer(membership).data, status=status.HTTP_200_OK)


class ShopActivateView(APIView):
    """POST /api/v1/shops/<shop_id>/activate/"""

    permission_classes = [IsAuthenticated, IsShopOrOrgOwner]

    def post(self, request, shop_id):
        shop = services.activate_shop(shop_id=shop_id, actor=request.user)
        return Response(ShopSerializer(shop, context={"request": request}).data, status=status.HTTP_200_OK)


class ShopDeactivateView(APIView):
    """POST /api/v1/shops/<shop_id>/deactivate/"""

    permission_classes = [IsAuthenticated, IsShopOrOrgOwner]

    def post(self, request, shop_id):
        shop = services.deactivate_shop(shop_id=shop_id, actor=request.user)
        return Response(ShopSerializer(shop, context={"request": request}).data, status=status.HTTP_200_OK)


class ShopReactivateView(APIView):
    """POST /api/v1/shops/<shop_id>/reactivate/"""

    permission_classes = [IsAuthenticated, IsShopOrOrgOwner]

    def post(self, request, shop_id):
        serializer = ReactivateShopSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shop = services.reactivate_shop(
            shop_id=shop_id,
            actor=request.user,
            primary_branch_id=serializer.validated_data.get("primary_branch_id"),
        )
        return Response(ShopSerializer(shop, context={"request": request}).data, status=status.HTTP_200_OK)


class ShopTransferOwnershipView(APIView):
    """POST /api/v1/shops/<shop_id>/transfer-ownership/"""

    permission_classes = [IsAuthenticated, IsShopOrOrgOwner]

    def post(self, request, shop_id):
        serializer = TransferShopOwnershipSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = services.transfer_shop_ownership(
            shop_id=shop_id,
            actor=request.user,
            target_org_membership_id=serializer.validated_data["target_organization_membership_id"],
            demote_current_owner=serializer.validated_data.get("demote_current_owner", False),
        )
        return Response(ShopMembershipSerializer(membership).data, status=status.HTTP_200_OK)


class ShopMemberListCreateView(APIView):
    """
    List or assign shop members.
    GET /api/v1/shops/<shop_id>/members/
    POST /api/v1/shops/<shop_id>/members/
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), CanAccessShop()]
        return [IsAuthenticated(), CanManageShop()]

    def get(self, request, shop_id):
        org_mem = request.org_membership
        shop_mem = request.shop_membership
        is_mgmt = org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] or (
            shop_mem
            and (
                shop_mem.role == ShopRole.SHOP_OWNER
                or (
                    shop_mem.role == ShopRole.SHOP_MANAGER
                    and shop_mem.scope == BranchAccessScope.ALL_BRANCHES
                )
            )
        )

        qs = ShopMembership.objects.filter(shop_id=shop_id).select_related("organization_membership__user")
        if is_mgmt:
            qs = qs.exclude(status=AssignmentStatus.REMOVED)
        else:
            qs = qs.filter(status=AssignmentStatus.ACTIVE)

        return Response(ShopMembershipSerializer(qs, many=True).data, status=status.HTTP_200_OK)

    def post(self, request, shop_id):
        serializer = AddShopMemberSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = services.assign_shop_member(
            shop_id=shop_id,
            actor=request.user,
            target_org_membership_id=serializer.validated_data["organization_membership_id"],
            role=serializer.validated_data["role"],
            scope=serializer.validated_data.get("scope"),
        )
        return Response(ShopMembershipSerializer(membership).data, status=status.HTTP_201_CREATED)


class ShopMemberDetailView(APIView):
    """
    Retrieve, update, or remove a shop member.
    GET, PATCH, DELETE /api/v1/shops/<shop_id>/members/<member_id>/
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), CanAccessShop()]
        return [IsAuthenticated(), CanManageShop()]

    def get(self, request, shop_id, member_id):
        org_mem = request.org_membership
        shop_mem = request.shop_membership
        is_mgmt = org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] or (
            shop_mem
            and (
                shop_mem.role == ShopRole.SHOP_OWNER
                or (
                    shop_mem.role == ShopRole.SHOP_MANAGER
                    and shop_mem.scope == BranchAccessScope.ALL_BRANCHES
                )
            )
        )
        member = get_object_or_404(
            ShopMembership.objects.select_related("organization_membership__user"),
            pk=member_id,
            shop_id=shop_id,
        )
        if not is_mgmt and member.status != AssignmentStatus.ACTIVE:
            raise PermissionDenied("You do not have permission to view inactive shop memberships.")
        return Response(ShopMembershipSerializer(member).data, status=status.HTTP_200_OK)

    def patch(self, request, shop_id, member_id):
        serializer = UpdateShopMemberSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = services.update_shop_member(
            shop_id=shop_id,
            member_id=member_id,
            actor=request.user,
            data=serializer.validated_data,
        )
        return Response(ShopMembershipSerializer(updated).data, status=status.HTTP_200_OK)

    def delete(self, request, shop_id, member_id):
        services.remove_shop_member(shop_id=shop_id, member_id=member_id, actor=request.user)
        return Response({"message": "Shop member removed successfully."}, status=status.HTTP_200_OK)


class BranchListCreateView(APIView):
    """
    List branches (scoped to caller access) or create a branch.
    GET /api/v1/shops/<shop_id>/branches/
    POST /api/v1/shops/<shop_id>/branches/
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), CanAccessShop()]
        return [IsAuthenticated(), CanManageShop()]

    def get(self, request, shop_id):
        org_mem = request.org_membership
        shop_mem = request.shop_membership
        qs = Branch.objects.filter(shop_id=shop_id)

        if org_mem.role not in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
            if shop_mem.scope == BranchAccessScope.ASSIGNED_BRANCHES:
                qs = qs.filter(
                    staff_assignments__shop_membership=shop_mem,
                    staff_assignments__status=AssignmentStatus.ACTIVE,
                )
            if shop_mem.role not in [ShopRole.SHOP_OWNER, ShopRole.SHOP_MANAGER]:
                qs = qs.exclude(status=BranchStatus.INACTIVE)

        return Response(BranchSerializer(qs.distinct(), many=True).data, status=status.HTTP_200_OK)

    def post(self, request, shop_id):
        serializer = BranchCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch = services.create_branch(
            shop_id=shop_id,
            actor=request.user,
            validated_data=serializer.validated_data,
        )
        return Response(BranchSerializer(branch).data, status=status.HTTP_201_CREATED)


class BranchDetailView(APIView):
    """
    Retrieve, update, or deactivate a Branch.
    GET, PATCH, DELETE /api/v1/shops/<shop_id>/branches/<branch_id>/
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), CanAccessBranch()]
        return [IsAuthenticated(), CanManageBranch()]

    def get(self, request, shop_id, branch_id):
        return Response(BranchSerializer(request.branch).data, status=status.HTTP_200_OK)

    def patch(self, request, shop_id, branch_id):
        serializer = BranchUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = services.update_branch(
            shop_id=shop_id,
            branch_id=branch_id,
            actor=request.user,
            validated_data=serializer.validated_data,
        )
        return Response(BranchSerializer(updated).data, status=status.HTTP_200_OK)

    def delete(self, request, shop_id, branch_id):
        services.deactivate_branch(shop_id=shop_id, branch_id=branch_id, actor=request.user)
        return Response({"message": "Branch deactivated successfully."}, status=status.HTTP_200_OK)


class BranchSetPrimaryView(APIView):
    """POST /api/v1/shops/<shop_id>/branches/<branch_id>/set-primary/"""

    permission_classes = [IsAuthenticated, CanManageBranch]

    def post(self, request, shop_id, branch_id):
        branch = services.set_primary_branch(shop_id=shop_id, branch_id=branch_id, actor=request.user)
        return Response(BranchSerializer(branch).data, status=status.HTTP_200_OK)


class BranchReactivateView(APIView):
    """POST /api/v1/shops/<shop_id>/branches/<branch_id>/reactivate/"""

    permission_classes = [IsAuthenticated, CanManageBranch]

    def post(self, request, shop_id, branch_id):
        branch = services.reactivate_branch(shop_id=shop_id, branch_id=branch_id, actor=request.user)
        return Response(BranchSerializer(branch).data, status=status.HTTP_200_OK)


class BranchStaffListCreateView(APIView):
    """
    List or assign staff to a specific branch.
    GET, POST /api/v1/shops/<shop_id>/branches/<branch_id>/staff/
    """

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), CanAccessBranch()]
        return [IsAuthenticated(), CanManageBranch()]

    def get(self, request, shop_id, branch_id):
        is_branch_mgr = request.effective_branch_role == BranchRole.BRANCH_MANAGER
        qs = BranchAssignment.objects.filter(branch_id=branch_id).select_related(
            "shop_membership__organization_membership__user"
        )
        if is_branch_mgr:
            qs = qs.exclude(status=AssignmentStatus.REMOVED)
        else:
            qs = qs.filter(status=AssignmentStatus.ACTIVE)

        return Response(BranchAssignmentSerializer(qs, many=True).data, status=status.HTTP_200_OK)

    def post(self, request, shop_id, branch_id):
        serializer = AddBranchStaffSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        assignment = services.assign_branch_staff(
            shop_id=shop_id,
            branch_id=branch_id,
            actor=request.user,
            shop_membership_id=serializer.validated_data["shop_membership_id"],
            role=serializer.validated_data["role"],
        )
        return Response(BranchAssignmentSerializer(assignment).data, status=status.HTTP_201_CREATED)


class BranchStaffDetailView(APIView):
    """
    Update or remove a branch staff assignment.
    PATCH, DELETE /api/v1/shops/<shop_id>/branches/<branch_id>/staff/<assignment_id>/
    """

    permission_classes = [IsAuthenticated, CanManageBranch]

    def patch(self, request, shop_id, branch_id, assignment_id):
        serializer = UpdateBranchStaffSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = services.update_branch_staff(
            shop_id=shop_id,
            branch_id=branch_id,
            assignment_id=assignment_id,
            actor=request.user,
            data=serializer.validated_data,
        )
        return Response(BranchAssignmentSerializer(updated).data, status=status.HTTP_200_OK)

    def delete(self, request, shop_id, branch_id, assignment_id):
        services.remove_branch_staff(
            shop_id=shop_id,
            branch_id=branch_id,
            assignment_id=assignment_id,
            actor=request.user,
        )
        return Response({"message": "Branch staff assignment removed successfully."}, status=status.HTTP_200_OK)
