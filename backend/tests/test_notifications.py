from datetime import timedelta
from unittest import mock
import uuid

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.inventory import services as inv_services
from apps.malls import services as mall_services
from apps.malls.models import (
    Mall,
    MallFloor,
    MallMembership,
    MallMembershipStatus,
    MallRole,
    MallStatus,
    MallUnit,
)
from apps.marketplace import services as mkt_services
from apps.marketplace.models import ShopMarketplaceSettings
from apps.notifications import services as notif_services
from apps.notifications.models import (
    Notification,
    NotificationCategory,
    NotificationEntityType,
    NotificationRouteKey,
    NotificationType,
)
from apps.orders import services as order_services
from apps.orders.models import FulfillmentType, OrderPaymentMethod
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.platform_admin.models import PlatformOperator, PlatformOperatorRole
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
from apps.subscriptions import services as sub_services
from apps.subscriptions.models import SubscriptionPlan, SubscriptionStatus

User = get_user_model()


class NotificationsCoreAPITests(APITestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(email="notif_a@retailone.test", password="Password123!")
        self.user_b = User.objects.create_user(email="notif_b@retailone.test", password="Password123!")
        self.inactive_user = User.objects.create_user(
            email="notif_inactive@retailone.test",
            password="Password123!",
            is_active=False,
        )

        self.org_a = Organization.objects.create(name="Notif Org A")
        self.org_b = Organization.objects.create(name="Notif Org B")

        self.mem_a = OrganizationMembership.objects.create(
            organization=self.org_a,
            user=self.user_a,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        OrganizationMembership.objects.create(
            organization=self.org_b,
            user=self.user_b,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )

        self.c_anon = APIClient()
        self.c_a = APIClient()
        self.c_a.force_authenticate(user=self.user_a)
        self.c_b = APIClient()
        self.c_b.force_authenticate(user=self.user_b)
        self.c_inactive = APIClient()
        self.c_inactive.force_authenticate(user=self.inactive_user)

    def test_unauthenticated_and_inactive_access_blocked(self):
        nid = uuid.uuid4()
        for method, url in (
            ("get", "/api/v1/notifications/"),
            ("get", "/api/v1/notifications/unread-count/"),
            ("get", f"/api/v1/notifications/{nid}/"),
            ("post", f"/api/v1/notifications/{nid}/read/"),
            ("post", "/api/v1/notifications/mark-all-read/"),
        ):
            res_anon = getattr(self.c_anon, method)(url)
            self.assertEqual(res_anon.status_code, status.HTTP_401_UNAUTHORIZED)
            res_inactive = getattr(self.c_inactive, method)(url)
            self.assertEqual(res_inactive.status_code, status.HTTP_403_FORBIDDEN)

    def test_create_list_pagination_filtering_unread_count_and_mark_read(self):
        n1 = notif_services.create_notification(
            recipient=self.user_a,
            organization=self.org_a,
            category=NotificationCategory.ORDER,
            notification_type=NotificationType.ORDER_PLACED,
            title="First Order",
            message="Order ORD-000001 placed.",
            entity_type=NotificationEntityType.SHOP_ORDER,
            entity_id=uuid.uuid4(),
            action_route=NotificationRouteKey.SHOP_ORDERS,
            metadata={"order_number": "ORD-000001"},
        )
        n2 = notif_services.create_notification(
            recipient=self.user_a,
            organization=None,
            category=NotificationCategory.ORDER,
            notification_type=NotificationType.ORDER_STATUS_CHANGED,
            title="Second Update",
            message="Your order shipped.",
            action_route=NotificationRouteKey.BUYER_ORDER_DETAIL,
            metadata={"status": "DISPATCHED"},
        )
        n3 = notif_services.create_notification(
            recipient=self.user_a,
            organization=self.org_a,
            category=NotificationCategory.SUBSCRIPTION,
            notification_type=NotificationType.SUBSCRIPTION_ASSIGNED,
            title="Plan Active",
            message="Plan Starter assigned.",
            action_route=NotificationRouteKey.ORG_SUBSCRIPTION,
            metadata={"plan_code": "STARTER"},
        )
        # User B receives one notification (must not affect User A)
        notif_services.create_notification(
            recipient=self.user_b,
            organization=self.org_b,
            category=NotificationCategory.SYSTEM,
            notification_type=NotificationType.SYSTEM_ALERT,
            title="User B Notice",
            message="Private notice for B.",
        )

        res_unread = self.c_a.get("/api/v1/notifications/unread-count/")
        self.assertEqual(res_unread.status_code, status.HTTP_200_OK)
        self.assertEqual(res_unread.data["unread_count"], 3)

        # Pagination check
        res_p1 = self.c_a.get("/api/v1/notifications/?page_size=2")
        self.assertEqual(res_p1.status_code, status.HTTP_200_OK)
        self.assertEqual(res_p1.data["count"], 3)
        self.assertIsNotNone(res_p1.data["next"])
        self.assertEqual(len(res_p1.data["results"]), 2)
        self.assertEqual(res_p1.data["results"][0]["id"], str(n3.id))

        res_p2 = self.c_a.get("/api/v1/notifications/?page=2&page_size=2")
        self.assertEqual(res_p2.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_p2.data["results"]), 1)
        self.assertEqual(res_p2.data["results"][0]["id"], str(n1.id))

        # Mark one as read -> sets is_read & read_at, decrements unread count, idempotent retry keeps read_at
        res_mark = self.c_a.post(f"/api/v1/notifications/{n1.id}/read/")
        self.assertEqual(res_mark.status_code, status.HTTP_200_OK)
        self.assertTrue(res_mark.data["is_read"])
        first_read_at = res_mark.data["read_at"]
        self.assertIsNotNone(first_read_at)

        res_mark_again = self.c_a.post(f"/api/v1/notifications/{n1.id}/read/")
        self.assertEqual(res_mark_again.status_code, status.HTTP_200_OK)
        self.assertEqual(res_mark_again.data["read_at"], first_read_at)

        self.assertEqual(self.c_a.get("/api/v1/notifications/unread-count/").data["unread_count"], 2)

        # Filters: is_read, category, organization_id
        res_unread_only = self.c_a.get("/api/v1/notifications/?is_read=false")
        self.assertEqual(res_unread_only.data["count"], 2)
        res_read_only = self.c_a.get("/api/v1/notifications/?is_read=true")
        self.assertEqual(res_read_only.data["count"], 1)
        res_sub = self.c_a.get("/api/v1/notifications/?category=SUBSCRIPTION")
        self.assertEqual(res_sub.data["count"], 1)
        res_org_a = self.c_a.get(f"/api/v1/notifications/?organization_id={self.org_a.id}")
        self.assertEqual(res_org_a.data["count"], 2)

        # Org-scoped mark-all-read marks n3 (org_a), leaving n2 (personal, org=None) unread!
        res_mark_org = self.c_a.post(
            "/api/v1/notifications/mark-all-read/",
            {"organization_id": str(self.org_a.id)},
            format="json",
        )
        self.assertEqual(res_mark_org.status_code, status.HTTP_200_OK)
        self.assertEqual(res_mark_org.data["updated_count"], 1)
        self.assertEqual(res_mark_org.data["unread_count"], 0)
        self.assertEqual(self.c_a.get("/api/v1/notifications/unread-count/").data["unread_count"], 1)

        # Global mark-all-read clears remaining n2
        res_mark_all = self.c_a.post("/api/v1/notifications/mark-all-read/")
        self.assertEqual(res_mark_all.status_code, status.HTTP_200_OK)
        self.assertEqual(res_mark_all.data["updated_count"], 1)
        self.assertEqual(res_mark_all.data["unread_count"], 0)

        # User B's notification was never touched
        self.assertEqual(self.c_b.get("/api/v1/notifications/unread-count/").data["unread_count"], 1)

    def test_cross_user_isolation_and_spoofed_client_recipient_ignored(self):
        n_b = notif_services.create_notification(
            recipient=self.user_b,
            organization=self.org_b,
            category=NotificationCategory.ORDER,
            notification_type=NotificationType.ORDER_PLACED,
            title="Secret B Order",
            message="Order for User B only.",
        )

        # Client cannot target another recipient via query/body parameters
        res_list = self.c_a.get(f"/api/v1/notifications/?recipient={self.user_b.id}&user_id={self.user_b.id}")
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        self.assertEqual(res_list.data["count"], 0)

        res_unread = self.c_a.get(f"/api/v1/notifications/unread-count/?recipient={self.user_b.id}")
        self.assertEqual(res_unread.status_code, status.HTTP_200_OK)
        self.assertEqual(res_unread.data["unread_count"], 0)

        # User A cannot read detail or mark User B's notification as read -> 404 (no existence leak)
        self.assertEqual(
            self.c_a.get(f"/api/v1/notifications/{n_b.id}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.c_a.post(f"/api/v1/notifications/{n_b.id}/read/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        n_b.refresh_from_db()
        self.assertFalse(n_b.is_read)
        self.assertIsNone(n_b.read_at)

        # Mark all read for User A (even with spoofed body fields) leaves User B untouched
        self.c_a.post("/api/v1/notifications/mark-all-read/", {"recipient_id": str(self.user_b.id)}, format="json")
        n_b.refresh_from_db()
        self.assertFalse(n_b.is_read)

        # User A cannot filter by Org B they don't belong to -> 403
        self.assertEqual(
            self.c_a.get(f"/api/v1/notifications/?organization_id={self.org_b.id}").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_a.get(f"/api/v1/notifications/unread-count/?organization_id={self.org_b.id}").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.c_a.post(
                "/api/v1/notifications/mark-all-read/",
                {"organization_id": str(self.org_b.id)},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_revoked_org_membership_hides_tenant_notifications_preserves_personal(self):
        n_org = notif_services.create_notification(
            recipient=self.user_a,
            organization=self.org_a,
            category=NotificationCategory.LEASE,
            notification_type=NotificationType.LEASE_APPROVED,
            title="Org Lease",
            message="Lease active.",
        )
        n_personal = notif_services.create_notification(
            recipient=self.user_a,
            organization=None,
            category=NotificationCategory.ORDER,
            notification_type=NotificationType.ORDER_STATUS_CHANGED,
            title="Buyer Order",
            message="Your package shipped.",
        )

        self.assertEqual(self.c_a.get("/api/v1/notifications/").data["count"], 2)

        self.mem_a.status = MembershipStatus.REMOVED
        self.mem_a.save(update_fields=["status"])

        res = self.c_a.get("/api/v1/notifications/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["count"], 1)
        self.assertEqual(res.data["results"][0]["id"], str(n_personal.id))
        self.assertEqual(
            self.c_a.get(f"/api/v1/notifications/{n_org.id}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.c_a.post(f"/api/v1/notifications/{n_org.id}/read/").status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_invalid_query_params_and_service_validation_and_idempotency(self):
        # Bad query parameters -> 400
        self.assertEqual(self.c_a.get("/api/v1/notifications/?is_read=maybe").status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.c_a.get("/api/v1/notifications/?category=INVALID").status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self.c_a.get("/api/v1/notifications/?organization_id=not-a-uuid").status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Invalid recipients & cross-tenant rejection
        with self.assertRaises(ValidationError):
            notif_services.create_notification(
                recipient=self.inactive_user,
                category=NotificationCategory.SYSTEM,
                notification_type=NotificationType.SYSTEM_ALERT,
                title="Inactive",
                message="Should fail.",
            )
        with self.assertRaises(ValidationError):
            notif_services.create_notification(
                recipient=self.user_a,
                organization=self.org_b,
                category=NotificationCategory.SUBSCRIPTION,
                notification_type=NotificationType.SUBSCRIPTION_ASSIGNED,
                title="Cross Tenant",
                message="Must fail.",
            )
        with self.assertRaises(ValidationError):
            notif_services.create_notifications_for_users(
                recipients=[self.user_a, self.user_b],
                organization=self.org_a,
                category=NotificationCategory.ORDER,
                notification_type=NotificationType.ORDER_PLACED,
                title="Mixed Batch",
                message="Must abort batch.",
            )
        self.assertEqual(Notification.objects.count(), 0)

        # Invalid titles, routes, secrets/URLs/PII in metadata -> ValidationError
        bad_kwargs = [
            {"title": "   ", "message": "ok"},
            {"title": "ok", "message": ""},
            {"category": "BAD_CAT"},
            {"notification_type": "BAD_TYPE"},
            {"entity_type": NotificationEntityType.SHOP_ORDER, "entity_id": None},
            {"action_route": "https://evil.example.com/phish"},
            {"metadata": {"url": "https://evil.example.com"}},
            {"metadata": {"access_token": "jwt-secret"}},
            {"metadata": {"buyer_email": "leak@example.com"}},
            {"metadata": {"nested": {"a": 1}}},
            {"dedupe_key": "   "},
        ]
        for bad in bad_kwargs:
            params = {
                "recipient": self.user_a,
                "category": NotificationCategory.SYSTEM,
                "notification_type": NotificationType.SYSTEM_ALERT,
                "title": "Valid Title",
                "message": "Valid message",
            }
            params.update(bad)
            with self.assertRaises(ValidationError):
                notif_services.create_notification(**params)

        # Idempotent dedupe_key scoped by (recipient, dedupe_key)
        first = notif_services.create_notification(
            recipient=self.user_a,
            organization=self.org_a,
            category=NotificationCategory.SYSTEM,
            notification_type=NotificationType.SYSTEM_ALERT,
            title="Alert",
            message="Once",
            dedupe_key="evt:shared-1",
        )
        second = notif_services.create_notification(
            recipient=self.user_a,
            organization=self.org_a,
            category=NotificationCategory.SYSTEM,
            notification_type=NotificationType.SYSTEM_ALERT,
            title="Alert",
            message="Once",
            dedupe_key="evt:shared-1",
        )
        other_user = notif_services.create_notification(
            recipient=self.user_b,
            organization=self.org_b,
            category=NotificationCategory.SYSTEM,
            notification_type=NotificationType.SYSTEM_ALERT,
            title="Alert",
            message="Once for B",
            dedupe_key="evt:shared-1",
        )
        self.assertEqual(first.id, second.id)
        self.assertNotEqual(first.id, other_user.id)
        self.assertEqual(Notification.objects.filter(dedupe_key="evt:shared-1").count(), 2)


class NotificationEventIntegrationTests(APITestCase):
    def setUp(self):
        # Shop Organization + Users
        self.shop_org = Organization.objects.create(name="Notif Apparel Co")
        self.shop_owner = User.objects.create_user(email="shop_owner@r1.test", password="Password123!")
        self.branch_a_staff = User.objects.create_user(email="branch_a_staff@r1.test", password="Password123!")
        self.branch_b_staff = User.objects.create_user(email="branch_b_staff@r1.test", password="Password123!")
        self.shop_viewer = User.objects.create_user(email="shop_viewer@r1.test", password="Password123!")

        mem_owner = OrganizationMembership.objects.create(
            organization=self.shop_org, user=self.shop_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        mem_ba = OrganizationMembership.objects.create(
            organization=self.shop_org, user=self.branch_a_staff, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        mem_bb = OrganizationMembership.objects.create(
            organization=self.shop_org, user=self.branch_b_staff, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        mem_sv = OrganizationMembership.objects.create(
            organization=self.shop_org, user=self.shop_viewer, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )

        self.shop = Shop.objects.create(
            organization=self.shop_org,
            name="Notif Flagship",
            code="NF01",
            is_marketplace_enabled=True,
            status=ShopStatus.ACTIVE,
        )
        self.branch_a = Branch.objects.create(
            shop=self.shop, name="Branch Alpha", code="BA", is_primary=True, status=BranchStatus.ACTIVE
        )
        self.branch_b = Branch.objects.create(
            shop=self.shop, name="Branch Beta", code="BB", is_primary=False, status=BranchStatus.ACTIVE
        )
        ShopMarketplaceSettings.objects.create(
            shop=self.shop,
            default_fulfillment_branch=self.branch_a,
            accepts_delivery=True,
            accepts_pickup=True,
            accepts_cod=True,
            accepts_pay_at_pickup=True,
            accepts_online_payment=True,
        )

        ShopMembership.objects.create(
            shop=self.shop,
            organization_membership=mem_owner,
            role=ShopRole.SHOP_OWNER,
            scope=BranchAccessScope.ALL_BRANCHES,
            status=AssignmentStatus.ACTIVE,
        )
        sm_ba = ShopMembership.objects.create(
            shop=self.shop,
            organization_membership=mem_ba,
            role=ShopRole.SHOP_STAFF,
            scope=BranchAccessScope.ASSIGNED_BRANCHES,
            status=AssignmentStatus.ACTIVE,
        )
        sm_bb = ShopMembership.objects.create(
            shop=self.shop,
            organization_membership=mem_bb,
            role=ShopRole.SHOP_STAFF,
            scope=BranchAccessScope.ASSIGNED_BRANCHES,
            status=AssignmentStatus.ACTIVE,
        )
        ShopMembership.objects.create(
            shop=self.shop,
            organization_membership=mem_sv,
            role=ShopRole.SHOP_VIEWER,
            scope=BranchAccessScope.ALL_BRANCHES,
            status=AssignmentStatus.ACTIVE,
        )
        BranchAssignment.objects.create(
            branch=self.branch_a, shop_membership=sm_ba, role=BranchRole.BRANCH_STAFF, status=AssignmentStatus.ACTIVE
        )
        BranchAssignment.objects.create(
            branch=self.branch_b, shop_membership=sm_bb, role=BranchRole.BRANCH_STAFF, status=AssignmentStatus.ACTIVE
        )

        # Catalog & Marketplace listing
        prod = catalog_services.create_product(
            self.shop.id, self.shop_owner, {"name": "Linen Shirt", "base_price": "1200.00"}
        )
        catalog_services.activate_product(self.shop.id, prod.id, self.shop_owner)
        var = catalog_services.create_variant(
            self.shop.id,
            prod.id,
            self.shop_owner,
            {"size": "M", "color": "White", "sku": "NF-LNN-M"},
        )
        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_a.id,
            self.shop_owner,
            {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": var.id, "quantity": 10}]},
            raw_header_key="notif-seed-stock",
        )
        listing = mkt_services.create_marketplace_listing(
            self.shop.id, self.shop_owner, {"product_id": prod.id}
        )
        mkt_services.transition_marketplace_listing_status(
            self.shop.id, listing.id, self.shop_owner, "PUBLISHED"
        )
        self.offer = listing.variant_offers.get(variant=var)

        self.buyer = User.objects.create_user(
            email="buyer_secret_pii@r1.test",
            password="Password123!",
            first_name="Asha",
            last_name="Buyer",
            phone_number="+919900112233",
        )

        # Mall Organization + Users
        self.mall_org = Organization.objects.create(name="Notif Mall Org")
        self.mall_owner = User.objects.create_user(email="mall_owner@r1.test", password="Password123!")
        self.mall_leasing = User.objects.create_user(email="mall_leasing@r1.test", password="Password123!")
        self.mall_viewer = User.objects.create_user(email="mall_viewer@r1.test", password="Password123!")

        mem_mo = OrganizationMembership.objects.create(
            organization=self.mall_org, user=self.mall_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        mem_ml = OrganizationMembership.objects.create(
            organization=self.mall_org, user=self.mall_leasing, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        mem_mv = OrganizationMembership.objects.create(
            organization=self.mall_org, user=self.mall_viewer, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )
        self.mall = Mall.objects.create(
            organization=self.mall_org, name="Central Galleria", code="CG01", status=MallStatus.ACTIVE
        )
        floor = MallFloor.objects.create(mall=self.mall, code="1F", name="First Floor", level_order=1)
        self.unit = MallUnit.objects.create(mall=self.mall, floor=floor, unit_number="101")

        MallMembership.objects.create(
            mall=self.mall,
            organization_membership=mem_mo,
            role=MallRole.MALL_ADMIN,
            status=MallMembershipStatus.ACTIVE,
        )
        MallMembership.objects.create(
            mall=self.mall,
            organization_membership=mem_ml,
            role=MallRole.LEASING_MANAGER,
            status=MallMembershipStatus.ACTIVE,
        )
        MallMembership.objects.create(
            mall=self.mall,
            organization_membership=mem_mv,
            role=MallRole.MALL_VIEWER,
            status=MallMembershipStatus.ACTIVE,
        )

        # Platform Admin + Plan
        self.plat_admin = User.objects.create_user(email="notif_padmin@r1.test", password="Password123!")
        PlatformOperator.objects.create(
            user=self.plat_admin, role=PlatformOperatorRole.PLATFORM_ADMIN, is_active=True
        )
        self.plan = SubscriptionPlan.objects.create(
            code="PRO", name="Pro Plan", max_shops=5, max_branches=10, max_malls=2
        )

    def test_marketplace_order_notifications_branch_scoped_idempotent_and_no_pii(self):
        order_services.add_or_increment_cart_item(self.buyer, self.offer.id, 1)
        checkout_payload = {
            "buyer_name": "Asha Buyer",
            "buyer_phone": "+919900112233",
            "shop_fulfillments": [
                {
                    "shop_id": str(self.shop.id),
                    "fulfillment_type": FulfillmentType.DELIVERY,
                    "payment_method": OrderPaymentMethod.CASH_ON_DELIVERY,
                }
            ],
            "shipping_address": {
                "recipient_name": "Asha Buyer",
                "phone": "+919900112233",
                "address_line1": "221B Secret St",
                "city": "Bengaluru",
                "state": "Karnataka",
                "postal_code": "560001",
            },
        }

        res_order, code = order_services.checkout_marketplace_order(
            self.buyer, checkout_payload, raw_header_key="notif-chk-1"
        )
        self.assertEqual(code, status.HTTP_201_CREATED)
        so_id = res_order["shop_orders"][0]["id"]
        mkt_id = res_order["id"]

        # Branch Alpha staff & Shop Owner notified; Branch Beta staff & Shop Viewer NOT notified
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.shop_owner, notification_type=NotificationType.ORDER_PLACED
            ).count(),
            1,
        )
        ba_notif = Notification.objects.get(
            recipient=self.branch_a_staff, notification_type=NotificationType.ORDER_PLACED
        )
        self.assertEqual(ba_notif.organization_id, self.shop_org.id)
        self.assertFalse(
            Notification.objects.filter(recipient=self.branch_b_staff).exists()
        )
        self.assertFalse(
            Notification.objects.filter(recipient=self.shop_viewer).exists()
        )
        self.assertFalse(
            Notification.objects.filter(recipient=self.buyer).exists()
        )

        # Ensure zero buyer PII in seller notification payload
        serialized_text = f"{ba_notif.title} {ba_notif.message} {ba_notif.metadata}"
        self.assertNotIn("buyer_secret_pii", serialized_text)
        self.assertNotIn("9900112233", serialized_text)
        self.assertNotIn("221B Secret St", serialized_text)

        # Idempotent checkout replay sends ZERO duplicate notifications
        _, replay_code = order_services.checkout_marketplace_order(
            self.buyer, checkout_payload, raw_header_key="notif-chk-1"
        )
        self.assertEqual(replay_code, status.HTTP_201_CREATED)
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.branch_a_staff, notification_type=NotificationType.ORDER_PLACED
            ).count(),
            1,
        )

        # Seller confirms -> Buyer gets ORDER_STATUS_CHANGED; idempotent retry does NOT duplicate
        order_services.transition_seller_shop_order(
            self.shop.id, so_id, self.branch_a_staff, "confirm", {}, raw_header_key="notif-conf-1"
        )
        order_services.transition_seller_shop_order(
            self.shop.id, so_id, self.branch_a_staff, "confirm", {}, raw_header_key="notif-conf-1"
        )
        buyer_notifs = Notification.objects.filter(recipient=self.buyer)
        self.assertEqual(buyer_notifs.count(), 1)
        self.assertEqual(buyer_notifs.first().notification_type, NotificationType.ORDER_STATUS_CHANGED)
        self.assertIsNone(buyer_notifs.first().organization_id)
        self.assertEqual(buyer_notifs.first().action_route, NotificationRouteKey.BUYER_ORDER_DETAIL)

        # Buyer cancels -> Shop Owner & Branch A staff get ORDER_CANCELLED; Branch B staff still excluded
        order_services.cancel_buyer_marketplace_order(
            self.buyer, mkt_id, reason="Changed mind", raw_header_key="notif-cxl-1"
        )
        order_services.cancel_buyer_marketplace_order(
            self.buyer, mkt_id, reason="Changed mind", raw_header_key="notif-cxl-1"
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.branch_a_staff, notification_type=NotificationType.ORDER_CANCELLED
            ).count(),
            1,
        )
        self.assertFalse(
            Notification.objects.filter(recipient=self.branch_b_staff).exists()
        )

    def test_mall_lease_notifications_isolated_by_tenant_and_role(self):
        # Shop requests unit lease -> Mall Owner & Leasing Manager receive LEASE_REQUESTED; Mall Viewer & Mall/Shop staff excluded
        lease_req, code = mall_services.request_unit_lease(
            self.shop.id,
            self.shop_owner,
            {"mall_id": str(self.mall.id), "unit_id": str(self.unit.id), "branch_id": str(self.branch_a.id)},
            raw_header_key="lease-req-1",
        )
        self.assertEqual(code, status.HTTP_201_CREATED)
        lease_id = lease_req["id"]

        self.assertEqual(
            Notification.objects.filter(
                recipient=self.mall_leasing,
                organization=self.mall_org,
                notification_type=NotificationType.LEASE_REQUESTED,
            ).count(),
            1,
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.mall_owner,
                organization=self.mall_org,
                notification_type=NotificationType.LEASE_REQUESTED,
            ).count(),
            1,
        )
        self.assertFalse(Notification.objects.filter(recipient=self.mall_viewer).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.shop_owner).exists())

        # Mall approves -> Shop Owner notified (branch-restricted staff & shop viewer excluded); idempotent replay safe
        mall_services.approve_shop_lease_request(
            self.mall.id, lease_id, self.mall_leasing, raw_header_key="lease-app-1"
        )
        mall_services.approve_shop_lease_request(
            self.mall.id, lease_id, self.mall_leasing, raw_header_key="lease-app-1"
        )
        shop_notifs = Notification.objects.filter(
            recipient=self.shop_owner,
            organization=self.shop_org,
            notification_type=NotificationType.LEASE_APPROVED,
        )
        self.assertEqual(shop_notifs.count(), 1)
        self.assertEqual(shop_notifs.first().action_route, NotificationRouteKey.SHOP_MALL_LEASES)
        self.assertFalse(Notification.objects.filter(recipient=self.branch_a_staff).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.shop_viewer).exists())

        # Shop vacates active lease -> Mall Leasing Manager & Mall Owner notified LEASE_TERMINATED
        mall_services.terminate_or_vacate_lease(
            scope_type="SHOP",
            scope_id=self.shop.id,
            lease_id=lease_id,
            actor=self.shop_owner,
            reason="Relocating",
            raw_header_key="lease-vac-1",
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.mall_leasing,
                notification_type=NotificationType.LEASE_TERMINATED,
            ).count(),
            1,
        )

    def test_mall_invite_reject_and_competing_auto_reject_notifications(self):
        # Competing second shop also requests self.unit, while mall invites self.shop -> self.shop accepts
        other_org = Organization.objects.create(name="Competing Shop Org")
        other_owner = User.objects.create_user(email="competing_owner@r1.test", password="Password123!")
        OrganizationMembership.objects.create(
            organization=other_org, user=other_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        other_shop = Shop.objects.create(
            organization=other_org,
            name="Competing Boutique",
            slug="competing-boutique",
            code="CB01",
            status=ShopStatus.ACTIVE,
        )
        other_branch = Branch.objects.create(
            shop=other_shop, name="Competing Branch", code="CB1", is_primary=True, status=BranchStatus.ACTIVE
        )

        # Other shop requests unit -> then self.shop gets invited and accepts -> other_owner gets LEASE_REJECTED
        comp_req, _ = mall_services.request_unit_lease(
            other_shop.id,
            other_owner,
            {"mall_id": str(self.mall.id), "unit_id": str(self.unit.id), "branch_id": str(other_branch.id)},
            raw_header_key="comp-req-1",
        )
        inv, code = mall_services.invite_branch_to_unit(
            self.mall.id,
            self.mall_leasing,
            {"unit_id": str(self.unit.id), "shop_id": str(self.shop.id), "branch_id": str(self.branch_a.id)},
            raw_header_key="mall-inv-1",
        )
        self.assertEqual(code, status.HTTP_201_CREATED)
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.shop_owner,
                organization=self.shop_org,
                notification_type=NotificationType.LEASE_INVITED,
            ).count(),
            1,
        )

        mall_services.accept_mall_lease_invitation(
            self.shop.id, inv["id"], self.shop_owner, raw_header_key="shop-acc-1"
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.mall_leasing,
                organization=self.mall_org,
                notification_type=NotificationType.LEASE_APPROVED,
            ).count(),
            1,
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=other_owner,
                organization=other_org,
                notification_type=NotificationType.LEASE_REJECTED,
                entity_id=comp_req["id"],
            ).count(),
            1,
        )

        # Test explicit pending rejection notification
        floor2 = self.unit.floor
        unit2 = MallUnit.objects.create(mall=self.mall, floor=floor2, unit_number="102")
        inv2, _ = mall_services.invite_branch_to_unit(
            self.mall.id,
            self.mall_leasing,
            {"unit_id": str(unit2.id), "shop_id": str(other_shop.id), "branch_id": str(other_branch.id)},
            raw_header_key="mall-inv-2",
        )
        mall_services.reject_pending_lease(
            scope_type="SHOP",
            scope_id=other_shop.id,
            lease_id=inv2["id"],
            actor=other_owner,
            reason="Not needed",
            raw_header_key="shop-rej-2",
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.mall_leasing,
                notification_type=NotificationType.LEASE_REJECTED,
                entity_id=inv2["id"],
            ).count(),
            1,
        )

    def test_subscription_lifecycle_notifications_for_org_owners_only(self):
        today = timezone.localdate()
        sub = sub_services.assign_organization_subscription(
            self.shop_org.id,
            self.plat_admin,
            {
                "plan_id": self.plan.id,
                "status": SubscriptionStatus.TRIALING,
                "start_date": today,
                "end_date": today + timedelta(days=14),
                "reason": "Internal admin rationale",
            },
        )
        # Only Shop Org OWNER notified; org STAFF & VIEWER and unrelated Mall Org OWNER NOT notified
        owner_notifs = Notification.objects.filter(
            recipient=self.shop_owner,
            organization=self.shop_org,
            notification_type=NotificationType.SUBSCRIPTION_ASSIGNED,
        )
        self.assertEqual(owner_notifs.count(), 1)
        self.assertEqual(owner_notifs.first().action_route, NotificationRouteKey.ORG_SUBSCRIPTION)
        self.assertNotIn("Internal admin rationale", owner_notifs.first().message)
        self.assertFalse(Notification.objects.filter(recipient=self.branch_a_staff).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.shop_viewer).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.mall_owner).exists())

        # Status transition -> SUBSCRIPTION_STATUS_CHANGED
        sub_services.transition_organization_subscription_status(
            sub.id,
            self.plat_admin,
            {"status": SubscriptionStatus.PAST_DUE, "reason": "Invoice overdue internal note"},
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.shop_owner,
                organization=self.shop_org,
                notification_type=NotificationType.SUBSCRIPTION_STATUS_CHANGED,
            ).count(),
            1,
        )

    def test_failed_transaction_emits_no_notification_and_dispatch_error_non_blocking(self):
        # 1. Failed checkout (invalid empty shipping_address for DELIVERY) leaves 0 notifications
        order_services.add_or_increment_cart_item(self.buyer, self.offer.id, 1)
        bad_payload = {
            "buyer_name": "Asha Buyer",
            "buyer_phone": "+919900112233",
            "shop_fulfillments": [
                {
                    "shop_id": str(self.shop.id),
                    "fulfillment_type": FulfillmentType.DELIVERY,
                    "payment_method": OrderPaymentMethod.CASH_ON_DELIVERY,
                }
            ],
            "shipping_address": {},
        }
        with self.assertRaises(ValidationError):
            order_services.checkout_marketplace_order(self.buyer, bad_payload, raw_header_key="bad-chk-1")
        self.assertEqual(Notification.objects.count(), 0)

        # 2. If notification emitter encounters an unexpected failure post-commit, checkout still succeeds
        good_payload = {
            "buyer_name": "Asha Buyer",
            "buyer_phone": "+919900112233",
            "shop_fulfillments": [
                {
                    "shop_id": str(self.shop.id),
                    "fulfillment_type": FulfillmentType.PICKUP,
                    "payment_method": OrderPaymentMethod.PAY_AT_PICKUP,
                }
            ],
        }
        with mock.patch(
            "apps.notifications.events.create_notifications_for_users",
            side_effect=RuntimeError("Simulated notification outage"),
        ):
            with self.assertLogs("apps.notifications.events", level="ERROR"):
                res_order, code = order_services.checkout_marketplace_order(
                    self.buyer, good_payload, raw_header_key="outage-chk-1"
                )
        self.assertEqual(code, status.HTTP_201_CREATED)
        self.assertIsNotNone(res_order["id"])
        self.assertEqual(Notification.objects.count(), 0)

    def test_mark_all_read_invalid_or_conflicting_org_rejected(self):
        client = APIClient()
        client.force_authenticate(user=self.shop_owner)
        self.assertEqual(
            client.post("/api/v1/notifications/mark-all-read/?organization_id=bad-uuid").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.post(
                f"/api/v1/notifications/mark-all-read/?organization_id={self.shop_org.id}",
                {"organization_id": str(self.mall_org.id)},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )


class PhaseASuspendedOrgNotificationTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(email="notif_susp_owner@r1.test", password="Password123!")
        self.org = Organization.objects.create(name="Susp Notif Org")
        OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

    def test_suspended_org_blocks_notification_creation_and_listing(self):
        notif = notif_services.create_notification(
            recipient=self.owner,
            organization=self.org,
            notification_type=NotificationType.ORDER_PLACED,
            category=NotificationCategory.ORDER,
            title="Shop Order Live",
            message="Shop order placed cleanly.",
            entity_type=NotificationEntityType.SHOP,
            entity_id=uuid.uuid4(),
        )
        self.org.is_active = False
        self.org.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError):
            notif_services.create_notification(
                recipient=self.owner,
                organization=self.org,
                notification_type=NotificationType.ORDER_PLACED,
                category=NotificationCategory.ORDER,
                title="Blocked",
                message="Should fail.",
                entity_type=NotificationEntityType.SHOP,
                entity_id=uuid.uuid4(),
            )

        client = APIClient()
        client.force_authenticate(user=self.owner)
        res_list = client.get("/api/v1/notifications/")
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        self.assertEqual(res_list.data["count"], 0)
        res_cnt = client.get("/api/v1/notifications/unread-count/")
        self.assertEqual(res_cnt.data["unread_count"], 0)
        self.assertEqual(
            client.post(f"/api/v1/notifications/{notif.id}/mark-read/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
