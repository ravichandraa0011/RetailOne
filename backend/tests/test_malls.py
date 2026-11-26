from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
import threading

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connections, transaction
from django.db.models import ProtectedError
from django.test import TestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.malls import services as mall_services
from apps.malls.models import (
    Mall,
    MallFloor,
    MallLease,
    MallLeaseStatus,
    MallMembership,
    MallMembershipStatus,
    MallOperation,
    MallRole,
    MallStatus,
    MallUnit,
    MallUnitStatus,
)
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.shops import services as shop_services

User = get_user_model()


class MallFoundationModelAndConstraintTests(TestCase):
    def setUp(self):
        self.user_mall = User.objects.create_user(email="mall_owner@r1.test", password="Password123!")
        self.user_shop_a = User.objects.create_user(email="shop_a_owner@r1.test", password="Password123!")
        self.user_shop_b = User.objects.create_user(email="shop_b_owner@r1.test", password="Password123!")

        self.org_mall = Organization.objects.create(name="Metro Malls Corp")
        self.mem_mall = OrganizationMembership.objects.create(
            organization=self.org_mall,
            user=self.user_mall,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )

        self.org_shop_a = Organization.objects.create(name="Apparel House A")
        self.mem_shop_a = OrganizationMembership.objects.create(
            organization=self.org_shop_a,
            user=self.user_shop_a,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        self.shop_a = shop_services.create_shop(
            self.org_shop_a.id,
            self.user_shop_a,
            {"name": "Brand Studio A", "code": "BSA"},
            owner_membership_id=self.mem_shop_a.id,
        )
        self.branch_a1 = shop_services.create_branch(
            self.shop_a.id, self.user_shop_a, {"name": "Branch A1", "code": "BA1"}
        )

        self.org_shop_b = Organization.objects.create(name="Apparel House B")
        self.mem_shop_b = OrganizationMembership.objects.create(
            organization=self.org_shop_b,
            user=self.user_shop_b,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        self.shop_b = shop_services.create_shop(
            self.org_shop_b.id,
            self.user_shop_b,
            {"name": "Brand Studio B", "code": "BSB"},
            owner_membership_id=self.mem_shop_b.id,
        )
        self.branch_b1 = shop_services.create_branch(
            self.shop_b.id, self.user_shop_b, {"name": "Branch B1", "code": "BB1"}
        )

        self.mall_1 = Mall.objects.create(
            organization=self.org_mall,
            name="Phoenix Galleria",
            code="PHX1",
            status=MallStatus.ACTIVE,
        )
        self.mall_2 = Mall.objects.create(
            organization=self.org_mall,
            name="Orion Arcade",
            code="ORN1",
            status=MallStatus.ACTIVE,
        )

        self.floor_1_g = MallFloor.objects.create(mall=self.mall_1, code="G", name="Ground Floor", level_order=0)
        self.floor_2_g = MallFloor.objects.create(mall=self.mall_2, code="G", name="Ground Floor", level_order=0)

        self.unit_101 = MallUnit.objects.create(
            mall=self.mall_1, floor=self.floor_1_g, unit_number="G-101", area_sqft=Decimal("850.00")
        )
        self.unit_102 = MallUnit.objects.create(
            mall=self.mall_1, floor=self.floor_1_g, unit_number="G-102", area_sqft=Decimal("600.00")
        )
        self.unit_201 = MallUnit.objects.create(
            mall=self.mall_2, floor=self.floor_2_g, unit_number="G-101", area_sqft=Decimal("900.00")
        )

    def test_mall_organization_ownership_uniqueness_and_protection(self):
        # Duplicate code within same organization fails in PostgreSQL
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Mall.objects.create(organization=self.org_mall, name="Another Name", code="PHX1")

        # Duplicate name within same organization fails in PostgreSQL
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Mall.objects.create(organization=self.org_mall, name="Phoenix Galleria", code="PHX2")

        # Same code allowed under a different organization
        other_mall = Mall.objects.create(organization=self.org_shop_a, name="Studio Mall", code="PHX1")
        self.assertNotEqual(other_mall.slug, self.mall_1.slug)

        # PROTECT blocks deleting an organization that owns malls
        with self.assertRaises(ProtectedError):
            self.org_mall.delete()

        # MallMembership rejects organization membership from a different org
        bad_mem = MallMembership(mall=self.mall_1, organization_membership=self.mem_shop_a, role=MallRole.MALL_ADMIN)
        with self.assertRaises(ValidationError):
            bad_mem.full_clean()

        ok_mem = MallMembership(mall=self.mall_1, organization_membership=self.mem_mall, role=MallRole.MALL_ADMIN)
        ok_mem.full_clean()
        ok_mem.save()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallMembership.objects.create(
                    mall=self.mall_1, organization_membership=self.mem_mall, role=MallRole.MALL_VIEWER
                )

    def test_floor_and_unit_uniqueness_per_mall(self):
        # Duplicate floor code/name within same mall rejected by PostgreSQL
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallFloor.objects.create(mall=self.mall_1, code="G", name="Lower", level_order=-1)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallFloor.objects.create(mall=self.mall_1, code="GF", name="Ground Floor", level_order=0)

        # Duplicate unit_number within same mall rejected; non-positive area rejected
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallUnit.objects.create(mall=self.mall_1, floor=self.floor_1_g, unit_number="G-101")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallUnit.objects.create(
                    mall=self.mall_1, floor=self.floor_1_g, unit_number="G-103", area_sqft=Decimal("0.00")
                )

        # Same floor code and unit number exist cleanly across mall_1 and mall_2
        self.assertEqual(self.floor_1_g.code, self.floor_2_g.code)
        self.assertEqual(self.unit_101.unit_number, self.unit_201.unit_number)

    def test_floor_to_mall_and_unit_to_mall_and_branch_to_shop_validation(self):
        # Floor from mall_2 cannot belong to a unit in mall_1 (both clean() and Postgres composite FK)
        bad_unit = MallUnit(mall=self.mall_1, floor=self.floor_2_g, unit_number="X-999")
        with self.assertRaises(ValidationError):
            bad_unit.full_clean()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallUnit.objects.create(mall=self.mall_1, floor=self.floor_2_g, unit_number="X-999")

        # Unit from mall_2 cannot be leased under mall_1 (both clean() and Postgres composite FK)
        bad_lease = MallLease(
            lease_number="LSE-BAD-UNIT",
            mall=self.mall_1,
            unit=self.unit_201,
            shop=self.shop_a,
            branch=self.branch_a1,
            status=MallLeaseStatus.REQUESTED,
        )
        with self.assertRaises(ValidationError):
            bad_lease.full_clean()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                bad_lease.save()

        # Branch from shop_b cannot be paired with shop_a on MallLease
        bad_branch_lease = MallLease(
            lease_number="LSE-BAD-BR",
            mall=self.mall_1,
            unit=self.unit_101,
            shop=self.shop_a,
            branch=self.branch_b1,
            status=MallLeaseStatus.REQUESTED,
        )
        with self.assertRaises(ValidationError):
            bad_branch_lease.full_clean()

    def test_pending_and_active_lease_uniqueness_per_unit(self):
        # Pending request & invite keep unit VACANT (do not occupy unit)
        req_a = MallLease.objects.create(
            lease_number="LSE-REQ-1",
            mall=self.mall_1,
            unit=self.unit_101,
            shop=self.shop_a,
            branch=self.branch_a1,
            status=MallLeaseStatus.REQUESTED,
        )
        self.unit_101.refresh_from_db()
        self.assertEqual(self.unit_101.status, MallUnitStatus.VACANT)

        # Duplicate pending request/invite for same (unit, branch) fails at DB level
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallLease.objects.create(
                    lease_number="LSE-REQ-DUP",
                    mall=self.mall_1,
                    unit=self.unit_101,
                    shop=self.shop_a,
                    branch=self.branch_a1,
                    status=MallLeaseStatus.REQUESTED,
                )

        # Separate branch may submit an inquiry, while only ONE INVITED lease per unit is permitted
        inv_b = MallLease.objects.create(
            lease_number="LSE-INV-1",
            mall=self.mall_1,
            unit=self.unit_102,
            shop=self.shop_b,
            branch=self.branch_b1,
            status=MallLeaseStatus.INVITED,
        )
        self.unit_102.refresh_from_db()
        self.assertEqual(self.unit_102.status, MallUnitStatus.VACANT)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallLease.objects.create(
                    lease_number="LSE-INV-2",
                    mall=self.mall_1,
                    unit=self.unit_102,
                    shop=self.shop_a,
                    branch=self.branch_a1,
                    status=MallLeaseStatus.INVITED,
                )

        # Activate lease on unit_101 -> second ACTIVE lease on unit_101 fails in PostgreSQL
        req_a.status = MallLeaseStatus.ACTIVE
        req_a.start_date = date(2026, 11, 26)
        req_a.full_clean()
        req_a.save()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallLease.objects.create(
                    lease_number="LSE-ACT-DUP",
                    mall=self.mall_1,
                    unit=self.unit_101,
                    shop=self.shop_b,
                    branch=self.branch_b1,
                    status=MallLeaseStatus.ACTIVE,
                )

        # Bad end_date < start_date rejected by PostgreSQL check constraint
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MallLease.objects.create(
                    lease_number="LSE-DATE-BAD",
                    mall=self.mall_2,
                    unit=self.unit_201,
                    shop=self.shop_b,
                    branch=self.branch_b1,
                    status=MallLeaseStatus.REQUESTED,
                    start_date=date(2026, 12, 10),
                    end_date=date(2026, 12, 1),
                )
        inv_b.delete()

    def test_branch_active_leases_restricted_to_one_mall_but_allows_multiple_units_in_same_mall(self):
        # Active lease for branch_a1 in mall_1 unit_101
        l1 = MallLease.objects.create(
            lease_number="LSE-M1-U1",
            mall=self.mall_1,
            unit=self.unit_101,
            shop=self.shop_a,
            branch=self.branch_a1,
            status=MallLeaseStatus.ACTIVE,
        )

        # Second ACTIVE lease for SAME branch_a1 on ANOTHER unit (unit_102) in SAME mall_1 MUST SUCCEED
        l2 = MallLease(
            lease_number="LSE-M1-U2",
            mall=self.mall_1,
            unit=self.unit_102,
            shop=self.shop_a,
            branch=self.branch_a1,
            status=MallLeaseStatus.ACTIVE,
        )
        l2.full_clean()
        l2.save()
        self.assertEqual(MallLease.objects.filter(branch=self.branch_a1, status=MallLeaseStatus.ACTIVE).count(), 2)

        # ACTIVE lease for SAME branch_a1 in a DIFFERENT mall (mall_2) MUST FAIL validation
        cross_mall_lease = MallLease(
            lease_number="LSE-M2-U1",
            mall=self.mall_2,
            unit=self.unit_201,
            shop=self.shop_a,
            branch=self.branch_a1,
            status=MallLeaseStatus.ACTIVE,
        )
        with self.assertRaises(ValidationError):
            cross_mall_lease.full_clean()

        # Once active leases in mall_1 terminate, branch_a1 may occupy mall_2 cleanly
        l1.status = MallLeaseStatus.TERMINATED
        l1.save(update_fields=["status", "updated_at"])
        l2.status = MallLeaseStatus.TERMINATED
        l2.save(update_fields=["status", "updated_at"])

        cross_mall_lease.full_clean()
        cross_mall_lease.save()
        self.assertEqual(MallLease.objects.filter(branch=self.branch_a1, status=MallLeaseStatus.ACTIVE).count(), 1)


def _seed_mall_phase11b_fixture():
    mall_owner = User.objects.create_user(email="m11b_mall_owner@r1.test", password="Password123!")
    leasing_mgr = User.objects.create_user(email="m11b_leasing@r1.test", password="Password123!")
    mall_viewer = User.objects.create_user(email="m11b_viewer@r1.test", password="Password123!")
    suspended_mgr = User.objects.create_user(email="m11b_susp@r1.test", password="Password123!")
    shop_a_owner = User.objects.create_user(email="m11b_shop_a@r1.test", password="Password123!")
    shop_a_staff = User.objects.create_user(email="m11b_staff_a@r1.test", password="Password123!")
    shop_b_owner = User.objects.create_user(email="m11b_shop_b@r1.test", password="Password123!")

    org_m1 = Organization.objects.create(name="P11B Mall Group 1")
    mem_mo = OrganizationMembership.objects.create(
        organization=org_m1, user=mall_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
    )
    mem_lm = OrganizationMembership.objects.create(
        organization=org_m1, user=leasing_mgr, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
    )
    mem_mv = OrganizationMembership.objects.create(
        organization=org_m1, user=mall_viewer, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
    )
    mem_sm = OrganizationMembership.objects.create(
        organization=org_m1, user=suspended_mgr, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
    )

    mall_1 = Mall.objects.create(organization=org_m1, name="Mall One", code="ML1", status=MallStatus.ACTIVE)
    mall_2 = Mall.objects.create(organization=org_m1, name="Mall Two", code="ML2", status=MallStatus.ACTIVE)
    MallMembership.objects.create(
        mall=mall_1, organization_membership=mem_mo, role=MallRole.MALL_ADMIN, status=MallMembershipStatus.ACTIVE
    )
    MallMembership.objects.create(
        mall=mall_1, organization_membership=mem_lm, role=MallRole.LEASING_MANAGER, status=MallMembershipStatus.ACTIVE
    )
    MallMembership.objects.create(
        mall=mall_1, organization_membership=mem_mv, role=MallRole.MALL_VIEWER, status=MallMembershipStatus.ACTIVE
    )
    MallMembership.objects.create(
        mall=mall_1, organization_membership=mem_sm, role=MallRole.LEASING_MANAGER, status=MallMembershipStatus.SUSPENDED
    )

    f1 = MallFloor.objects.create(mall=mall_1, code="1F", name="First Floor", level_order=1)
    f2 = MallFloor.objects.create(mall=mall_2, code="1F", name="First Floor", level_order=1)
    u101 = MallUnit.objects.create(mall=mall_1, floor=f1, unit_number="101", area_sqft=Decimal("500.00"))
    u102 = MallUnit.objects.create(mall=mall_1, floor=f1, unit_number="102", area_sqft=Decimal("600.00"))
    u201 = MallUnit.objects.create(mall=mall_2, floor=f2, unit_number="201", area_sqft=Decimal("700.00"))

    org_sa = Organization.objects.create(name="P11B Tenant A Org")
    mem_sa = OrganizationMembership.objects.create(
        organization=org_sa, user=shop_a_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
    )
    mem_sa_staff = OrganizationMembership.objects.create(
        organization=org_sa, user=shop_a_staff, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
    )
    shop_a = shop_services.create_shop(
        org_sa.id, shop_a_owner, {"name": "Tenant A", "code": "TNA"}, owner_membership_id=mem_sa.id
    )
    br_a1 = shop_services.create_branch(shop_a.id, shop_a_owner, {"name": "A Primary", "code": "PA1"})
    br_a2 = shop_services.create_branch(shop_a.id, shop_a_owner, {"name": "A Kiosk", "code": "KA2"})
    shop_services.activate_shop(shop_a.id, shop_a_owner)
    from apps.shops.models import BranchAccessScope, ShopRole

    shop_services.assign_shop_member(shop_a.id, shop_a_owner, mem_sa_staff.id, ShopRole.SHOP_STAFF, BranchAccessScope.ALL_BRANCHES)
    prod_a = catalog_services.create_product(shop_a.id, shop_a_owner, {"name": "Private Jacket", "base_price": "2500.00"})

    org_sb = Organization.objects.create(name="P11B Tenant B Org")
    mem_sb = OrganizationMembership.objects.create(
        organization=org_sb, user=shop_b_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
    )
    shop_b = shop_services.create_shop(
        org_sb.id, shop_b_owner, {"name": "Tenant B", "code": "TNB"}, owner_membership_id=mem_sb.id
    )
    br_b1 = shop_services.create_branch(shop_b.id, shop_b_owner, {"name": "B Primary", "code": "PB1"})
    shop_services.activate_shop(shop_b.id, shop_b_owner)

    return {
        "mall_owner": mall_owner,
        "leasing_mgr": leasing_mgr,
        "mall_viewer": mall_viewer,
        "suspended_mgr": suspended_mgr,
        "shop_a_owner": shop_a_owner,
        "shop_a_staff": shop_a_staff,
        "shop_b_owner": shop_b_owner,
        "org_m1": org_m1,
        "mall_1": mall_1,
        "mall_2": mall_2,
        "f1": f1,
        "f2": f2,
        "u101": u101,
        "u102": u102,
        "u201": u201,
        "shop_a": shop_a,
        "br_a1": br_a1,
        "br_a2": br_a2,
        "prod_a": prod_a,
        "shop_b": shop_b,
        "br_b1": br_b1,
    }


class MallWorkflowPermissionsAndDeactivationTests(APITestCase):
    def setUp(self):
        self.env = _seed_mall_phase11b_fixture()
        self.c_mall_owner = APIClient()
        self.c_mall_owner.force_authenticate(user=self.env["mall_owner"])
        self.c_leasing = APIClient()
        self.c_leasing.force_authenticate(user=self.env["leasing_mgr"])
        self.c_viewer = APIClient()
        self.c_viewer.force_authenticate(user=self.env["mall_viewer"])
        self.c_susp = APIClient()
        self.c_susp.force_authenticate(user=self.env["suspended_mgr"])
        self.c_shop_a = APIClient()
        self.c_shop_a.force_authenticate(user=self.env["shop_a_owner"])
        self.c_shop_a_staff = APIClient()
        self.c_shop_a_staff.force_authenticate(user=self.env["shop_a_staff"])
        self.c_shop_b = APIClient()
        self.c_shop_b.force_authenticate(user=self.env["shop_b_owner"])

    def test_permissions_role_hierarchy_adr04_isolation_and_tampered_headers(self):
        m1 = self.env["mall_1"]
        shop_a = self.env["shop_a"]

        # Suspended membership & cross-org shop user denied on mall endpoints
        self.assertEqual(self.c_susp.get(f"/api/v1/malls/{m1.id}/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.c_shop_a.get(f"/api/v1/malls/{m1.id}/").status_code, status.HTTP_403_FORBIDDEN)

        # Tampered X-Mall-ID / X-Organization-ID headers rejected
        tampered = self.c_mall_owner.get(f"/api/v1/malls/{m1.id}/", HTTP_X_MALL_ID=str(self.env["mall_2"].id))
        self.assertEqual(tampered.status_code, status.HTTP_403_FORBIDDEN)

        # Viewer can GET summary, blocked on unit creation & lease invite
        viewer_sum = self.c_viewer.get(f"/api/v1/malls/{m1.id}/summary/")
        self.assertEqual(viewer_sum.status_code, status.HTTP_200_OK)
        self.assertEqual(viewer_sum.data["total_units"], 2)
        self.assertEqual(
            self.c_viewer.post(
                f"/api/v1/malls/{m1.id}/units/",
                {"floor_id": str(self.env["f1"].id), "unit_number": "199"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # LEASING_MANAGER cannot alter Mall top-level config or floors, CAN create units
        self.assertEqual(
            self.c_leasing.patch(f"/api/v1/malls/{m1.id}/", {"name": "Hijacked Mall"}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_leasing.post(
                f"/api/v1/malls/{m1.id}/floors/", {"code": "2F", "name": "Second"}, format="json"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_leasing.post(
                f"/api/v1/malls/{m1.id}/units/",
                {"floor_id": str(self.env["f1"].id), "unit_number": "103"},
                format="json",
            ).status_code,
            status.HTTP_201_CREATED,
        )

        # Activate a lease between shop_a / br_a1 and mall_1 / u101, then verify ADR 04 barrier
        inv = self.c_leasing.post(
            f"/api/v1/malls/{m1.id}/leases/invite/",
            {"unit_id": str(self.env["u101"].id), "shop_id": str(shop_a.id), "branch_id": str(self.env["br_a1"].id)},
            format="json",
            HTTP_IDEMPOTENCY_KEY="perm-inv-1",
        )
        self.assertEqual(inv.status_code, status.HTTP_201_CREATED)
        acc = self.c_shop_a.post(
            f"/api/v1/shops/{shop_a.id}/mall-leases/{inv.data['id']}/accept/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="perm-acc-1",
        )
        self.assertEqual(acc.status_code, status.HTTP_200_OK)

        # ADR 04: Mall Admin & Leasing Manager get ZERO access to occupying Shop A's private SaaS endpoints
        self.assertEqual(self.c_mall_owner.get(f"/api/v1/shops/{shop_a.id}/products/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.c_leasing.get(f"/api/v1/shops/{shop_a.id}/inventory/summary/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.c_mall_owner.get(f"/api/v1/shops/{shop_a.id}/pos/sales/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.c_mall_owner.get(f"/api/v1/shops/{shop_a.id}/customers/").status_code, status.HTTP_403_FORBIDDEN)

        # Shop B cannot view or accept Shop A's leases
        self.assertEqual(self.c_shop_b.get(f"/api/v1/shops/{shop_a.id}/mall-leases/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.c_shop_b.post(
                f"/api/v1/shops/{self.env['shop_b'].id}/mall-leases/{inv.data['id']}/accept/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cross-acc",
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_lease_workflows_idempotency_multi_unit_and_deactivation_409_protection(self):
        m1, m2 = self.env["mall_1"], self.env["mall_2"]
        u101, u102, u201 = self.env["u101"], self.env["u102"], self.env["u201"]
        shop_a, br_a1, br_a2 = self.env["shop_a"], self.env["br_a1"], self.env["br_a2"]

        # 1. Shop staff cannot initiate lease request (403); Shop Owner can request
        self.assertEqual(
            self.c_shop_a_staff.post(
                f"/api/v1/shops/{shop_a.id}/mall-leases/request/",
                {"mall_id": str(m1.id), "unit_id": str(u101.id), "branch_id": str(br_a1.id)},
                format="json",
                HTTP_IDEMPOTENCY_KEY="staff-req",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Pending REQUESTED leaves unit VACANT
        req_res = self.c_shop_a.post(
            f"/api/v1/shops/{shop_a.id}/mall-leases/request/",
            {"mall_id": str(m1.id), "unit_id": str(u101.id), "branch_id": str(br_a1.id), "notes": "Flagship corner"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="req-u101-1",
        )
        self.assertEqual(req_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(req_res.data["status"], MallLeaseStatus.REQUESTED)
        u101.refresh_from_db()
        self.assertEqual(u101.status, MallUnitStatus.VACANT)

        # Idempotent replay returns exact 201 payload; different payload with same key returns 409
        replay_res = self.c_shop_a.post(
            f"/api/v1/shops/{shop_a.id}/mall-leases/request/",
            {"mall_id": str(m1.id), "unit_id": str(u101.id), "branch_id": str(br_a1.id), "notes": "Flagship corner"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="req-u101-1",
        )
        self.assertEqual(replay_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(replay_res.data["id"], req_res.data["id"])
        conflict_res = self.c_shop_a.post(
            f"/api/v1/shops/{shop_a.id}/mall-leases/request/",
            {"mall_id": str(m1.id), "unit_id": str(u102.id), "branch_id": str(br_a1.id)},
            format="json",
            HTTP_IDEMPOTENCY_KEY="req-u101-1",
        )
        self.assertEqual(conflict_res.status_code, status.HTTP_409_CONFLICT)

        # Mall Leasing Manager approves request -> ACTIVE + u101 OCCUPIED
        app_res = self.c_leasing.post(
            f"/api/v1/malls/{m1.id}/leases/{req_res.data['id']}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="app-u101-1",
        )
        self.assertEqual(app_res.status_code, status.HTTP_200_OK)
        self.assertEqual(app_res.data["status"], MallLeaseStatus.ACTIVE)
        u101.refresh_from_db()
        self.assertEqual(u101.status, MallUnitStatus.OCCUPIED)

        # Same branch br_a1 CAN occupy a second unit (u102) in SAME mall_1
        inv2 = self.c_leasing.post(
            f"/api/v1/malls/{m1.id}/leases/invite/",
            {"unit_id": str(u102.id), "shop_id": str(shop_a.id), "branch_id": str(br_a1.id)},
            format="json",
            HTTP_IDEMPOTENCY_KEY="inv-u102-1",
        )
        self.assertEqual(inv2.status_code, status.HTTP_201_CREATED)
        acc2 = self.c_shop_a.post(
            f"/api/v1/shops/{shop_a.id}/mall-leases/{inv2.data['id']}/accept/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="acc-u102-1",
        )
        self.assertEqual(acc2.status_code, status.HTTP_200_OK)

        # Same branch br_a1 CANNOT occupy mall_2 (409)
        req_m2 = self.c_shop_a.post(
            f"/api/v1/shops/{shop_a.id}/mall-leases/request/",
            {"mall_id": str(m2.id), "unit_id": str(u201.id), "branch_id": str(br_a1.id)},
            format="json",
            HTTP_IDEMPOTENCY_KEY="req-m2-block",
        )
        self.assertEqual(req_m2.status_code, status.HTTP_409_CONFLICT)

        # Shop & Branch deactivation MUST fail with 409 while active leases exist (without terminating leases)
        deact_br = self.c_shop_a.delete(f"/api/v1/shops/{shop_a.id}/branches/{br_a1.id}/")
        self.assertEqual(deact_br.status_code, status.HTTP_409_CONFLICT)
        patch_br = self.c_shop_a.patch(
            f"/api/v1/shops/{shop_a.id}/branches/{br_a1.id}/",
            {"status": "INACTIVE"},
            format="json",
        )
        self.assertEqual(patch_br.status_code, status.HTTP_409_CONFLICT)
        deact_shop = self.c_shop_a.post(f"/api/v1/shops/{shop_a.id}/deactivate/", {})
        self.assertEqual(deact_shop.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(MallLease.objects.filter(branch=br_a1, status=MallLeaseStatus.ACTIVE).count(), 2)

        # Existing non-leased branch br_a2 CAN still deactivate normally (regression protection)
        deact_other = self.c_shop_a.delete(f"/api/v1/shops/{shop_a.id}/branches/{br_a2.id}/")
        self.assertEqual(deact_other.status_code, status.HTTP_200_OK)

        # Terminate u101 by mall & vacate u102 by shop -> units release to VACANT
        term1 = self.c_leasing.post(
            f"/api/v1/malls/{m1.id}/leases/{app_res.data['id']}/terminate/",
            {"reason": "Renovation move"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="term-u101-1",
        )
        self.assertEqual(term1.status_code, status.HTTP_200_OK)
        u101.refresh_from_db()
        self.assertEqual(u101.status, MallUnitStatus.VACANT)

        vac2 = self.c_shop_a.post(
            f"/api/v1/shops/{shop_a.id}/mall-leases/{acc2.data['id']}/vacate/",
            {"reason": "Closing second unit"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="vac-u102-1",
        )
        self.assertEqual(vac2.status_code, status.HTTP_200_OK)
        u102.refresh_from_db()
        self.assertEqual(u102.status, MallUnitStatus.VACANT)

        # After leases end, br_a1 / shop_a deactivation is permitted
        self.assertEqual(
            self.c_shop_a.post(f"/api/v1/shops/{shop_a.id}/deactivate/", {}).status_code,
            status.HTTP_200_OK,
        )

    def test_mall_summary_contains_no_private_shop_data_and_reject_transitions(self):
        m1, u101, shop_a, br_a1 = self.env["mall_1"], self.env["u101"], self.env["shop_a"], self.env["br_a1"]
        req_res = self.c_shop_a.post(
            f"/api/v1/shops/{shop_a.id}/mall-leases/request/",
            {"mall_id": str(m1.id), "unit_id": str(u101.id), "branch_id": str(br_a1.id)},
            format="json",
            HTTP_IDEMPOTENCY_KEY="req-rej-1",
        )
        rej_res = self.c_leasing.post(
            f"/api/v1/malls/{m1.id}/leases/{req_res.data['id']}/reject/",
            {"reason": "Category duplicate on 1F"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rej-1",
        )
        self.assertEqual(rej_res.status_code, status.HTTP_200_OK)
        self.assertEqual(rej_res.data["status"], MallLeaseStatus.REJECTED)

        summary = self.c_mall_owner.get(f"/api/v1/malls/{m1.id}/summary/")
        self.assertEqual(summary.status_code, status.HTTP_200_OK)
        self.assertEqual(
            set(summary.data.keys()),
            {
                "mall_id",
                "mall_name",
                "status",
                "total_floors",
                "total_units",
                "occupied_units",
                "vacant_units",
                "maintenance_units",
                "occupancy_rate_pct",
                "active_leases_count",
                "pending_requests_count",
                "pending_invites_count",
            },
        )

    def test_audit_regressions_header_validation_mall_demotion_and_snapshot_hash(self):
        m1, u101, shop_a, br_a1 = self.env["mall_1"], self.env["u101"], self.env["shop_a"], self.env["br_a1"]

        # Malformed X-Organization-ID on GET /api/v1/malls/ returns 400 cleanly (never 500)
        bad_hdr = self.c_mall_owner.get("/api/v1/malls/", HTTP_X_ORGANIZATION_ID="not-a-uuid")
        self.assertEqual(bad_hdr.status_code, status.HTTP_400_BAD_REQUEST)

        # Mismatched X-Organization-ID on POST /api/v1/malls/ returns 403 Forbidden
        tampered_create = self.c_mall_owner.post(
            "/api/v1/malls/",
            {"organization_id": str(self.env["org_m1"].id), "name": "Tampered Mall", "code": "TMP1"},
            format="json",
            HTTP_X_ORGANIZATION_ID=str(shop_a.organization_id),
        )
        self.assertEqual(tampered_create.status_code, status.HTTP_403_FORBIDDEN)

        # Idempotency hash includes directory_name_snapshot
        inv = self.c_leasing.post(
            f"/api/v1/malls/{m1.id}/leases/invite/",
            {
                "unit_id": str(u101.id),
                "shop_id": str(shop_a.id),
                "branch_id": str(br_a1.id),
                "directory_name_snapshot": "Brand Flagship",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="audit-snap-key",
        )
        self.assertEqual(inv.status_code, status.HTTP_201_CREATED)
        inv_conflict = self.c_leasing.post(
            f"/api/v1/malls/{m1.id}/leases/invite/",
            {
                "unit_id": str(u101.id),
                "shop_id": str(shop_a.id),
                "branch_id": str(br_a1.id),
                "directory_name_snapshot": "Different Label",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="audit-snap-key",
        )
        self.assertEqual(inv_conflict.status_code, status.HTTP_409_CONFLICT)

        # Activate lease then verify ACTIVE -> PENDING_SETUP transition on mall is blocked (409)
        self.assertEqual(
            self.c_shop_a.post(
                f"/api/v1/shops/{shop_a.id}/mall-leases/{inv.data['id']}/accept/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="audit-snap-acc",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self.c_mall_owner.patch(
                f"/api/v1/malls/{m1.id}/",
                {"status": MallStatus.PENDING_SETUP},
                format="json",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )


class MallLeasePostgresConcurrencyTests(TransactionTestCase):
    def test_concurrent_competing_requests_for_same_unit_activate_only_one(self):
        env = _seed_mall_phase11b_fixture()
        l_a, _ = mall_services.request_unit_lease(
            env["shop_a"].id,
            env["shop_a_owner"],
            {"mall_id": env["mall_1"].id, "unit_id": env["u101"].id, "branch_id": env["br_a1"].id},
            raw_header_key="conc-req-a",
        )
        l_b, _ = mall_services.request_unit_lease(
            env["shop_b"].id,
            env["shop_b_owner"],
            {"mall_id": env["mall_1"].id, "unit_id": env["u101"].id, "branch_id": env["br_b1"].id},
            raw_header_key="conc-req-b",
        )

        barrier = threading.Barrier(2)

        def approve_worker(lease_id, key):
            connections.close_all()
            barrier.wait()
            try:
                mall_services.approve_shop_lease_request(
                    env["mall_1"].id, lease_id, env["mall_owner"], raw_header_key=key
                )
                return "ok"
            except Exception as exc:
                return type(exc).__name__
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(approve_worker, l_a["id"], "conc-app-a")
            f2 = pool.submit(approve_worker, l_b["id"], "conc-app-b")
            outcomes = [f1.result(), f2.result()]

        self.assertEqual(outcomes.count("ok"), 1)
        self.assertEqual(MallLease.objects.filter(unit=env["u101"], status=MallLeaseStatus.ACTIVE).count(), 1)
        self.assertEqual(MallUnit.objects.get(pk=env["u101"].id).status, MallUnitStatus.OCCUPIED)
        self.assertEqual(MallOperation.objects.filter(is_finalized=False).count(), 0)

    def test_concurrent_accept_in_two_malls_by_same_branch_allows_only_one_mall(self):
        env = _seed_mall_phase11b_fixture()
        inv1, _ = mall_services.invite_branch_to_unit(
            env["mall_1"].id,
            env["mall_owner"],
            {"unit_id": env["u101"].id, "shop_id": env["shop_a"].id, "branch_id": env["br_a1"].id},
            raw_header_key="conc-inv-m1",
        )
        inv2, _ = mall_services.invite_branch_to_unit(
            env["mall_2"].id,
            env["mall_owner"],
            {"unit_id": env["u201"].id, "shop_id": env["shop_a"].id, "branch_id": env["br_a1"].id},
            raw_header_key="conc-inv-m2",
        )

        barrier = threading.Barrier(2)

        def accept_worker(lease_id, key):
            connections.close_all()
            barrier.wait()
            try:
                mall_services.accept_mall_lease_invitation(
                    env["shop_a"].id, lease_id, env["shop_a_owner"], raw_header_key=key
                )
                return "ok"
            except Exception as exc:
                return type(exc).__name__
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(accept_worker, inv1["id"], "conc-acc-m1")
            f2 = pool.submit(accept_worker, inv2["id"], "conc-acc-m2")
            outcomes = [f1.result(), f2.result()]

        self.assertEqual(outcomes.count("ok"), 1)
        active_malls = set(
            MallLease.objects.filter(branch=env["br_a1"], status=MallLeaseStatus.ACTIVE).values_list("mall_id", flat=True)
        )
        self.assertEqual(len(active_malls), 1)
        self.assertEqual(MallOperation.objects.filter(is_finalized=False).count(), 0)


class MallPhase11CApisAndDiscoveryTests(APITestCase):
    """Phase 11C tests: Mall Membership APIs, Public Mall Directory, and ?mall_slug= discovery."""

    def setUp(self):
        self.env = _seed_mall_phase11b_fixture()
        self.c_owner = APIClient()
        self.c_owner.force_authenticate(user=self.env["mall_owner"])
        self.c_leasing = APIClient()
        self.c_leasing.force_authenticate(user=self.env["leasing_mgr"])
        self.c_viewer = APIClient()
        self.c_viewer.force_authenticate(user=self.env["mall_viewer"])
        self.c_anon = APIClient()

        # Extra users inside org_m1 for MallMembership management tests
        self.u_ops_admin = User.objects.create_user(email="m11c_ops_admin@r1.test", password="Password123!")
        self.mem_ops_admin = OrganizationMembership.objects.create(
            organization=self.env["org_m1"],
            user=self.u_ops_admin,
            role=OrganizationRole.MANAGER,
            status=MembershipStatus.ACTIVE,
        )
        self.u_ops_staff = User.objects.create_user(email="m11c_ops_staff@r1.test", password="Password123!")
        self.mem_ops_staff = OrganizationMembership.objects.create(
            organization=self.env["org_m1"],
            user=self.u_ops_staff,
            role=OrganizationRole.STAFF,
            status=MembershipStatus.ACTIVE,
        )
        self.u_invited = User.objects.create_user(email="m11c_invited@r1.test", password="Password123!")
        self.mem_invited = OrganizationMembership.objects.create(
            organization=self.env["org_m1"],
            user=self.u_invited,
            role=OrganizationRole.STAFF,
            status=MembershipStatus.INVITED,
        )

    def _activate_lease_direct(self, mall, unit, shop, branch, *, key):
        inv, status_code = mall_services.invite_branch_to_unit(
            mall.id,
            self.env["mall_owner"],
            {"unit_id": unit.id, "shop_id": shop.id, "branch_id": branch.id},
            raw_header_key=f"{key}-inv",
        )
        self.assertIn(status_code, (200, 201))
        shop_owner = shop.memberships.get(role="SHOP_OWNER").organization_membership.user
        acc, acc_code = mall_services.accept_mall_lease_invitation(
            shop.id, inv["id"], shop_owner, raw_header_key=f"{key}-acc"
        )
        self.assertEqual(acc_code, 200)
        return acc

    def test_mall_membership_management_roles_anti_escalation_and_isolation(self):
        members_url = f"/api/v1/malls/{self.env['mall_1'].id}/members/"

        # Org Owner can list members (including suspended)
        r_list = self.c_owner.get(members_url)
        self.assertEqual(r_list.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(r_list.data["results"]), 4)
        for row in r_list.data["results"]:
            self.assertNotIn("shop_id", row)
            self.assertNotIn("cost_price", row)

        # Leasing Manager can list ONLY ACTIVE members, CANNOT assign/edit members
        r_lm_list = self.c_leasing.get(members_url)
        self.assertEqual(r_lm_list.status_code, status.HTTP_200_OK)
        self.assertTrue(all(m["status"] == MallMembershipStatus.ACTIVE for m in r_lm_list.data["results"]))
        self.assertEqual(
            self.c_leasing.post(
                members_url,
                {"organization_membership_id": str(self.mem_ops_staff.id), "role": MallRole.MALL_STAFF},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Cross-org membership rejected 400
        foreign_org_mem = self.env["shop_a"].memberships.first().organization_membership
        self.assertEqual(
            self.c_owner.post(
                members_url,
                {"organization_membership_id": str(foreign_org_mem.id), "role": MallRole.MALL_STAFF},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Non-ACTIVE org membership (INVITED) rejected 400
        self.assertEqual(
            self.c_owner.post(
                members_url,
                {"organization_membership_id": str(self.mem_invited.id), "role": MallRole.MALL_STAFF},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Org Owner assigns u_ops_admin as MALL_ADMIN
        r_add_admin = self.c_owner.post(
            members_url,
            {"organization_membership_id": str(self.mem_ops_admin.id), "role": MallRole.MALL_ADMIN},
            format="json",
        )
        self.assertEqual(r_add_admin.status_code, status.HTTP_201_CREATED)
        admin_member_id = r_add_admin.data["id"]

        # Non-Org-Admin MALL_ADMIN can add MALL_STAFF, CANNOT add MALL_ADMIN
        c_mall_admin = APIClient()
        c_mall_admin.force_authenticate(user=self.u_ops_admin)
        self.assertEqual(
            c_mall_admin.post(
                members_url,
                {"organization_membership_id": str(self.mem_ops_staff.id), "role": MallRole.MALL_ADMIN},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        r_add_staff = c_mall_admin.post(
            members_url,
            {"organization_membership_id": str(self.mem_ops_staff.id), "role": MallRole.MALL_STAFF},
            format="json",
        )
        self.assertEqual(r_add_staff.status_code, status.HTTP_201_CREATED)
        staff_member_id = r_add_staff.data["id"]

        # Non-Org-Admin MALL_ADMIN CANNOT modify another MALL_ADMIN
        owner_mall_mem = MallMembership.objects.get(
            mall=self.env["mall_1"], organization_membership__user=self.env["mall_owner"]
        )
        self.assertEqual(
            c_mall_admin.patch(
                f"{members_url}{owner_mall_mem.id}/",
                {"status": MallMembershipStatus.SUSPENDED},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Suspending u_ops_staff immediately revokes mall access; Org Owner can suspend MALL_ADMIN
        self.assertEqual(
            c_mall_admin.patch(
                f"{members_url}{staff_member_id}/",
                {"status": MallMembershipStatus.SUSPENDED},
                format="json",
            ).status_code,
            status.HTTP_200_OK,
        )
        c_staff = APIClient()
        c_staff.force_authenticate(user=self.u_ops_staff)
        self.assertEqual(c_staff.get(f"/api/v1/malls/{self.env['mall_1'].id}/").status_code, status.HTTP_403_FORBIDDEN)

        # Reactivate staff -> regains access
        self.assertEqual(
            self.c_owner.patch(
                f"{members_url}{staff_member_id}/",
                {"status": MallMembershipStatus.ACTIVE},
                format="json",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(c_staff.get(f"/api/v1/malls/{self.env['mall_1'].id}/").status_code, status.HTTP_200_OK)

        # Non-Org-Admin MALL_ADMIN CANNOT escalate themselves or edit MALL_ADMIN
        self.assertEqual(
            c_mall_admin.patch(
                f"{members_url}{admin_member_id}/",
                {"status": MallMembershipStatus.SUSPENDED},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_public_mall_directory_visibility_grouping_privacy_and_queries(self):
        mall_1 = self.env["mall_1"]
        mall_2 = self.env["mall_2"]
        mall_draft = Mall.objects.create(
            organization=self.env["org_m1"], name="Hidden Pending Mall", code="HDM", status=MallStatus.PENDING_SETUP
        )
        mall_private = Mall.objects.create(
            organization=self.env["org_m1"],
            name="Private Hidden Mall",
            code="PHM",
            status=MallStatus.ACTIVE,
            is_public_directory_enabled=False,
        )

        # Enable marketplace opt-in on shop_a (br_a1 is primary), keep shop_b offline-only
        self.env["shop_a"].is_marketplace_enabled = True
        self.env["shop_a"].save(update_fields=["is_marketplace_enabled", "updated_at"])

        # Lease BOTH u101 and u102 in mall_1 to shop_a/br_a1 (multi-unit store), plus u201 in mall_2 to shop_b/br_b1
        f1 = self.env["f1"]
        u103 = MallUnit.objects.create(mall=mall_1, floor=f1, unit_number="103", area_sqft=Decimal("400.00"))
        self._activate_lease_direct(mall_1, self.env["u101"], self.env["shop_a"], self.env["br_a1"], key="dir-a-u101")
        self._activate_lease_direct(mall_1, self.env["u102"], self.env["shop_a"], self.env["br_a1"], key="dir-a-u102")
        self._activate_lease_direct(mall_1, u103, self.env["shop_b"], self.env["br_b1"], key="dir-b-u103")

        # Also create an INVITED (pending) lease on mall_2 using unleased br_a2 so we prove pending leases never leak publicly
        u202 = MallUnit.objects.create(mall=mall_2, floor=self.env["f2"], unit_number="202", area_sqft=Decimal("300.00"))
        mall_services.invite_branch_to_unit(
            mall_2.id,
            self.env["mall_owner"],
            {"unit_id": u202.id, "shop_id": self.env["shop_a"].id, "branch_id": self.env["br_a2"].id},
            raw_header_key="dir-pending-inv",
        )

        # Bounded query count on public mall list & detail (zero N+1)
        with self.assertNumQueries(2):
            r_list = self.c_anon.get("/api/v1/marketplace/malls/")
        self.assertEqual(r_list.status_code, status.HTTP_200_OK)
        slugs = [m["slug"] for m in r_list.data["results"]]
        self.assertIn(mall_1.slug, slugs)
        self.assertIn(mall_2.slug, slugs)
        self.assertNotIn(mall_draft.slug, slugs)
        self.assertNotIn(mall_private.slug, slugs)

        # Draft & private directory malls return 404 publicly
        self.assertEqual(self.c_anon.get(f"/api/v1/marketplace/malls/{mall_draft.slug}/").status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.c_anon.get(f"/api/v1/marketplace/malls/{mall_private.slug}/").status_code, status.HTTP_404_NOT_FOUND)

        with self.assertNumQueries(3):
            r_detail = self.c_anon.get(f"/api/v1/marketplace/malls/{mall_1.slug}/")
        self.assertEqual(r_detail.status_code, status.HTTP_200_OK)
        self.assertEqual(r_detail.data["active_store_count"], 2)

        stores_by_name = {s["display_name"]: s for s in r_detail.data["directory_stores"]}
        self.assertEqual(set(stores_by_name.keys()), {"Tenant A", "Tenant B"})

        store_a = stores_by_name["Tenant A"]
        self.assertEqual([u["unit_number"] for u in store_a["units"]], ["101", "102"])
        self.assertTrue(store_a["is_marketplace_enabled"])
        self.assertEqual(store_a["marketplace_shop_slug"], self.env["shop_a"].slug)

        store_b = stores_by_name["Tenant B"]
        self.assertEqual([u["unit_number"] for u in store_b["units"]], ["103"])
        self.assertFalse(store_b["is_marketplace_enabled"])
        self.assertIsNone(store_b["marketplace_shop_slug"])

        # Strict privacy verification: zero private SaaS / lease fields
        forbidden_keys = {
            "id",
            "lease_number",
            "lease_id",
            "organization_id",
            "shop_id",
            "branch_id",
            "tax_identifier",
            "cost_price",
            "on_hand",
            "reserved",
            "notes",
            "start_date",
            "end_date",
            "contact_email",
            "contact_phone",
        }
        for top_key in ("id", "organization_id", "code", "created_at"):
            self.assertNotIn(top_key, r_detail.data)
        for st in r_detail.data["directory_stores"]:
            self.assertEqual(set(st.keys()) & forbidden_keys, set())

        # Mall 2 had only a pending INVITED lease, so active_store_count == 0
        r_m2 = self.c_anon.get(f"/api/v1/marketplace/malls/{mall_2.slug}/")
        self.assertEqual(r_m2.status_code, status.HTTP_200_OK)
        self.assertEqual(r_m2.data["directory_stores"], [])

    def test_marketplace_shops_and_products_mall_slug_filter_and_deduplication(self):
        from apps.inventory import services as inv_services
        from apps.marketplace import services as mkt_services
        from apps.marketplace.models import MarketplaceListingStatus

        mall_1 = self.env["mall_1"]
        shop_a = self.env["shop_a"]
        shop_b = self.env["shop_b"]
        br_a1 = self.env["br_a1"]
        br_a2 = self.env["br_a2"]

        # Prepare shop_a as active marketplace merchant with published product + stock at br_a1
        shop_a.is_marketplace_enabled = True
        shop_a.save(update_fields=["is_marketplace_enabled", "updated_at"])
        catalog_services.activate_product(shop_a.id, self.env["prod_a"].id, self.env["shop_a_owner"])
        var_a = catalog_services.create_variant(
            shop_a.id,
            self.env["prod_a"].id,
            self.env["shop_a_owner"],
            {"size": "M", "color": "Navy", "sku": "TNA-JKT-M"},
        )
        inv_services.record_stock_receipt(
            shop_a.id,
            br_a1.id,
            self.env["shop_a_owner"],
            {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": var_a.id, "quantity": 6}]},
            raw_header_key="mkt-mall-stock-a",
        )
        lst_a = mkt_services.create_marketplace_listing(
            shop_a.id,
            self.env["shop_a_owner"],
            {
                "product_id": self.env["prod_a"].id,
                "title_override": "Mall 1 Jacket",
                "variant_offers": [{"variant_id": var_a.id, "is_listed": True}],
            },
        )
        mkt_services.transition_marketplace_listing_status(
            shop_a.id, lst_a.id, self.env["shop_a_owner"], MarketplaceListingStatus.PUBLISHED
        )

        # Create standalone marketplace shop_c (NOT leased inside mall_1)
        u_c = User.objects.create_user(email="m11c_shop_c@r1.test", password="Password123!")
        org_c = Organization.objects.create(name="P11C Standalone Org")
        mem_c = OrganizationMembership.objects.create(
            organization=org_c, user=u_c, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        shop_c = shop_services.create_shop(
            org_c.id, u_c, {"name": "Standalone Atelier", "code": "STA"}, owner_membership_id=mem_c.id
        )
        br_c1 = shop_services.create_branch(shop_c.id, u_c, {"name": "C Primary", "code": "PC1"})
        shop_services.activate_shop(shop_c.id, u_c)
        shop_c.is_marketplace_enabled = True
        shop_c.save(update_fields=["is_marketplace_enabled", "updated_at"])
        prod_c = catalog_services.create_product(shop_c.id, u_c, {"name": "Street Shirt", "base_price": "900.00"})
        catalog_services.activate_product(shop_c.id, prod_c.id, u_c)
        var_c = catalog_services.create_variant(shop_c.id, prod_c.id, u_c, {"size": "L", "color": "White", "sku": "STA-SH-L"})
        inv_services.record_stock_receipt(
            shop_c.id,
            br_c1.id,
            u_c,
            {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": var_c.id, "quantity": 4}]},
            raw_header_key="mkt-mall-stock-c",
        )
        lst_c = mkt_services.create_marketplace_listing(
            shop_c.id,
            u_c,
            {
                "product_id": prod_c.id,
                "title_override": "Standalone Street Shirt",
                "variant_offers": [{"variant_id": var_c.id, "is_listed": True}],
            },
        )
        mkt_services.transition_marketplace_listing_status(
            shop_c.id, lst_c.id, u_c, MarketplaceListingStatus.PUBLISHED
        )

        # Occupy TWO units (u101 and u102) in mall_1 with shop_a/br_a1, and u103 with offline shop_b
        u103 = MallUnit.objects.create(mall=mall_1, floor=self.env["f1"], unit_number="103", area_sqft=Decimal("350.00"))
        self._activate_lease_direct(mall_1, self.env["u101"], shop_a, br_a1, key="flt-a-u101")
        self._activate_lease_direct(mall_1, self.env["u102"], shop_a, br_a1, key="flt-a-u102")
        self._activate_lease_direct(mall_1, u103, shop_b, self.env["br_b1"], key="flt-b-u103")

        # 1. Without mall_slug -> both shop_a & shop_c visible (regression)
        r_all_shops = self.c_anon.get("/api/v1/marketplace/shops/")
        r_all_prods = self.c_anon.get("/api/v1/marketplace/products/")
        self.assertEqual(r_all_shops.status_code, status.HTTP_200_OK)
        self.assertEqual(r_all_prods.status_code, status.HTTP_200_OK)
        self.assertEqual({s["slug"] for s in r_all_shops.data["results"]}, {shop_a.slug, shop_c.slug})
        self.assertEqual({p["title"] for p in r_all_prods.data["results"]}, {"Mall 1 Jacket", "Standalone Street Shirt"})

        # 2. With ?mall_slug=mall_1.slug -> ONLY shop_a & its listing appear ONCE (no duplicates from 2 units!)
        r_m_shops = self.c_anon.get(f"/api/v1/marketplace/shops/?mall_slug={mall_1.slug}")
        r_m_prods = self.c_anon.get(f"/api/v1/marketplace/products/?mall_slug={mall_1.slug}")
        self.assertEqual(r_m_shops.status_code, status.HTTP_200_OK)
        self.assertEqual(r_m_prods.status_code, status.HTTP_200_OK)
        self.assertEqual(len(r_m_shops.data["results"]), 1)
        self.assertEqual(r_m_shops.data["results"][0]["slug"], shop_a.slug)
        self.assertEqual(len(r_m_prods.data["results"]), 1)
        self.assertEqual(r_m_prods.data["results"][0]["title"], "Mall 1 Jacket")

        # 3. Switching shop_a's default_fulfillment_branch to br_a2 (NOT in mall_1) excludes shop_a from ?mall_slug=mall_1
        mkt_services.update_shop_marketplace_settings(
            shop_a.id,
            self.env["shop_a_owner"],
            {"default_fulfillment_branch_id": br_a2.id},
        )
        r_switched = self.c_anon.get(f"/api/v1/marketplace/products/?mall_slug={mall_1.slug}")
        self.assertEqual(r_switched.status_code, status.HTTP_200_OK)
        self.assertEqual(r_switched.data["results"], [])
        r_switched_dir = self.c_anon.get(f"/api/v1/marketplace/malls/{mall_1.slug}/")
        dir_a = next(s for s in r_switched_dir.data["directory_stores"] if s["display_name"] == "Tenant A")
        self.assertFalse(dir_a["is_marketplace_enabled"])
        self.assertIsNone(dir_a["marketplace_shop_slug"])

        # Switch back to br_a1 -> reappears cleanly; disabling public directory hides ?mall_slug=
        mkt_services.update_shop_marketplace_settings(
            shop_a.id,
            self.env["shop_a_owner"],
            {"default_fulfillment_branch_id": br_a1.id},
        )
        mall_1.is_public_directory_enabled = False
        mall_1.save(update_fields=["is_public_directory_enabled", "updated_at"])
        r_hidden = self.c_anon.get(f"/api/v1/marketplace/shops/?mall_slug={mall_1.slug}")
        self.assertEqual(r_hidden.status_code, status.HTTP_200_OK)
        self.assertEqual(r_hidden.data["results"], [])
