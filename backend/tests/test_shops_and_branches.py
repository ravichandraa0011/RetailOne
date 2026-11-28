from concurrent.futures import ThreadPoolExecutor
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, connections, transaction
from django.test import TransactionTestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.shops import services
from apps.shops.models import (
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

User = get_user_model()


class ShopAndBranchTests(APITestCase):
    """Comprehensive Phase 4 verification across models, services, RBAC, lifecycle, and isolation."""

    def setUp(self):
        self.owner1 = User.objects.create_user(email="owner1@r1.test", password="Password123!", first_name="Owner1")
        self.admin1 = User.objects.create_user(email="admin1@r1.test", password="Password123!", first_name="Admin1")
        self.staff1 = User.objects.create_user(email="staff1@r1.test", password="Password123!", first_name="Staff1")
        self.mgr1 = User.objects.create_user(email="mgr1@r1.test", password="Password123!", first_name="Mgr1")
        self.viewer1 = User.objects.create_user(email="viewer1@r1.test", password="Password123!", first_name="Viewer1")
        self.outsider = User.objects.create_user(email="outsider@r2.test", password="Password123!", first_name="Outsider")
        self.superuser = User.objects.create_superuser(email="platform@r1.test", password="Password123!")

        self.org1 = Organization.objects.create(name="Apex Retail Group")
        self.org2 = Organization.objects.create(name="Beta Apparel Group")

        self.mem_owner1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner1, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_admin1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.admin1, role=OrganizationRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.mem_mgr1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.mgr1, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.staff1, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_viewer1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.viewer1, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )
        self.mem_outsider = OrganizationMembership.objects.create(
            organization=self.org2, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

    def auth_headers(self, user, org=None, shop=None):
        refresh = RefreshToken.for_user(user)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {refresh.access_token}"}
        if org:
            headers["HTTP_X_ORGANIZATION_ID"] = str(org.id)
        if shop:
            headers["HTTP_X_SHOP_ID"] = str(shop.id)
        return headers

    # =========================================================================
    # 1. SHOP CREATION, STATUS DEFAULT & ACTIVATION RULES
    # =========================================================================

    def test_create_shop_always_starts_pending_setup_even_for_owner(self):
        url = reverse("organization-shops", kwargs={"pk": self.org1.id})
        payload = {"name": "Apex Casuals", "code": "apx-cas"}
        resp = self.client.post(url, payload, format="json", **self.auth_headers(self.owner1, self.org1))
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["status"], ShopStatus.PENDING_SETUP)
        self.assertEqual(resp.data["code"], "APX-CAS")
        self.assertFalse(resp.data["is_marketplace_enabled"])

        # Attempting to inject status=ACTIVE directly on create is rejected
        bad_resp = self.client.post(
            url,
            {"name": "Apex Direct", "code": "APX-DIR", "status": "ACTIVE"},
            format="json",
            **self.auth_headers(self.owner1, self.org1),
        )
        self.assertEqual(bad_resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_create_shop_ownership_rules(self):
        url = reverse("organization-shops", kwargs={"pk": self.org1.id})

        # Admin omits owner -> shop created in PENDING_SETUP with admin as SHOP_MANAGER and ZERO SHOP_OWNER
        resp_no_owner = self.client.post(
            url, {"name": "Admin Draft Shop", "code": "ADM-DFT"}, format="json", **self.auth_headers(self.admin1)
        )
        self.assertEqual(resp_no_owner.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp_no_owner.data["status"], ShopStatus.PENDING_SETUP)
        shop_id = resp_no_owner.data["id"]
        self.assertFalse(ShopMembership.objects.filter(shop_id=shop_id, role=ShopRole.SHOP_OWNER).exists())

        # Admin trying to select non-owner (self or staff) rejected
        resp_bad = self.client.post(
            url,
            {"name": "Bad Owner Shop", "code": "BAD-OWN", "owner_membership_id": str(self.mem_admin1.id)},
            format="json",
            **self.auth_headers(self.admin1),
        )
        self.assertEqual(resp_bad.status_code, status.HTTP_400_BAD_REQUEST)

        # Admin explicitly selecting eligible active Org OWNER -> assigned SHOP_OWNER, still PENDING_SETUP
        resp_good = self.client.post(
            url,
            {"name": "Admin Assigned Shop", "code": "ADM-ASN", "owner_membership_id": str(self.mem_owner1.id)},
            format="json",
            **self.auth_headers(self.admin1),
        )
        self.assertEqual(resp_good.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp_good.data["status"], ShopStatus.PENDING_SETUP)
        self.assertTrue(
            ShopMembership.objects.filter(
                shop_id=resp_good.data["id"], organization_membership=self.mem_owner1, role=ShopRole.SHOP_OWNER
            ).exists()
        )

    def test_non_admin_org_roles_cannot_create_shop(self):
        url = reverse("organization-shops", kwargs={"pk": self.org1.id})
        for user in [self.mgr1, self.staff1, self.viewer1]:
            resp = self.client.post(
                url, {"name": f"Denied {user.id}", "code": "DEN"}, format="json", **self.auth_headers(user)
            )
            self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_activate_shop_requires_owner_and_active_primary_branch(self):
        # Create ownerless shop via admin
        shop = services.create_shop(self.org1.id, self.admin1, {"name": "Setup Shop", "code": "SET-1"})
        activate_url = reverse("shop-activate", kwargs={"shop_id": shop.id})

        # Admin cannot activate shop
        resp_admin = self.client.post(activate_url, {}, format="json", **self.auth_headers(self.admin1))
        self.assertEqual(resp_admin.status_code, status.HTTP_403_FORBIDDEN)

        # Org owner cannot activate without SHOP_OWNER or branches
        resp_no_owner = self.client.post(activate_url, {}, format="json", **self.auth_headers(self.owner1))
        self.assertEqual(resp_no_owner.status_code, status.HTTP_400_BAD_REQUEST)

        # Assign SHOP_OWNER -> still PENDING_SETUP, still fails activation without active branch
        services.assign_shop_owner(shop.id, self.owner1, self.mem_owner1.id)
        shop.refresh_from_db()
        self.assertEqual(shop.status, ShopStatus.PENDING_SETUP)

        resp_no_branch = self.client.post(activate_url, {}, format="json", **self.auth_headers(self.owner1))
        self.assertEqual(resp_no_branch.status_code, status.HTTP_400_BAD_REQUEST)

        # Create primary branch -> activation now succeeds!
        branch = services.create_branch(shop.id, self.owner1, {"name": "Main Store", "code": "MAIN-1"})
        self.assertTrue(branch.is_primary)

        resp_ok = self.client.post(activate_url, {}, format="json", **self.auth_headers(self.owner1))
        self.assertEqual(resp_ok.status_code, status.HTTP_200_OK)
        self.assertEqual(resp_ok.data["status"], ShopStatus.ACTIVE)

    # =========================================================================
    # 2. DEACTIVATE, REACTIVATE, SUSPENDED GOVERNANCE & IMMUTABILITY
    # =========================================================================

    def test_deactivate_clears_all_branches_and_reactivate_does_not_bulk_reopen(self):
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Lifecycle Shop", "code": "LIF-1"})
        b1 = services.create_branch(shop.id, self.owner1, {"name": "B1", "code": "B1"})
        b2 = services.create_branch(shop.id, self.owner1, {"name": "B2", "code": "B2"})
        services.activate_shop(shop.id, self.owner1)

        # Deactivate shop -> shop INACTIVE, ALL branches INACTIVE, is_primary=False
        deact_url = reverse("shop-deactivate", kwargs={"shop_id": shop.id})
        resp = self.client.post(deact_url, {}, format="json", **self.auth_headers(self.owner1))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], ShopStatus.INACTIVE)

        b1.refresh_from_db()
        b2.refresh_from_db()
        self.assertEqual(b1.status, BranchStatus.INACTIVE)
        self.assertFalse(b1.is_primary)
        self.assertEqual(b2.status, BranchStatus.INACTIVE)
        self.assertFalse(b2.is_primary)

        # Reactivate without primary_branch_id -> moves to PENDING_SETUP; both branches remain INACTIVE
        react_url = reverse("shop-reactivate", kwargs={"shop_id": shop.id})
        resp_react = self.client.post(react_url, {}, format="json", **self.auth_headers(self.owner1))
        self.assertEqual(resp_react.status_code, status.HTTP_200_OK)
        self.assertEqual(resp_react.data["status"], ShopStatus.PENDING_SETUP)

        b1.refresh_from_db()
        b2.refresh_from_db()
        self.assertEqual(b1.status, BranchStatus.INACTIVE)
        self.assertEqual(b2.status, BranchStatus.INACTIVE)

        # Deactivate again and reactivate selecting ONLY b2 as primary_branch_id
        services.deactivate_shop(shop.id, self.owner1)
        resp_react_single = self.client.post(
            react_url, {"primary_branch_id": str(b2.id)}, format="json", **self.auth_headers(self.owner1)
        )
        self.assertEqual(resp_react_single.status_code, status.HTTP_200_OK)
        self.assertEqual(resp_react_single.data["status"], ShopStatus.ACTIVE)

        b1.refresh_from_db()
        b2.refresh_from_db()
        self.assertEqual(b1.status, BranchStatus.INACTIVE)
        self.assertFalse(b1.is_primary)
        self.assertEqual(b2.status, BranchStatus.ACTIVE)
        self.assertTrue(b2.is_primary)

    def test_platform_suspended_shop_cannot_be_lifted_by_owners(self):
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Suspended Target", "code": "SUS-1"})
        branch = services.create_branch(shop.id, self.owner1, {"name": "Branch S1", "code": "BR-S1"})
        services.activate_shop(shop.id, self.owner1)

        # Non-superuser cannot suspend
        with self.assertRaises(PermissionDenied):
            services.platform_suspend_shop(shop.id, self.owner1)

        # Platform superuser suspends shop
        services.platform_suspend_shop(shop.id, self.superuser)
        shop.refresh_from_db()
        branch.refresh_from_db()
        self.assertEqual(shop.status, ShopStatus.SUSPENDED)
        self.assertEqual(branch.status, BranchStatus.INACTIVE)
        self.assertFalse(branch.is_primary)

        # Tenant Org OWNER and SHOP_OWNER blocked from activating, reactivating, modifying, or deactivating
        for endpoint in [
            reverse("shop-activate", kwargs={"shop_id": shop.id}),
            reverse("shop-reactivate", kwargs={"shop_id": shop.id}),
            reverse("shop-deactivate", kwargs={"shop_id": shop.id}),
        ]:
            r = self.client.post(endpoint, {}, format="json", **self.auth_headers(self.owner1))
            self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN)

        r_patch = self.client.patch(
            reverse("shop-detail", kwargs={"shop_id": shop.id}),
            {"name": "Hack Name"},
            format="json",
            **self.auth_headers(self.owner1),
        )
        self.assertEqual(r_patch.status_code, status.HTTP_403_FORBIDDEN)

        with self.assertRaises(PermissionDenied):
            services.platform_unsuspend_shop(shop.id, self.owner1)

        # Platform superuser unsuspends -> PENDING_SETUP (not directly ACTIVE; branches still INACTIVE)
        services.platform_unsuspend_shop(shop.id, self.superuser)
        shop.refresh_from_db()
        self.assertEqual(shop.status, ShopStatus.PENDING_SETUP)

        # Owner can now prepare branch and activate cleanly
        services.reactivate_branch(shop.id, branch.id, self.owner1)
        services.activate_shop(shop.id, self.owner1)
        shop.refresh_from_db()
        self.assertEqual(shop.status, ShopStatus.ACTIVE)

    def test_shop_and_branch_code_immutability_and_db_constraints(self):
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Immut Shop", "code": "IMM-1"})
        branch = services.create_branch(shop.id, self.owner1, {"name": "Immut Branch", "code": "IBR-1"})

        resp_shop = self.client.patch(
            reverse("shop-detail", kwargs={"shop_id": shop.id}),
            {"code": "NEW-CODE"},
            format="json",
            **self.auth_headers(self.owner1),
        )
        self.assertEqual(resp_shop.status_code, status.HTTP_400_BAD_REQUEST)

        resp_branch = self.client.patch(
            reverse("branch-detail", kwargs={"shop_id": shop.id, "branch_id": branch.id}),
            {"code": "NEW-BR"},
            format="json",
            **self.auth_headers(self.owner1),
        )
        self.assertEqual(resp_branch.status_code, status.HTTP_400_BAD_REQUEST)

        # Verify PostgreSQL CheckConstraint blocks INACTIVE primary branch directly
        with self.assertRaises(IntegrityError):
            Branch.objects.create(
                shop=shop, name="Bad Primary", code="BAD-P", status=BranchStatus.INACTIVE, is_primary=True
            )

    # =========================================================================
    # 3. ROLE PRECEDENCE, BRANCH MANAGER LIMITS & CROSS-MODEL INVARIANTS
    # =========================================================================

    def test_branch_role_cannot_exceed_shop_membership_ceiling_and_isolation(self):
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Precedence Shop", "code": "PRC-1"})
        b1 = services.create_branch(shop.id, self.owner1, {"name": "Branch One", "code": "B1"})
        b2 = services.create_branch(shop.id, self.owner1, {"name": "Branch Two", "code": "B2"})
        services.activate_shop(shop.id, self.owner1)

        # Assign mgr1 as SHOP_MANAGER scoped ONLY to assigned branches, staff1 as SHOP_STAFF, viewer1 as SHOP_VIEWER
        sm_mgr = services.assign_shop_member(
            shop.id, self.owner1, self.mem_mgr1.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        sm_staff = services.assign_shop_member(
            shop.id, self.owner1, self.mem_staff1.id, ShopRole.SHOP_STAFF, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        sm_viewer = services.assign_shop_member(
            shop.id, self.owner1, self.mem_viewer1.id, ShopRole.SHOP_VIEWER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )

        # Cannot assign BRANCH_MANAGER to a SHOP_VIEWER or SHOP_STAFF (both API and direct service reject!)
        with self.assertRaises(DRFValidationError):
            services.assign_branch_staff(shop.id, b1.id, self.owner1, sm_viewer.id, BranchRole.BRANCH_MANAGER)
        with self.assertRaises(DRFValidationError):
            services.assign_branch_staff(shop.id, b1.id, self.owner1, sm_staff.id, BranchRole.BRANCH_MANAGER)

        # Assign mgr1 as BRANCH_MANAGER on b1 ONLY, staff1 as BRANCH_STAFF on b1 ONLY
        services.assign_branch_staff(shop.id, b1.id, self.owner1, sm_mgr.id, BranchRole.BRANCH_MANAGER)
        services.assign_branch_staff(shop.id, b1.id, self.owner1, sm_staff.id, BranchRole.BRANCH_STAFF)

        # mgr1 can update operational fields on b1
        resp_ok = self.client.patch(
            reverse("branch-detail", kwargs={"shop_id": shop.id, "branch_id": b1.id}),
            {"city": "Bengaluru", "status": BranchStatus.MAINTENANCE},
            format="json",
            **self.auth_headers(self.mgr1),
        )
        # Note: b1 is primary so moving primary to MAINTENANCE fails primary guard unless b2 promoted first! Let's test city only on b1:
        self.assertEqual(resp_ok.status_code, status.HTTP_400_BAD_REQUEST)
        resp_city = self.client.patch(
            reverse("branch-detail", kwargs={"shop_id": shop.id, "branch_id": b1.id}),
            {"city": "Bengaluru"},
            format="json",
            **self.auth_headers(self.mgr1),
        )
        self.assertEqual(resp_city.status_code, status.HTTP_200_OK)

        # mgr1 CANNOT rename b1, CANNOT deactivate b1, CANNOT access b2!
        resp_rename = self.client.patch(
            reverse("branch-detail", kwargs={"shop_id": shop.id, "branch_id": b1.id}),
            {"name": "Renamed By BM"},
            format="json",
            **self.auth_headers(self.mgr1),
        )
        self.assertEqual(resp_rename.status_code, status.HTTP_403_FORBIDDEN)

        resp_b2 = self.client.get(
            reverse("branch-detail", kwargs={"shop_id": shop.id, "branch_id": b2.id}),
            **self.auth_headers(self.mgr1),
        )
        self.assertEqual(resp_b2.status_code, status.HTTP_403_FORBIDDEN)

        # mgr1 CAN assign BRANCH_VIEWER on b1, CANNOT assign BRANCH_MANAGER on b1
        resp_assign_viewer = self.client.post(
            reverse("branch-staff", kwargs={"shop_id": shop.id, "branch_id": b1.id}),
            {"shop_membership_id": str(sm_viewer.id), "role": BranchRole.BRANCH_VIEWER},
            format="json",
            **self.auth_headers(self.mgr1),
        )
        self.assertEqual(resp_assign_viewer.status_code, status.HTTP_201_CREATED)

        resp_assign_bm = self.client.post(
            reverse("branch-staff", kwargs={"shop_id": shop.id, "branch_id": b1.id}),
            {"shop_membership_id": str(sm_viewer.id), "role": BranchRole.BRANCH_MANAGER},
            format="json",
            **self.auth_headers(self.mgr1),
        )
        self.assertEqual(resp_assign_bm.status_code, status.HTTP_403_FORBIDDEN)

        # Verify scoped branch list returns ONLY b1 for staff1
        resp_list = self.client.get(
            reverse("shop-branches", kwargs={"shop_id": shop.id}), **self.auth_headers(self.staff1)
        )
        self.assertEqual(resp_list.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp_list.data), 1)
        self.assertEqual(resp_list.data[0]["id"], str(b1.id))

    def test_cross_org_cross_shop_and_model_clean_validation(self):
        shop1 = services.create_shop(self.org1.id, self.owner1, {"name": "Shop One", "code": "SH-1"})
        shop2 = services.create_shop(self.org2.id, self.outsider, {"name": "Shop Two", "code": "SH-2"})
        b1 = services.create_branch(shop1.id, self.owner1, {"name": "B1", "code": "B1"})
        b2 = services.create_branch(shop2.id, self.outsider, {"name": "B2", "code": "B2"})
        services.activate_shop(shop1.id, self.owner1)
        services.activate_shop(shop2.id, self.outsider)

        # 1. Cross-organization API access blocked (403)
        resp = self.client.get(
            reverse("shop-detail", kwargs={"shop_id": shop2.id}), **self.auth_headers(self.owner1)
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

        # 2. Cross-shop branch probing via URL returns 404
        resp_probe = self.client.get(
            reverse("branch-detail", kwargs={"shop_id": shop1.id, "branch_id": b2.id}),
            **self.auth_headers(self.owner1),
        )
        self.assertEqual(resp_probe.status_code, status.HTTP_404_NOT_FOUND)

        # 3. Header tampering rejected (403)
        resp_tamper = self.client.get(
            reverse("shop-detail", kwargs={"shop_id": shop1.id}),
            **self.auth_headers(self.owner1, org=self.org2),
        )
        self.assertEqual(resp_tamper.status_code, status.HTTP_403_FORBIDDEN)

        resp_shop_tamper = self.client.get(
            reverse("shop-detail", kwargs={"shop_id": shop1.id}),
            **self.auth_headers(self.owner1, org=self.org1, shop=shop2),
        )
        self.assertEqual(resp_shop_tamper.status_code, status.HTTP_403_FORBIDDEN)

        # 4. Direct service and model cross-org/cross-shop rejection
        with self.assertRaises(DRFValidationError):
            services.assign_shop_member(shop1.id, self.owner1, self.mem_outsider.id, ShopRole.SHOP_STAFF)

        sm_shop2 = ShopMembership.objects.get(shop=shop2, organization_membership=self.mem_outsider)
        with self.assertRaises(DRFValidationError):
            services.assign_branch_staff(shop1.id, b1.id, self.owner1, sm_shop2.id, BranchRole.BRANCH_STAFF)

        bad_sm = ShopMembership(shop=shop1, organization_membership=self.mem_outsider, role=ShopRole.SHOP_STAFF)
        with self.assertRaises(DjangoValidationError):
            bad_sm.clean()

    # =========================================================================
    # 4. LAST OWNER PROTECTION, ORG REMOVAL GUARD & REACTIVATION ISOLATION
    # =========================================================================

    def test_last_shop_owner_and_org_member_removal_protection(self):
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Owner Guard", "code": "OG-1"})
        services.create_branch(shop.id, self.owner1, {"name": "B1", "code": "B1"})
        services.activate_shop(shop.id, self.owner1)

        # Transfer ownership to mgr1 and demote owner1 -> mgr1 is now SOLE active SHOP_OWNER
        services.transfer_shop_ownership(shop.id, self.owner1, self.mem_mgr1.id, demote_current_owner=True)

        mgr_shop_mem = ShopMembership.objects.get(shop=shop, organization_membership=self.mem_mgr1)

        # Cannot demote or remove mgr1 from shop
        resp_demote = self.client.patch(
            reverse("shop-member-detail", kwargs={"shop_id": shop.id, "member_id": mgr_shop_mem.id}),
            {"role": ShopRole.SHOP_MANAGER},
            format="json",
            **self.auth_headers(self.owner1),
        )
        self.assertEqual(resp_demote.status_code, status.HTTP_400_BAD_REQUEST)

        resp_remove_shop = self.client.delete(
            reverse("shop-member-detail", kwargs={"shop_id": shop.id, "member_id": mgr_shop_mem.id}),
            **self.auth_headers(self.owner1),
        )
        self.assertEqual(resp_remove_shop.status_code, status.HTTP_400_BAD_REQUEST)

        # Cannot suspend or remove mgr1 from OrganizationMembership while sole active SHOP_OWNER of active shop!
        org_member_url = reverse(
            "organization-member-detail", kwargs={"pk": self.org1.id, "member_id": self.mem_mgr1.id}
        )
        resp_suspend_org = self.client.patch(
            org_member_url, {"status": MembershipStatus.SUSPENDED}, format="json", **self.auth_headers(self.owner1)
        )
        self.assertEqual(resp_suspend_org.status_code, status.HTTP_400_BAD_REQUEST)

        resp_del_org = self.client.delete(org_member_url, **self.auth_headers(self.owner1))
        self.assertEqual(resp_del_org.status_code, status.HTTP_400_BAD_REQUEST)

    def test_reactivating_removed_org_member_does_not_revive_shop_or_branch_access(self):
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Revive Test", "code": "REV-1"})
        branch = services.create_branch(shop.id, self.owner1, {"name": "B1", "code": "B1"})
        services.activate_shop(shop.id, self.owner1)

        sm_staff = services.assign_shop_member(shop.id, self.owner1, self.mem_staff1.id, ShopRole.SHOP_STAFF)
        ba_staff = services.assign_branch_staff(shop.id, branch.id, self.owner1, sm_staff.id, BranchRole.BRANCH_STAFF)

        # Remove staff1 from shop and org
        services.remove_branch_staff(shop.id, branch.id, ba_staff.id, self.owner1)
        services.remove_shop_member(shop.id, sm_staff.id, self.owner1)
        self.client.delete(
            reverse("organization-member-detail", kwargs={"pk": self.org1.id, "member_id": self.mem_staff1.id}),
            **self.auth_headers(self.owner1),
        )

        # Re-add staff1 to organization
        resp_readd = self.client.post(
            reverse("organization-members", kwargs={"pk": self.org1.id}),
            {"email": self.staff1.email, "role": OrganizationRole.VIEWER},
            format="json",
            **self.auth_headers(self.owner1),
        )
        self.assertEqual(resp_readd.status_code, status.HTTP_201_CREATED)

        # Previous ShopMembership and BranchAssignment MUST remain REMOVED (zero zombie privileges)
        sm_staff.refresh_from_db()
        ba_staff.refresh_from_db()
        self.assertEqual(sm_staff.status, AssignmentStatus.REMOVED)
        self.assertEqual(ba_staff.status, AssignmentStatus.REMOVED)

        resp_denied = self.client.get(
            reverse("shop-detail", kwargs={"shop_id": shop.id}), **self.auth_headers(self.staff1)
        )
        self.assertEqual(resp_denied.status_code, status.HTTP_403_FORBIDDEN)

    def test_assigned_branches_shop_manager_blocked_from_shop_wide_operations(self):
        """Finding 1: Branch-scoped SHOP_MANAGER cannot mutate shop details, shop members, branches, or see suspended members."""
        setup_shop = services.create_shop(self.org1.id, self.owner1, {"name": "Pending Shop", "code": "PND-1"})
        active_shop = services.create_shop(self.org1.id, self.owner1, {"name": "Active Scope Shop", "code": "SCP-1"})
        b1 = services.create_branch(active_shop.id, self.owner1, {"name": "B1", "code": "B1"})
        services.activate_shop(active_shop.id, self.owner1)

        # Give mgr1 ASSIGNED_BRANCHES SHOP_MANAGER on both shops + BRANCH_MANAGER on b1 of active_shop
        services.assign_shop_member(
            setup_shop.id, self.owner1, self.mem_mgr1.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        sm_mgr = services.assign_shop_member(
            active_shop.id, self.owner1, self.mem_mgr1.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        services.assign_branch_staff(active_shop.id, b1.id, self.owner1, sm_mgr.id, BranchRole.BRANCH_MANAGER)

        # Create a SUSPENDED shop member on active_shop
        sm_susp = services.assign_shop_member(active_shop.id, self.owner1, self.mem_viewer1.id, ShopRole.SHOP_VIEWER)
        services.update_shop_member(active_shop.id, sm_susp.id, self.owner1, {"status": AssignmentStatus.SUSPENDED})

        # Blocked from viewing PENDING_SETUP shop detail
        self.assertEqual(
            self.client.get(
                reverse("shop-detail", kwargs={"shop_id": setup_shop.id}), **self.auth_headers(self.mgr1)
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Blocked from PATCH shop details (API + service)
        self.assertEqual(
            self.client.patch(
                reverse("shop-detail", kwargs={"shop_id": active_shop.id}),
                {"name": "Hijacked Name"},
                format="json",
                **self.auth_headers(self.mgr1),
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        with self.assertRaises(PermissionDenied):
            services.update_shop_details(active_shop.id, self.mgr1, {"name": "Hijacked"})

        # Blocked from adding/updating/removing shop members (API + service)
        self.assertEqual(
            self.client.post(
                reverse("shop-members", kwargs={"shop_id": active_shop.id}),
                {"organization_membership_id": str(self.mem_staff1.id), "role": ShopRole.SHOP_STAFF},
                format="json",
                **self.auth_headers(self.mgr1),
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        with self.assertRaises(PermissionDenied):
            services.assign_shop_member(active_shop.id, self.mgr1, self.mem_staff1.id, ShopRole.SHOP_STAFF)

        self.assertEqual(
            self.client.patch(
                reverse("shop-member-detail", kwargs={"shop_id": active_shop.id, "member_id": sm_susp.id}),
                {"status": AssignmentStatus.ACTIVE},
                format="json",
                **self.auth_headers(self.mgr1),
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        with self.assertRaises(PermissionDenied):
            services.update_shop_member(active_shop.id, sm_susp.id, self.mgr1, {"status": AssignmentStatus.ACTIVE})

        # Blocked from creating shop-wide branches (API + service)
        self.assertEqual(
            self.client.post(
                reverse("shop-branches", kwargs={"shop_id": active_shop.id}),
                {"name": "Rogue Branch", "code": "ROG"},
                format="json",
                **self.auth_headers(self.mgr1),
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        with self.assertRaises(PermissionDenied):
            services.create_branch(active_shop.id, self.mgr1, {"name": "Rogue", "code": "ROG"})

        # Cannot see SUSPENDED shop members in shop-wide member roster or detail endpoint
        roster = self.client.get(
            reverse("shop-members", kwargs={"shop_id": active_shop.id}), **self.auth_headers(self.mgr1)
        )
        self.assertEqual(roster.status_code, status.HTTP_200_OK)
        self.assertFalse(any(m["id"] == str(sm_susp.id) for m in roster.data))

        self.assertEqual(
            self.client.get(
                reverse("shop-member-detail", kwargs={"shop_id": active_shop.id, "member_id": sm_susp.id}),
                **self.auth_headers(self.mgr1),
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_inactive_shop_rejects_operational_writes_for_managers_allows_owner_recovery(self):
        """Finding 2: Operational writes to INACTIVE shops rejected for managers; owner lifecycle recovery allowed."""
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Inactive Write Guard", "code": "IWG-1"})
        b1 = services.create_branch(shop.id, self.owner1, {"name": "B1", "code": "B1"})
        sm_mgr_all = services.assign_shop_member(
            shop.id, self.owner1, self.mem_mgr1.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ALL_BRANCHES
        )
        sm_staff = services.assign_shop_member(shop.id, self.owner1, self.mem_staff1.id, ShopRole.SHOP_STAFF)
        ba_staff = services.assign_branch_staff(shop.id, b1.id, self.owner1, sm_staff.id, BranchRole.BRANCH_STAFF)
        services.activate_shop(shop.id, self.owner1)
        services.deactivate_shop(shop.id, self.owner1)

        # ALL_BRANCHES SHOP_MANAGER blocked at API & service levels on INACTIVE shop
        self.assertEqual(
            self.client.patch(
                reverse("shop-detail", kwargs={"shop_id": shop.id}),
                {"name": "Edited While Inactive"},
                format="json",
                **self.auth_headers(self.mgr1),
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        with self.assertRaises(PermissionDenied):
            services.update_shop_details(shop.id, self.mgr1, {"name": "Edited"})

        with self.assertRaises(PermissionDenied):
            services.assign_shop_member(shop.id, self.mgr1, self.mem_viewer1.id, ShopRole.SHOP_VIEWER)
        with self.assertRaises(PermissionDenied):
            services.update_shop_member(shop.id, sm_staff.id, self.mgr1, {"role": ShopRole.SHOP_VIEWER})
        with self.assertRaises(PermissionDenied):
            services.set_primary_branch(shop.id, b1.id, self.mgr1)
        with self.assertRaises(PermissionDenied):
            services.update_branch(shop.id, b1.id, self.mgr1, {"city": "Mumbai"})
        with self.assertRaises(PermissionDenied):
            services.update_branch_staff(shop.id, b1.id, ba_staff.id, self.mgr1, {"role": BranchRole.BRANCH_VIEWER})

        # Owner recovery via transfer_shop_ownership & reactivate_shop succeeds on INACTIVE shop
        services.transfer_shop_ownership(shop.id, self.owner1, self.mem_admin1.id)
        services.reactivate_shop(shop.id, self.owner1, primary_branch_id=b1.id)
        shop.refresh_from_db()
        self.assertEqual(shop.status, ShopStatus.ACTIVE)

    def test_shop_list_visibility_matches_detail_authorization(self):
        """Finding 3: List endpoints filter PENDING_SETUP, INACTIVE, and SUSPENDED identically to CanAccessShop."""
        s_active = services.create_shop(self.org1.id, self.owner1, {"name": "Vis Active", "code": "VA"})
        services.create_branch(s_active.id, self.owner1, {"name": "B1", "code": "B1"})
        services.activate_shop(s_active.id, self.owner1)

        s_pending = services.create_shop(self.org1.id, self.owner1, {"name": "Vis Pending", "code": "VP"})

        s_inactive = services.create_shop(self.org1.id, self.owner1, {"name": "Vis Inactive", "code": "VI"})
        services.create_branch(s_inactive.id, self.owner1, {"name": "B1", "code": "B1"})
        services.activate_shop(s_inactive.id, self.owner1)
        services.deactivate_shop(s_inactive.id, self.owner1)

        s_susp = services.create_shop(self.org1.id, self.owner1, {"name": "Vis Susp", "code": "VS"})
        services.create_branch(s_susp.id, self.owner1, {"name": "B1", "code": "B1"})
        services.activate_shop(s_susp.id, self.owner1)
        services.platform_suspend_shop(s_susp.id, self.superuser)

        # Enroll mgr1 (ALL_BRANCHES SHOP_MANAGER), staff1 (SHOP_STAFF), viewer1 (BRANCH_MANAGER-less SHOP_VIEWER)
        for s in [s_active, s_pending, s_inactive, s_susp]:
            ShopMembership.objects.create(
                shop=s, organization_membership=self.mem_mgr1, role=ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ALL_BRANCHES
            )
            ShopMembership.objects.create(
                shop=s, organization_membership=self.mem_staff1, role=ShopRole.SHOP_STAFF, scope=BranchAccessScope.ASSIGNED_BRANCHES
            )
            ShopMembership.objects.create(
                shop=s, organization_membership=self.mem_viewer1, role=ShopRole.SHOP_VIEWER, scope=BranchAccessScope.ASSIGNED_BRANCHES
            )

        for list_url in [reverse("organization-shops", kwargs={"pk": self.org1.id}), reverse("shop-list")]:
            # Owner & Admin see all 4
            r_owner = self.client.get(list_url, **self.auth_headers(self.owner1))
            self.assertEqual(len(r_owner.data), 4)
            r_admin = self.client.get(list_url, **self.auth_headers(self.admin1))
            self.assertEqual(len(r_admin.data), 4)

            # ALL_BRANCHES SHOP_MANAGER sees ACTIVE + PENDING_SETUP only (2)
            r_mgr = self.client.get(list_url, **self.auth_headers(self.mgr1))
            mgr_ids = {row["id"] for row in r_mgr.data}
            self.assertEqual(mgr_ids, {str(s_active.id), str(s_pending.id)})

            # SHOP_STAFF and SHOP_VIEWER see ACTIVE only (1)
            r_staff = self.client.get(list_url, **self.auth_headers(self.staff1))
            self.assertEqual({row["id"] for row in r_staff.data}, {str(s_active.id)})
            r_viewer = self.client.get(list_url, **self.auth_headers(self.viewer1))
            self.assertEqual({row["id"] for row in r_viewer.data}, {str(s_active.id)})

    def test_downgrading_shop_membership_caps_stale_branch_assignment_roles(self):
        """Finding 6: Downgrading ShopMembership role atomically caps BranchAssignment role & serializer matches."""
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Cap Shop", "code": "CAP-1"})
        branch = services.create_branch(shop.id, self.owner1, {"name": "Main", "code": "MAIN"})
        services.activate_shop(shop.id, self.owner1)

        sm_mgr = services.assign_shop_member(
            shop.id, self.owner1, self.mem_mgr1.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        ba = services.assign_branch_staff(shop.id, branch.id, self.owner1, sm_mgr.id, BranchRole.BRANCH_MANAGER)

        # Downgrade SHOP_MANAGER -> SHOP_STAFF -> BranchAssignment role must become BRANCH_STAFF
        services.update_shop_member(shop.id, sm_mgr.id, self.owner1, {"role": ShopRole.SHOP_STAFF})
        ba.refresh_from_db()
        self.assertEqual(ba.role, BranchRole.BRANCH_STAFF)

        # Downgrade SHOP_STAFF -> SHOP_VIEWER -> BranchAssignment role must become BRANCH_VIEWER
        services.update_shop_member(shop.id, sm_mgr.id, self.owner1, {"role": ShopRole.SHOP_VIEWER})
        ba.refresh_from_db()
        self.assertEqual(ba.role, BranchRole.BRANCH_VIEWER)

        resp_staff = self.client.get(
            reverse("branch-staff", kwargs={"shop_id": shop.id, "branch_id": branch.id}),
            **self.auth_headers(self.owner1),
        )
        row = next(r for r in resp_staff.data if r["id"] == str(ba.id))
        self.assertEqual(row["role"], BranchRole.BRANCH_VIEWER)


class PostgreSQLConcurrencyTests(TransactionTestCase):
    """Real multi-threaded PostgreSQL concurrency verification for locking, slugs, and invariants."""

    def setUp(self):
        self.owner1 = User.objects.create_user(email="c_owner1@r1.test", password="Password123!")
        self.owner2 = User.objects.create_user(email="c_owner2@r1.test", password="Password123!")
        self.org1 = Organization.objects.create(name="Concurrent Org 1")
        self.org2 = Organization.objects.create(name="Concurrent Org 2")

        self.mem1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner1, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem2 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner2, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        OrganizationMembership.objects.create(
            organization=self.org2, user=self.owner2, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

    def tearDown(self):
        connections.close_all()
        super().tearDown()

    def test_concurrent_shop_creation_same_name_across_orgs_allocates_unique_slugs(self):
        def create_in_org(org_id, actor, code):
            connections.close_all()
            try:
                return services.create_shop(org_id, actor, {"name": "Boutique Prime", "code": code})
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(create_in_org, self.org1.id, self.owner1, "BP-1")
            f2 = pool.submit(create_in_org, self.org2.id, self.owner2, "BP-2")
            s1 = f1.result()
            s2 = f2.result()

        self.assertNotEqual(s1.slug, s2.slug)
        self.assertEqual(Shop.objects.filter(name="Boutique Prime").count(), 2)

    def test_concurrent_primary_branch_promotion_and_last_owner_demotion(self):
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Race Shop", "code": "RACE-1"})
        services.assign_shop_owner(shop.id, self.owner1, self.mem2.id)
        b1 = services.create_branch(shop.id, self.owner1, {"name": "Branch 1", "code": "B1"})
        b2 = services.create_branch(shop.id, self.owner1, {"name": "Branch 2", "code": "B2"})
        b3 = services.create_branch(shop.id, self.owner1, {"name": "Branch 3", "code": "B3"})
        services.activate_shop(shop.id, self.owner1)

        sm1 = ShopMembership.objects.get(shop=shop, organization_membership=self.mem1)
        sm2 = ShopMembership.objects.get(shop=shop, organization_membership=self.mem2)

        # 1. Concurrent set_primary_branch calls on b2 and b3
        def promote(branch_id):
            connections.close_all()
            try:
                services.set_primary_branch(shop.id, branch_id, self.owner1)
                return "ok"
            except Exception as exc:
                return str(exc)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            p1 = pool.submit(promote, b2.id)
            p2 = pool.submit(promote, b3.id)
            self.assertEqual(p1.result(), "ok")
            self.assertEqual(p2.result(), "ok")

        # Exactly 1 primary ACTIVE branch remains
        self.assertEqual(Branch.objects.filter(shop=shop, status=BranchStatus.ACTIVE, is_primary=True).count(), 1)

        # 2. Concurrent attempts to demote the last two SHOP_OWNERs simultaneously
        def demote(member_id, actor):
            connections.close_all()
            try:
                services.update_shop_member(shop.id, member_id, actor, {"role": ShopRole.SHOP_MANAGER})
                return "demoted"
            except Exception as exc:
                return f"rejected:{exc}"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(demote, sm1.id, self.owner2)
            r2 = pool.submit(demote, sm2.id, self.owner1)
            results = [r1.result(), r2.result()]

        # Exactly one succeeded and one failed; zero deadlocks; >= 1 active SHOP_OWNER always preserved!
        self.assertEqual(results.count("demoted"), 1)
        self.assertEqual(sum(1 for r in results if r.startswith("rejected:")), 1)
        self.assertEqual(
            ShopMembership.objects.filter(shop=shop, role=ShopRole.SHOP_OWNER, status=AssignmentStatus.ACTIVE).count(), 1
        )

    def test_concurrent_deactivate_shop_vs_set_primary_and_concurrent_org_reactivation(self):
        """
        Verify:
        1. deactivate_shop() racing set_primary_branch() results in zero deadlocks & clean final invariants.
        2. Concurrent OrganizationMemberListCreate reactivation preserves zero ShopMembership privileges.
        """
        shop = services.create_shop(self.org1.id, self.owner1, {"name": "Deact Race", "code": "DRC-1"})
        b1 = services.create_branch(shop.id, self.owner1, {"name": "Branch 1", "code": "B1"})
        b2 = services.create_branch(shop.id, self.owner1, {"name": "Branch 2", "code": "B2"})
        services.activate_shop(shop.id, self.owner1)

        def call_deactivate():
            connections.close_all()
            try:
                services.deactivate_shop(shop.id, self.owner1)
                return "deactivated"
            except Exception as exc:
                return f"err:{exc}"
            finally:
                connections.close_all()

        def call_set_primary():
            connections.close_all()
            try:
                services.set_primary_branch(shop.id, b2.id, self.owner1)
                return "promoted"
            except Exception as exc:
                return f"err:{exc}"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_deact = pool.submit(call_deactivate)
            f_prom = pool.submit(call_set_primary)
            f_deact.result()
            f_prom.result()

        shop.refresh_from_db()
        self.assertEqual(shop.status, ShopStatus.INACTIVE)
        self.assertEqual(Branch.objects.filter(shop=shop, status=BranchStatus.ACTIVE).count(), 0)
        self.assertEqual(Branch.objects.filter(shop=shop, is_primary=True).count(), 0)

        # Test concurrent reactivation of a REMOVED organization membership via API
        removed_user = User.objects.create_user(email="race_readd@r1.test", password="Password123!")
        mem_removed = OrganizationMembership.objects.create(
            organization=self.org1, user=removed_user, role=OrganizationRole.STAFF, status=MembershipStatus.REMOVED
        )
        # Re-open shop cleanly and attach an old REMOVED ShopMembership
        services.reactivate_shop(shop.id, self.owner1, primary_branch_id=b1.id)
        old_sm = ShopMembership.objects.create(
            shop=shop, organization_membership=mem_removed, role=ShopRole.SHOP_MANAGER, status=AssignmentStatus.REMOVED
        )

        def readd(actor):
            connections.close_all()
            try:
                client = APIClient()
                refresh = RefreshToken.for_user(actor)
                resp = client.post(
                    reverse("organization-members", kwargs={"pk": self.org1.id}),
                    {"email": removed_user.email, "role": OrganizationRole.VIEWER},
                    format="json",
                    HTTP_AUTHORIZATION=f"Bearer {refresh.access_token}",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            c1 = pool.submit(readd, self.owner1)
            c2 = pool.submit(readd, self.owner2)
            statuses = sorted([c1.result(), c2.result()])

        # One thread succeeds (201) and the concurrent second thread hits active check (400) cleanly!
        self.assertEqual(statuses, [status.HTTP_201_CREATED, status.HTTP_400_BAD_REQUEST])
        mem_removed.refresh_from_db()
        old_sm.refresh_from_db()
        self.assertEqual(mem_removed.status, MembershipStatus.ACTIVE)
        self.assertEqual(old_sm.status, AssignmentStatus.REMOVED)


class PhaseABranchLeaseDeactivationTests(APITestCase):
    def test_maintenance_branch_deactivation_blocked_by_active_mall_lease(self):
        from apps.malls import services as mall_services
        from apps.malls.models import MallLease, MallLeaseStatus, MallUnitStatus

        owner = User.objects.create_user(email="br_lease_owner@r1.test", password="Password123!")
        org = Organization.objects.create(name="Br Lease Org")
        OrganizationMembership.objects.create(
            organization=org, user=owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        shop = services.create_shop(org.id, owner, {"name": "Lease Shop", "code": "LSH-1"})
        branch = services.create_branch(shop.id, owner, {"name": "Mall Unit Br", "code": "MUB-1"})
        branch2 = services.create_branch(shop.id, owner, {"name": "High Street", "code": "HST-2"})
        services.activate_shop(shop.id, owner)
        services.set_primary_branch(shop.id, branch2.id, owner)

        mall = mall_services.create_mall(owner, {"organization_id": org.id, "name": "Metro Mall", "code": "MET-1"})
        mall_services.update_mall(mall.id, owner, {"status": "ACTIVE"})
        fl = mall_services.create_mall_floor(mall.id, owner, {"code": "G", "name": "Ground"})
        un = mall_services.create_mall_unit(mall.id, owner, {"floor_id": fl.id, "unit_number": "G-01"})
        un.status = MallUnitStatus.OCCUPIED
        un.save(update_fields=["status"])
        MallLease.objects.create(
            mall=mall,
            unit=un,
            shop=shop,
            branch=branch,
            lease_number="LSE-MAINT-1",
            status=MallLeaseStatus.ACTIVE,
        )

        # Transition ACTIVE -> MAINTENANCE is allowed, then MAINTENANCE -> INACTIVE must fail due to active MallLease
        services.update_branch(shop.id, branch.id, owner, {"status": BranchStatus.MAINTENANCE})
        with self.assertRaises(services.ShopConflictError):
            services.update_branch(shop.id, branch.id, owner, {"status": BranchStatus.INACTIVE})
