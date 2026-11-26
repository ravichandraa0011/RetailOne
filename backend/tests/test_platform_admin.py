from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.inventory import services as inv_services
from apps.malls import services as mall_services
from apps.malls.models import Mall, MallFloor, MallLease, MallLeaseStatus, MallStatus, MallUnit
from apps.organizations.models import MembershipStatus, Organization, OrganizationMembership, OrganizationRole
from apps.payments.models import PaymentProviderType, SellerKYCStatus, SellerMerchantProfile
from apps.platform_admin import services as platform_services
from apps.platform_admin.models import (
    PlatformAuditAction,
    PlatformAuditLog,
    PlatformOperator,
    PlatformOperatorRole,
    PlatformTargetType,
)
from apps.shops import services as shop_services
from apps.shops.models import BranchStatus, ShopStatus

User = get_user_model()


class PlatformGovernanceAndAuditTests(APITestCase):
    def setUp(self):
        self.platform_admin_user = User.objects.create_user(
            email="p12_admin@retailone.test", password="Password123!"
        )
        self.platform_admin_op = PlatformOperator.objects.create(
            user=self.platform_admin_user,
            role=PlatformOperatorRole.PLATFORM_ADMIN,
            is_active=True,
            notes="Primary compliance & platform admin",
        )
        self.reviewer_user = User.objects.create_user(
            email="p12_reviewer@retailone.test", password="Password123!"
        )
        self.reviewer_op = PlatformOperator.objects.create(
            user=self.reviewer_user,
            role=PlatformOperatorRole.COMPLIANCE_REVIEWER,
            is_active=True,
        )
        self.inactive_op_user = User.objects.create_user(
            email="p12_inactive_op@retailone.test", password="Password123!", is_superuser=True
        )
        self.inactive_op = PlatformOperator.objects.create(
            user=self.inactive_op_user,
            role=PlatformOperatorRole.PLATFORM_ADMIN,
            is_active=False,
        )
        self.staff_only_user = User.objects.create_user(
            email="p12_staff_only@retailone.test", password="Password123!", is_staff=True
        )

        self.org_owner = User.objects.create_user(email="p12_org_owner@r1.test", password="Password123!")
        self.mall_owner = User.objects.create_user(email="p12_mall_owner@r1.test", password="Password123!")
        self.buyer = User.objects.create_user(email="p12_buyer@r1.test", password="Password123!")

        self.org = Organization.objects.create(name="P12 Tenant Org", legal_name="P12 Apparel Pvt Ltd")
        self.mem_org_owner = OrganizationMembership.objects.create(
            organization=self.org, user=self.org_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.shop_active = shop_services.create_shop(
            self.org.id, self.org_owner, {"name": "P12 Flagship", "code": "P12F"}, owner_membership_id=self.mem_org_owner.id
        )
        self.br_active = shop_services.create_branch(
            self.shop_active.id, self.org_owner, {"name": "Main Branch", "code": "MB1"}
        )
        shop_services.activate_shop(self.shop_active.id, self.org_owner)

        self.shop_inactive = shop_services.create_shop(
            self.org.id, self.org_owner, {"name": "P12 Dormant", "code": "P12D"}, owner_membership_id=self.mem_org_owner.id
        )
        shop_services.create_branch(self.shop_inactive.id, self.org_owner, {"name": "Dormant Main", "code": "DM1"})
        shop_services.activate_shop(self.shop_inactive.id, self.org_owner)
        shop_services.deactivate_shop(self.shop_inactive.id, self.org_owner)

        self.org_mall = Organization.objects.create(name="P12 Mall Holdings")
        OrganizationMembership.objects.create(
            organization=self.org_mall, user=self.mall_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mall_active = Mall.objects.create(
            organization=self.org_mall, name="Grand Atrium", code="GA1", status=MallStatus.ACTIVE
        )
        self.mall_inactive = Mall.objects.create(
            organization=self.org_mall, name="Closed Annex", code="CA2", status=MallStatus.INACTIVE
        )
        self.floor_1 = MallFloor.objects.create(mall=self.mall_active, code="1F", name="First", level_order=1)
        self.unit_101 = MallUnit.objects.create(
            mall=self.mall_active, floor=self.floor_1, unit_number="101", area_sqft=Decimal("450.00")
        )
        inv, _ = mall_services.invite_branch_to_unit(
            self.mall_active.id,
            self.mall_owner,
            {"unit_id": self.unit_101.id, "shop_id": self.shop_active.id, "branch_id": self.br_active.id},
            raw_header_key="p12-seed-inv",
        )
        mall_services.accept_mall_lease_invitation(
            self.shop_active.id, inv["id"], self.org_owner, raw_header_key="p12-seed-acc"
        )

        self.kyc_pending = SellerMerchantProfile.objects.create(
            shop=self.shop_active,
            provider=PaymentProviderType.SANDBOX_MOCK,
            provider_account_id="acc_p12_ready_001",
            kyc_status=SellerKYCStatus.PENDING_KYC,
            bank_account_last4="4321",
            settlements_enabled=False,
        )
        self.kyc_missing_acct = SellerMerchantProfile.objects.create(
            shop=self.shop_inactive,
            provider=PaymentProviderType.SANDBOX_MOCK,
            provider_account_id="",
            kyc_status=SellerKYCStatus.PENDING_KYC,
        )

        self.c_anon = APIClient()
        self.c_admin = APIClient()
        self.c_admin.force_authenticate(user=self.platform_admin_user)
        self.c_reviewer = APIClient()
        self.c_reviewer.force_authenticate(user=self.reviewer_user)
        self.c_inactive_op = APIClient()
        self.c_inactive_op.force_authenticate(user=self.inactive_op_user)
        self.c_staff_only = APIClient()
        self.c_staff_only.force_authenticate(user=self.staff_only_user)
        self.c_org_owner = APIClient()
        self.c_org_owner.force_authenticate(user=self.org_owner)
        self.c_mall_owner = APIClient()
        self.c_mall_owner.force_authenticate(user=self.mall_owner)
        self.c_buyer = APIClient()
        self.c_buyer.force_authenticate(user=self.buyer)

    def test_authorization_boundaries_privilege_isolation_and_spoofed_headers(self):
        # Unauthenticated blocked cleanly (401)
        self.assertEqual(self.c_anon.get("/api/v1/platform/health-summary/").status_code, status.HTTP_401_UNAUTHORIZED)

        # Tenant org owner, shop owner, mall owner, buyer, plain is_staff, and deactivated operator get 403
        for client in (self.c_org_owner, self.c_mall_owner, self.c_buyer, self.c_staff_only, self.c_inactive_op):
            self.assertEqual(
                client.get(
                    "/api/v1/platform/health-summary/",
                    HTTP_X_PLATFORM_ROLE="PLATFORM_ADMIN",
                    HTTP_X_IS_SUPERUSER="true",
                    HTTP_X_ORGANIZATION_ID=str(self.org.id),
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                client.post(
                    f"/api/v1/platform/shops/{self.shop_active.id}/suspend/",
                    {"reason": "Unauthorized escalation attempt"},
                    format="json",
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )

        # Public register and /auth/me/ cannot grant is_staff, is_superuser, or platform privilege
        reg_res = self.c_anon.post(
            "/api/v1/auth/register/",
            {
                "email": "p12_attacker@r1.test",
                "password": "Password123!",
                "password_confirm": "Password123!",
                "is_staff": True,
                "is_superuser": True,
            },
            format="json",
        )
        self.assertEqual(reg_res.status_code, status.HTTP_201_CREATED)
        self.assertFalse(reg_res.data["user"]["is_platform_operator"])
        self.assertIsNone(reg_res.data["user"]["platform_role"])
        attacker = User.objects.get(email="p12_attacker@r1.test")
        self.assertFalse(attacker.is_staff)
        self.assertFalse(attacker.is_superuser)
        c_att = APIClient()
        c_att.force_authenticate(user=attacker)
        self.assertEqual(
            c_att.patch("/api/v1/auth/me/", {"is_superuser": True}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(c_att.get("/api/v1/platform/health-summary/").status_code, status.HTTP_403_FORBIDDEN)

        # /api/v1/auth/me/ & login reflect authoritative server-side platform privilege (never plain is_staff)
        me_admin = self.c_admin.get("/api/v1/auth/me/").data
        self.assertTrue(me_admin["is_platform_operator"])
        self.assertEqual(me_admin["platform_role"], PlatformOperatorRole.PLATFORM_ADMIN)

        me_rev = self.c_reviewer.get("/api/v1/auth/me/").data
        self.assertTrue(me_rev["is_platform_operator"])
        self.assertEqual(me_rev["platform_role"], PlatformOperatorRole.COMPLIANCE_REVIEWER)

        me_staff = self.c_staff_only.get("/api/v1/auth/me/").data
        self.assertFalse(me_staff["is_platform_operator"])
        self.assertIsNone(me_staff["platform_role"])

        me_inact = self.c_inactive_op.get("/api/v1/auth/me/").data
        self.assertFalse(me_inact["is_platform_operator"])
        self.assertIsNone(me_inact["platform_role"])

        me_owner = self.c_org_owner.get("/api/v1/auth/me/").data
        self.assertFalse(me_owner["is_platform_operator"])
        self.assertIsNone(me_owner["platform_role"])

        # Platform operator does NOT receive implicit access to tenant SaaS POS/inventory/customers/malls endpoints
        self.assertEqual(
            self.c_admin.get(
                f"/api/v1/shops/{self.shop_active.id}/products/",
                HTTP_X_ORGANIZATION_ID=str(self.org.id),
                HTTP_X_SHOP_ID=str(self.shop_active.id),
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_admin.get(f"/api/v1/shops/{self.shop_active.id}/inventory/summary/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_admin.get(f"/api/v1/shops/{self.shop_active.id}/pos/sales/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_admin.get(f"/api/v1/malls/{self.mall_active.id}/leases/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # COMPLIANCE_REVIEWER can read summary/lists/audit and review KYC, but CANNOT suspend/reinstate tenants (403)
        self.assertEqual(self.c_reviewer.get("/api/v1/platform/health-summary/").status_code, status.HTTP_200_OK)
        self.assertEqual(
            self.c_reviewer.post(
                f"/api/v1/platform/organizations/{self.org.id}/suspend/",
                {"reason": "Compliance reviewer lacks admin privilege"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_organization_shop_and_mall_suspension_reinstatement_invariants(self):
        # Blank reason rejected 400
        self.assertEqual(
            self.c_admin.post(
                f"/api/v1/platform/shops/{self.shop_active.id}/suspend/",
                {"reason": "   "},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # 1. Suspend ACTIVE shop -> SUSPENDED, branches INACTIVE, active MallLease INTACT
        r_susp_shop = self.c_admin.post(
            f"/api/v1/platform/shops/{self.shop_active.id}/suspend/",
            {"reason": "Policy review hold"},
            format="json",
            HTTP_X_REQUEST_ID="req-p12-susp-shop",
        )
        self.assertEqual(r_susp_shop.status_code, status.HTTP_200_OK)
        self.assertEqual(r_susp_shop.data["status"], ShopStatus.SUSPENDED)
        self.br_active.refresh_from_db()
        self.assertEqual(self.br_active.status, BranchStatus.INACTIVE)
        self.assertFalse(self.br_active.is_primary)
        self.assertEqual(
            MallLease.objects.filter(shop=self.shop_active, status=MallLeaseStatus.ACTIVE).count(),
            1,
        )

        # Duplicate suspend returns 409 Conflict; tenant owner CANNOT lift suspension
        self.assertEqual(
            self.c_admin.post(
                f"/api/v1/platform/shops/{self.shop_active.id}/suspend/",
                {"reason": "Already suspended"},
                format="json",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )
        self.assertEqual(
            self.c_org_owner.post(f"/api/v1/shops/{self.shop_active.id}/activate/", {}).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # 2. Suspend previously INACTIVE shop -> SUSPENDED -> Reinstate MUST restore INACTIVE (NOT PENDING_SETUP/ACTIVE)
        self.assertEqual(
            self.c_admin.post(
                f"/api/v1/platform/shops/{self.shop_inactive.id}/suspend/",
                {"reason": "Audit freeze on dormant shop"},
                format="json",
            ).status_code,
            status.HTTP_200_OK,
        )
        r_rein_inact_shop = self.c_admin.post(
            f"/api/v1/platform/shops/{self.shop_inactive.id}/reinstate/",
            {"reason": "Cleared dormant hold"},
            format="json",
        )
        self.assertEqual(r_rein_inact_shop.status_code, status.HTTP_200_OK)
        self.assertEqual(r_rein_inact_shop.data["status"], ShopStatus.INACTIVE)

        # 3. Suspend ACTIVE mall and previously INACTIVE mall -> verify directory hidden & leases intact -> reinstate
        r_susp_mall = self.c_admin.post(
            f"/api/v1/platform/malls/{self.mall_active.id}/suspend/",
            {"reason": "Fire compliance hold"},
            format="json",
        )
        self.assertEqual(r_susp_mall.status_code, status.HTTP_200_OK)
        self.assertEqual(r_susp_mall.data["status"], MallStatus.SUSPENDED)
        self.assertEqual(
            self.c_anon.get(f"/api/v1/marketplace/malls/{self.mall_active.slug}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.c_mall_owner.patch(
                f"/api/v1/malls/{self.mall_active.id}/",
                {"status": MallStatus.ACTIVE},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            MallLease.objects.filter(mall=self.mall_active, status=MallLeaseStatus.ACTIVE).count(),
            1,
        )

        self.assertEqual(
            self.c_admin.post(
                f"/api/v1/platform/malls/{self.mall_inactive.id}/suspend/",
                {"reason": "Dormant mall suspension"},
                format="json",
            ).status_code,
            status.HTTP_200_OK,
        )
        r_rein_inact_mall = self.c_admin.post(
            f"/api/v1/platform/malls/{self.mall_inactive.id}/reinstate/",
            {"reason": "Restore prior inactive mall"},
            format="json",
        )
        self.assertEqual(r_rein_inact_mall.status_code, status.HTTP_200_OK)
        self.assertEqual(r_rein_inact_mall.data["status"], MallStatus.INACTIVE)

        # 4. Organization suspend & reinstate DOES NOT auto-reinstate suspended shop or suspended mall
        r_susp_org = self.c_admin.post(
            f"/api/v1/platform/organizations/{self.org.id}/suspend/",
            {"reason": "Org compliance freeze"},
            format="json",
        )
        self.assertEqual(r_susp_org.status_code, status.HTTP_200_OK)
        self.assertFalse(r_susp_org.data["is_active"])

        # Cannot reinstate suspended shop while org is suspended (409)
        self.assertEqual(
            self.c_admin.post(
                f"/api/v1/platform/shops/{self.shop_active.id}/reinstate/",
                {"reason": "Try early shop lift"},
                format="json",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Reinstate org -> shop_active remains SUSPENDED!
        r_rein_org = self.c_admin.post(
            f"/api/v1/platform/organizations/{self.org.id}/reinstate/",
            {"reason": "Org verified"},
            format="json",
        )
        self.assertEqual(r_rein_org.status_code, status.HTTP_200_OK)
        self.assertTrue(r_rein_org.data["is_active"])
        self.shop_active.refresh_from_db()
        self.assertEqual(self.shop_active.status, ShopStatus.SUSPENDED)

        # Reinstate previously ACTIVE shop -> PENDING_SETUP (branches remain inactive until owner verifies)
        r_rein_shop = self.c_admin.post(
            f"/api/v1/platform/shops/{self.shop_active.id}/reinstate/",
            {"reason": "Shop review passed"},
            format="json",
        )
        self.assertEqual(r_rein_shop.status_code, status.HTTP_200_OK)
        self.assertEqual(r_rein_shop.data["status"], ShopStatus.PENDING_SETUP)

        # Reinstate previously ACTIVE mall -> ACTIVE, leases intact
        r_rein_mall = self.c_admin.post(
            f"/api/v1/platform/malls/{self.mall_active.id}/reinstate/",
            {"reason": "Fire NOC cleared"},
            format="json",
        )
        self.assertEqual(r_rein_mall.status_code, status.HTTP_200_OK)
        self.assertEqual(r_rein_mall.data["status"], MallStatus.ACTIVE)

    def test_kyc_review_audit_immutability_atomic_rollback_and_privacy(self):
        # Missing provider_account_id cannot be approved ACTIVE (400)
        self.assertEqual(
            self.c_reviewer.post(
                f"/api/v1/platform/merchant-kyc/{self.kyc_missing_acct.id}/review/",
                {"kyc_status": SellerKYCStatus.ACTIVE, "reason": "No account id"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Compliance reviewer approves kyc_pending -> ACTIVE with settlements_enabled=True
        r_kyc_ok = self.c_reviewer.post(
            f"/api/v1/platform/merchant-kyc/{self.kyc_pending.id}/review/",
            {"kyc_status": SellerKYCStatus.ACTIVE, "settlements_enabled": True, "reason": "KYC verified"},
            format="json",
            HTTP_X_REQUEST_ID="kyc-approve-01",
        )
        self.assertEqual(r_kyc_ok.status_code, status.HTTP_200_OK)
        self.assertEqual(r_kyc_ok.data["kyc_status"], SellerKYCStatus.ACTIVE)
        self.assertTrue(r_kyc_ok.data["settlements_enabled"])

        # Transitioning KYC to SUSPENDED automatically revokes settlements_enabled
        r_kyc_susp = self.c_reviewer.post(
            f"/api/v1/platform/merchant-kyc/{self.kyc_pending.id}/review/",
            {"kyc_status": SellerKYCStatus.SUSPENDED, "reason": "Chargeback spike"},
            format="json",
        )
        self.assertEqual(r_kyc_susp.status_code, status.HTTP_200_OK)
        self.assertEqual(r_kyc_susp.data["kyc_status"], SellerKYCStatus.SUSPENDED)
        self.assertFalse(r_kyc_susp.data["settlements_enabled"])

        # Same-status review without change rejected 409
        self.assertEqual(
            self.c_reviewer.post(
                f"/api/v1/platform/merchant-kyc/{self.kyc_pending.id}/review/",
                {"kyc_status": SellerKYCStatus.SUSPENDED, "reason": "Duplicate"},
                format="json",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Audit log API is read-only & exposes no secrets/passwords/tokens
        r_audit = self.c_reviewer.get("/api/v1/platform/audit-logs/")
        self.assertEqual(r_audit.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(r_audit.data["count"], 2)
        first_log = r_audit.data["results"][0]
        self.assertEqual(first_log["action"], PlatformAuditAction.KYC_REVIEWED)
        self.assertEqual(first_log["actor_email"], self.reviewer_user.email)
        self.assertNotIn("password", first_log)
        self.assertNotIn("token", first_log)

        self.assertEqual(
            self.c_admin.post("/api/v1/platform/audit-logs/", {}, format="json").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )

        # Audit logs are strictly immutable via ORM (save/update/delete all raise ValidationError)
        log_obj = PlatformAuditLog.objects.first()
        log_obj.reason = "Tampered reason"
        with self.assertRaises(ValidationError):
            log_obj.save()
        with self.assertRaises(ValidationError):
            log_obj.delete()
        with self.assertRaises(ValidationError):
            PlatformAuditLog.objects.filter(pk=log_obj.pk).update(reason="Bulk tamper")
        with self.assertRaises(ValidationError):
            PlatformAuditLog.objects.filter(pk=log_obj.pk).delete()

        # Audit creation failure rolls back the governing mutation cleanly
        prior_audit_count = PlatformAuditLog.objects.count()
        with patch.object(platform_services, "_record_audit", side_effect=RuntimeError("Simulated audit write failure")):
            with self.assertRaises(RuntimeError):
                platform_services.suspend_organization(
                    self.org.id, self.platform_admin_user, reason="Must rollback cleanly"
                )
        self.org.refresh_from_db()
        self.assertTrue(self.org.is_active)
        self.assertEqual(PlatformAuditLog.objects.count(), prior_audit_count)

        # Health summary & list endpoints expose safe aggregates/metadata only and avoid N+1
        with self.assertNumQueries(6):
            r_sum = self.c_admin.get("/api/v1/platform/health-summary/")
        self.assertEqual(r_sum.status_code, status.HTTP_200_OK)
        self.assertEqual(r_sum.data["malls"]["active_leases"], 1)
        self.assertNotIn("on_hand", r_sum.data)
        self.assertNotIn("cost_price", r_sum.data)

        for ep in (
            "/api/v1/platform/organizations/",
            "/api/v1/platform/shops/",
            "/api/v1/platform/malls/",
            "/api/v1/platform/merchant-kyc/",
        ):
            res = self.c_admin.get(ep)
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertGreaterEqual(res.data["count"], 1)
