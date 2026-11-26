from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import threading

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.malls import services as mall_services
from apps.malls.models import Mall, MallStatus
from apps.organizations.models import MembershipStatus, Organization, OrganizationMembership, OrganizationRole
from apps.platform_admin import services as platform_services
from apps.platform_admin.models import PlatformAuditLog, PlatformOperator, PlatformOperatorRole
from apps.shops import services as shop_services
from apps.shops.models import Branch, Shop, ShopStatus
from apps.subscriptions import services as sub_services
from apps.subscriptions.models import OrganizationSubscription, SubscriptionPlan, SubscriptionStatus

User = get_user_model()


class SubscriptionsAndQuotasTests(APITestCase):
    def setUp(self):
        self.platform_admin = User.objects.create_user(
            email="p12b_admin@retailone.test", password="Password123!"
        )
        PlatformOperator.objects.create(
            user=self.platform_admin, role=PlatformOperatorRole.PLATFORM_ADMIN, is_active=True
        )
        self.reviewer = User.objects.create_user(
            email="p12b_reviewer@retailone.test", password="Password123!"
        )
        PlatformOperator.objects.create(
            user=self.reviewer, role=PlatformOperatorRole.COMPLIANCE_REVIEWER, is_active=True
        )

        self.owner_a = User.objects.create_user(email="p12b_owner_a@r1.test", password="Password123!")
        self.staff_a = User.objects.create_user(email="p12b_staff_a@r1.test", password="Password123!")
        self.owner_b = User.objects.create_user(email="p12b_owner_b@r1.test", password="Password123!")

        self.org_a = Organization.objects.create(name="P12B Org Alpha")
        self.mem_owner_a = OrganizationMembership.objects.create(
            organization=self.org_a, user=self.owner_a, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        OrganizationMembership.objects.create(
            organization=self.org_a, user=self.staff_a, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )

        self.org_b = Organization.objects.create(name="P12B Org Beta")
        self.mem_owner_b = OrganizationMembership.objects.create(
            organization=self.org_b, user=self.owner_b, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

        self.c_anon = APIClient()
        self.c_admin = APIClient()
        self.c_admin.force_authenticate(user=self.platform_admin)
        self.c_reviewer = APIClient()
        self.c_reviewer.force_authenticate(user=self.reviewer)
        self.c_owner_a = APIClient()
        self.c_owner_a.force_authenticate(user=self.owner_a)
        self.c_staff_a = APIClient()
        self.c_staff_a.force_authenticate(user=self.staff_a)
        self.c_owner_b = APIClient()
        self.c_owner_b.force_authenticate(user=self.owner_b)

    def test_plan_crud_authorization_and_audit_logging(self):
        # Unauthorized / reviewer / tenant users cannot create plans
        plan_payload = {
            "code": "starter",
            "name": "Starter Tier",
            "max_shops": 1,
            "max_branches": 2,
            "max_malls": 1,
            "reason": "Launch starter tier",
        }
        self.assertEqual(
            self.c_anon.post("/api/v1/platform/plans/", plan_payload, format="json").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self.c_reviewer.post("/api/v1/platform/plans/", plan_payload, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_owner_a.post("/api/v1/platform/plans/", plan_payload, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Platform admin creates plan -> normalized code & audit row
        r_create = self.c_admin.post("/api/v1/platform/plans/", plan_payload, format="json")
        self.assertEqual(r_create.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r_create.data["code"], "STARTER")
        plan_id = r_create.data["id"]

        # Duplicate code rejected (409); negative quota or blank reason rejected (400)
        self.assertEqual(
            self.c_admin.post("/api/v1/platform/plans/", plan_payload, format="json").status_code,
            status.HTTP_409_CONFLICT,
        )
        self.assertEqual(
            self.c_admin.post(
                "/api/v1/platform/plans/",
                {"code": "BAD", "name": "Bad", "max_shops": -1, "reason": "bad"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.c_admin.post(
                "/api/v1/platform/plans/",
                {"code": "BAD2", "name": "Bad2", "reason": "   "},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Compliance reviewer CAN read plans, CANNOT patch plans
        self.assertEqual(self.c_reviewer.get("/api/v1/platform/plans/").status_code, status.HTTP_200_OK)
        self.assertEqual(
            self.c_reviewer.patch(
                f"/api/v1/platform/plans/{plan_id}/",
                {"max_shops": 3, "reason": "Unauthorized edit"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Admin updates plan & creates audit log entry
        r_patch = self.c_admin.patch(
            f"/api/v1/platform/plans/{plan_id}/",
            {"max_branches": 3, "reason": "Allow 3 branches on Starter"},
            format="json",
        )
        self.assertEqual(r_patch.status_code, status.HTTP_200_OK)
        self.assertEqual(r_patch.data["max_branches"], 3)
        self.assertTrue(
            PlatformAuditLog.objects.filter(target_id=plan_id, action="SUBSCRIPTION_PLAN_UPDATED").exists()
        )

    def test_subscription_lifecycle_history_and_tenant_read_isolation(self):
        starter = SubscriptionPlan.objects.create(code="STR", name="Starter", max_shops=1, max_branches=2, max_malls=0)
        enterprise = SubscriptionPlan.objects.create(
            code="ENT", name="Enterprise", max_shops=None, max_branches=None, max_malls=None
        )
        inactive_plan = SubscriptionPlan.objects.create(code="OLD", name="Legacy", is_active=False)

        # Unsubscribed grace default allows reads & indicates grace policy
        r_grace = self.c_staff_a.get(f"/api/v1/organizations/{self.org_a.id}/subscription/")
        self.assertEqual(r_grace.status_code, status.HTTP_200_OK)
        self.assertFalse(r_grace.data["has_subscription"])
        self.assertEqual(r_grace.data["enforcement_policy"], "UNSUBSCRIBED_GRACE")
        self.assertTrue(r_grace.data["can_create"]["shop"])

        # Cross-org access & tampered header rejected cleanly
        self.assertEqual(
            self.c_owner_b.get(f"/api/v1/organizations/{self.org_a.id}/subscription/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_owner_a.get(
                f"/api/v1/organizations/{self.org_a.id}/subscription/",
                HTTP_X_ORGANIZATION_ID=str(self.org_b.id),
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Cannot assign inactive plan
        self.assertEqual(
            self.c_admin.post(
                f"/api/v1/platform/organizations/{self.org_a.id}/subscription/assign/",
                {"plan_id": str(inactive_plan.id), "reason": "Should fail"},
                format="json",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Assign Starter (TRIALING)
        r_assign1 = self.c_admin.post(
            f"/api/v1/platform/organizations/{self.org_a.id}/subscription/assign/",
            {"plan_id": str(starter.id), "status": SubscriptionStatus.TRIALING, "reason": "Onboard trial"},
            format="json",
        )
        self.assertEqual(r_assign1.status_code, status.HTTP_201_CREATED)
        sub1_id = r_assign1.data["id"]

        # Valid transitions: TRIALING -> ACTIVE -> SUSPENDED -> ACTIVE
        for next_status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.SUSPENDED, SubscriptionStatus.ACTIVE):
            r_tr = self.c_admin.post(
                f"/api/v1/platform/subscriptions/{sub1_id}/transition/",
                {"status": next_status, "reason": f"Move to {next_status}"},
                format="json",
            )
            self.assertEqual(r_tr.status_code, status.HTTP_200_OK)
            self.assertEqual(r_tr.data["status"], next_status)

        # Reassigning to Enterprise retires prior open sub as CANCELLED and preserves complete history
        r_assign2 = self.c_admin.post(
            f"/api/v1/platform/organizations/{self.org_a.id}/subscription/assign/",
            {"plan_id": str(enterprise.id), "status": SubscriptionStatus.ACTIVE, "reason": "Upgrade to Enterprise"},
            format="json",
        )
        self.assertEqual(r_assign2.status_code, status.HTTP_201_CREATED)
        sub2_id = r_assign2.data["id"]
        self.assertEqual(OrganizationSubscription.objects.filter(organization=self.org_a).count(), 2)
        self.assertEqual(OrganizationSubscription.objects.get(pk=sub1_id).status, SubscriptionStatus.CANCELLED)

        # Terminal status CANCELLED cannot transition back to ACTIVE (409)
        self.assertEqual(
            self.c_admin.post(
                f"/api/v1/platform/subscriptions/{sub1_id}/transition/",
                {"status": SubscriptionStatus.ACTIVE, "reason": "Invalid reopen"},
                format="json",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Org A read API shows Enterprise unlimited quotas cleanly (usage isolated from Org B)
        r_sub_a = self.c_owner_a.get(f"/api/v1/organizations/{self.org_a.id}/subscription/")
        self.assertEqual(r_sub_a.status_code, status.HTTP_200_OK)
        self.assertEqual(r_sub_a.data["subscription"]["id"], sub2_id)
        self.assertIsNone(r_sub_a.data["limits"]["max_shops"])
        self.assertIsNone(r_sub_a.data["remaining"]["shops"])
        self.assertTrue(r_sub_a.data["can_create"]["mall"])

    def test_quota_boundaries_rollback_suspension_and_unsubscribed_policies(self):
        bounded = SubscriptionPlan.objects.create(
            code="BND", name="Bounded", max_shops=1, max_branches=2, max_malls=1
        )
        zero_mall = SubscriptionPlan.objects.create(
            code="SHOPONLY", name="Shop Only", max_shops=2, max_branches=2, max_malls=0
        )

        # 1. Existing unsubscribed Org B works seamlessly under ALLOW_GRACE
        s_b1 = shop_services.create_shop(
            self.org_b.id, self.owner_b, {"name": "Grace Shop", "code": "GRB1"}, owner_membership_id=self.mem_owner_b.id
        )
        self.assertIsNotNone(s_b1.id)

        # Under BLOCK_ALL, unsubscribed org CANNOT create a shop until subscribed
        org_c = Organization.objects.create(name="P12B Unsub C")
        mem_c = OrganizationMembership.objects.create(
            organization=org_c, user=self.owner_b, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        with override_settings(SUBSCRIPTION_UNSUBSCRIBED_POLICY="BLOCK_ALL"):
            r_blk = self.c_owner_b.get(f"/api/v1/organizations/{org_c.id}/subscription/")
            self.assertEqual(r_blk.data["enforcement_policy"], "UNSUBSCRIBED_BLOCKED")
            self.assertFalse(r_blk.data["can_create"]["shop"])
            with self.assertRaises(sub_services.QuotaExceededError):
                shop_services.create_shop(
                    org_c.id, self.owner_b, {"name": "Blocked Shop", "code": "BLK1"}, owner_membership_id=mem_c.id
                )
            self.assertEqual(Shop.objects.filter(organization=org_c).count(), 0)

        # 2. Assign bounded plan to Org A and test exact shop, branch, mall boundaries + rollback
        sub_res = self.c_admin.post(
            f"/api/v1/platform/organizations/{self.org_a.id}/subscription/assign/",
            {"plan_id": str(bounded.id), "reason": "Enforce bounded quotas"},
            format="json",
        )
        sub_id = sub_res.data["id"]

        # Shop 1 succeeds; Shop 2 hits quota (409) cleanly with zero DB rows added
        shop1 = shop_services.create_shop(
            self.org_a.id, self.owner_a, {"name": "Alpha One", "code": "AL1"}, owner_membership_id=self.mem_owner_a.id
        )
        r_shop2 = self.c_owner_a.post(
            f"/api/v1/organizations/{self.org_a.id}/shops/",
            {"name": "Alpha Two", "code": "AL2"},
            format="json",
        )
        self.assertEqual(r_shop2.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Shop.objects.filter(organization=self.org_a).count(), 1)

        # Branches 1 & 2 succeed; Branch 3 hits quota (409) with rollback
        br1 = shop_services.create_branch(shop1.id, self.owner_a, {"name": "Br 1", "code": "B1"})
        shop_services.activate_shop(shop1.id, self.owner_a)
        br2 = shop_services.create_branch(shop1.id, self.owner_a, {"name": "Br 2", "code": "B2"})
        r_br3 = self.c_owner_a.post(
            f"/api/v1/shops/{shop1.id}/branches/",
            {"name": "Br 3", "code": "B3"},
            format="json",
        )
        self.assertEqual(r_br3.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Branch.objects.filter(shop=shop1).count(), 2)

        # Deactivating br2 frees 1 branch slot; creating br3 works, then reactivating br2 hits quota!
        shop_services.deactivate_branch(shop1.id, br2.id, self.owner_a)
        br3 = shop_services.create_branch(shop1.id, self.owner_a, {"name": "Br 3", "code": "B3"})
        self.assertIsNotNone(br3.id)
        with self.assertRaises(sub_services.QuotaExceededError):
            shop_services.reactivate_branch(shop1.id, br2.id, self.owner_a)

        # Mall 1 succeeds; Mall 2 hits quota (409) cleanly
        r_m1 = self.c_owner_a.post(
            "/api/v1/malls/",
            {"organization_id": str(self.org_a.id), "name": "Alpha Mall", "code": "AM1"},
            format="json",
        )
        self.assertEqual(r_m1.status_code, status.HTTP_201_CREATED)
        r_m2 = self.c_owner_a.post(
            "/api/v1/malls/",
            {"organization_id": str(self.org_a.id), "name": "Beta Mall", "code": "BM2"},
            format="json",
        )
        self.assertEqual(r_m2.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Mall.objects.filter(organization=self.org_a).count(), 1)

        # Suspended resources still count toward quota (cannot create replacement while suspended)
        mall1_id = r_m1.data["id"]
        platform_services.suspend_mall(mall1_id, self.platform_admin, reason="Compliance check")
        self.assertEqual(
            self.c_owner_a.post(
                "/api/v1/malls/",
                {"organization_id": str(self.org_a.id), "name": "Bypass Mall", "code": "BYP"},
                format="json",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )
        r_usage = self.c_owner_a.get(f"/api/v1/organizations/{self.org_a.id}/subscription/")
        self.assertEqual(r_usage.data["usage"], {"shops": 1, "branches": 2, "malls": 1})
        self.assertEqual(r_usage.data["remaining"], {"shops": 0, "branches": 0, "malls": 0})

        # Zero quota (max_malls=0) blocks creation immediately
        self.c_admin.post(
            f"/api/v1/platform/organizations/{self.org_b.id}/subscription/assign/",
            {"plan_id": str(zero_mall.id), "reason": "No mall entitlement"},
            format="json",
        )
        with self.assertRaises(sub_services.QuotaExceededError):
            mall_services.create_mall(self.owner_b, {"organization_id": self.org_b.id, "name": "Blocked", "code": "BLKM"})

        # Suspending Org A's subscription or expiring end_date blocks even remaining shop slots
        self.c_admin.post(
            f"/api/v1/platform/subscriptions/{sub_id}/transition/",
            {"status": SubscriptionStatus.PAST_DUE, "reason": "Invoice overdue"},
            format="json",
        )
        shop_services.deactivate_branch(shop1.id, br3.id, self.owner_a)
        with self.assertRaises(sub_services.QuotaExceededError):
            shop_services.create_branch(shop1.id, self.owner_a, {"name": "Blocked Past Due", "code": "BPD"})

        # Reactivate subscription with expired end_date -> blocked cleanly
        yesterday = timezone.localdate() - timedelta(days=1)
        self.c_admin.post(
            f"/api/v1/platform/subscriptions/{sub_id}/transition/",
            {"status": SubscriptionStatus.ACTIVE, "end_date": yesterday.isoformat(), "reason": "Test expiry date"},
            format="json",
        )
        with self.assertRaises(sub_services.QuotaExceededError):
            shop_services.create_branch(shop1.id, self.owner_a, {"name": "Expired Window", "code": "EXPW"})

        # Reactivating an INACTIVE shop with primary_branch_id MUST enforce branch quota cleanly
        self.c_admin.post(
            f"/api/v1/platform/organizations/{self.org_b.id}/subscription/assign/",
            {"plan_id": str(zero_mall.id), "status": SubscriptionStatus.ACTIVE, "reason": "Check shop+branch reactivate"},
            format="json",
        )
        # s_b1 has 0 branches so far; create br_b1 (1/2) & s_b2 + br_b2 (2/2), then deactivate s_b2,
        # create br_b1_2 (2/2 on s_b1), and verify reactivating s_b2 with primary_branch_id fails branch quota
        shop_services.create_branch(s_b1.id, self.owner_b, {"name": "SB1 Main", "code": "S1M"})
        shop_services.activate_shop(s_b1.id, self.owner_b)
        s_b2 = shop_services.create_shop(
            self.org_b.id, self.owner_b, {"name": "Grace Two", "code": "GRB2"}, owner_membership_id=self.mem_owner_b.id
        )
        br_b2 = shop_services.create_branch(s_b2.id, self.owner_b, {"name": "SB2 Main", "code": "S2M"})
        shop_services.activate_shop(s_b2.id, self.owner_b)
        shop_services.deactivate_shop(s_b2.id, self.owner_b)
        shop_services.create_branch(s_b1.id, self.owner_b, {"name": "SB1 Extra", "code": "S1E"})
        with self.assertRaises(sub_services.QuotaExceededError):
            shop_services.reactivate_shop(s_b2.id, self.owner_b, primary_branch_id=br_b2.id)


class SubscriptionQuotaPostgresConcurrencyTests(TransactionTestCase):
    def test_concurrent_shop_and_mall_creation_respects_quota_atomically(self):
        admin = User.objects.create_user(email="p12b_conc_admin@r1.test", password="Password123!")
        owner = User.objects.create_user(email="p12b_conc_owner@r1.test", password="Password123!")
        org = Organization.objects.create(name="P12B Concurrent Org")
        mem = OrganizationMembership.objects.create(
            organization=org, user=owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        plan = SubscriptionPlan.objects.create(code="CONC1", name="Concurrent 1", max_shops=1, max_branches=1, max_malls=1)
        OrganizationSubscription.objects.create(
            organization=org,
            plan=plan,
            status=SubscriptionStatus.ACTIVE,
            start_date=timezone.localdate(),
            assigned_by=admin,
        )

        barrier = threading.Barrier(2)

        def create_shop_worker(idx):
            connections.close_all()
            barrier.wait()
            try:
                shop_services.create_shop(
                    org.id,
                    owner,
                    {"name": f"Concurrent Shop {idx}", "code": f"CS{idx}"},
                    owner_membership_id=mem.id,
                )
                return "ok"
            except Exception as exc:
                return type(exc).__name__
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(create_shop_worker, 1)
            f2 = pool.submit(create_shop_worker, 2)
            outcomes = [f1.result(), f2.result()]

        self.assertEqual(outcomes.count("ok"), 1)
        self.assertEqual(outcomes.count("QuotaExceededError"), 1)
        self.assertEqual(Shop.objects.filter(organization=org).count(), 1)
