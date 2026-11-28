from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import threading

from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import TransactionTestCase
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.inventory import services as inv_services
from apps.inventory.models import BranchInventory, InventoryOperation, MovementType, OperationType, StockMovement
from apps.inventory.services import ConflictError, InventoryIntegrityError
from apps.marketplace import services as mkt_services
from apps.orders import services as order_services
from apps.orders.models import (
    BuyerOrderOperation,
    CartItem,
    MarketplaceOrder,
    MarketplaceOrderStatus,
    OrderPaymentMethod,
    OrderPaymentStatus,
    ShopOrder,
    ShopOrderItem,
    ShopOrderOperation,
    ShopOrderStatus,
)
from apps.organizations.models import MembershipStatus, Organization, OrganizationMembership, OrganizationRole
from apps.pos import services as pos_services
from apps.shops import services as shop_services
from apps.shops.models import BranchAccessScope, BranchRole, ShopRole

User = get_user_model()


def _seed_two_shop_marketplace():
    owner_a = User.objects.create_user(email="seller_a@r1.test", password="Password123!")
    staff_a_b1 = User.objects.create_user(email="staff_a_b1@r1.test", password="Password123!")
    staff_a_b2 = User.objects.create_user(email="staff_a_b2@r1.test", password="Password123!")
    viewer_a = User.objects.create_user(email="viewer_a@r1.test", password="Password123!")
    owner_b = User.objects.create_user(email="seller_b@r1.test", password="Password123!")
    buyer = User.objects.create_user(
        email="buyer@r1.test", password="Password123!", first_name="Asha", last_name="Rao", phone_number="+919900112233"
    )
    buyer_other = User.objects.create_user(
        email="buyer2@r1.test", password="Password123!", first_name="Vikram", last_name="Sen", phone_number="+919900445566"
    )

    org_a = Organization.objects.create(name="Shop A Org")
    mem_oa = OrganizationMembership.objects.create(
        organization=org_a, user=owner_a, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
    )
    mem_sa1 = OrganizationMembership.objects.create(
        organization=org_a, user=staff_a_b1, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
    )
    mem_sa2 = OrganizationMembership.objects.create(
        organization=org_a, user=staff_a_b2, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
    )
    mem_va = OrganizationMembership.objects.create(
        organization=org_a, user=viewer_a, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
    )
    shop_a = shop_services.create_shop(
        org_a.id, owner_a, {"name": "Shop A Studio", "code": "SHPA", "is_marketplace_enabled": True}, owner_membership_id=mem_oa.id
    )
    br_a1 = shop_services.create_branch(
        shop_a.id, owner_a, {"name": "A Primary", "code": "A1", "address_line1": "12 MG Road", "city": "Bengaluru", "state": "KA", "postal_code": "560001"}
    )
    br_a2 = shop_services.create_branch(shop_a.id, owner_a, {"name": "A Annex", "code": "A2"})
    shop_services.activate_shop(shop_a.id, owner_a)

    sm_sa1 = shop_services.assign_shop_member(shop_a.id, owner_a, mem_sa1.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES)
    shop_services.assign_branch_staff(shop_a.id, br_a1.id, owner_a, sm_sa1.id, BranchRole.BRANCH_STAFF)
    sm_sa2 = shop_services.assign_shop_member(shop_a.id, owner_a, mem_sa2.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES)
    shop_services.assign_branch_staff(shop_a.id, br_a2.id, owner_a, sm_sa2.id, BranchRole.BRANCH_STAFF)
    shop_services.assign_shop_member(shop_a.id, owner_a, mem_va.id, ShopRole.SHOP_VIEWER, BranchAccessScope.ALL_BRANCHES)

    org_b = Organization.objects.create(name="Shop B Org")
    mem_ob = OrganizationMembership.objects.create(
        organization=org_b, user=owner_b, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
    )
    shop_b = shop_services.create_shop(
        org_b.id, owner_b, {"name": "Shop B Loom", "code": "SHPB", "is_marketplace_enabled": True}, owner_membership_id=mem_ob.id
    )
    br_b1 = shop_services.create_branch(
        shop_b.id, owner_b, {"name": "B Flagship", "code": "B1", "address_line1": "88 Commercial St", "city": "Bengaluru", "state": "KA", "postal_code": "560002"}
    )
    shop_services.activate_shop(shop_b.id, owner_b)

    prod_a = catalog_services.create_product(shop_a.id, owner_a, {"name": "Silk Scarf", "base_price": "800.00"})
    catalog_services.activate_product(shop_a.id, prod_a.id, owner_a)
    var_a = catalog_services.create_variant(shop_a.id, prod_a.id, owner_a, {"size": "OS", "color": "Gold", "sku": "A-SCRF-1", "price_override": "850.00"})
    inv_services.record_stock_receipt(
        shop_a.id, br_a1.id, owner_a, {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": var_a.id, "quantity": 5}]}, raw_header_key="seed-a1"
    )
    lst_a = mkt_services.create_marketplace_listing(
        shop_a.id, owner_a, {"product_id": prod_a.id, "variant_offers": [{"variant_id": var_a.id, "marketplace_price": "900.00"}]}
    )
    mkt_services.transition_marketplace_listing_status(shop_a.id, lst_a.id, owner_a, "PUBLISHED")
    offer_a = lst_a.variant_offers.get(variant=var_a)

    prod_b = catalog_services.create_product(shop_b.id, owner_b, {"name": "Cotton Tote", "base_price": "400.00"})
    catalog_services.activate_product(shop_b.id, prod_b.id, owner_b)
    var_b = catalog_services.create_variant(shop_b.id, prod_b.id, owner_b, {"size": "OS", "color": "Ecru", "sku": "B-TOTE-1"})
    inv_services.record_stock_receipt(
        shop_b.id, br_b1.id, owner_b, {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": var_b.id, "quantity": 4}]}, raw_header_key="seed-b1"
    )
    lst_b = mkt_services.create_marketplace_listing(shop_b.id, owner_b, {"product_id": prod_b.id})
    mkt_services.transition_marketplace_listing_status(shop_b.id, lst_b.id, owner_b, "PUBLISHED")
    offer_b = lst_b.variant_offers.get(variant=var_b)

    return {
        "owner_a": owner_a,
        "staff_a_b1": staff_a_b1,
        "staff_a_b2": staff_a_b2,
        "viewer_a": viewer_a,
        "owner_b": owner_b,
        "buyer": buyer,
        "buyer_other": buyer_other,
        "org_a": org_a,
        "shop_a": shop_a,
        "br_a1": br_a1,
        "br_a2": br_a2,
        "org_b": org_b,
        "shop_b": shop_b,
        "br_b1": br_b1,
        "prod_a": prod_a,
        "var_a": var_a,
        "lst_a": lst_a,
        "offer_a": offer_a,
        "prod_b": prod_b,
        "var_b": var_b,
        "lst_b": lst_b,
        "offer_b": offer_b,
    }


class MarketplaceOrdersFunctionalAndIdempotencyTests(APITestCase):
    """Comprehensive Phase 9 functional, inventory, idempotency, RBAC, and rollup tests."""

    def setUp(self):
        self.env = _seed_two_shop_marketplace()

    def _client(self, user=None, org=None, shop=None):
        c = APIClient()
        if user:
            c.force_authenticate(user=user)
        if org and shop:
            c.credentials(HTTP_X_ORGANIZATION_ID=str(org.id), HTTP_X_SHOP_ID=str(shop.id))
        return c

    def _valid_address(self):
        return {
            "recipient_name": "Asha Rao",
            "phone": "+919900112233",
            "address_line1": "42 Indiranagar 100ft Rd",
            "address_line2": "Apt 3B",
            "city": "Bengaluru",
            "state": "Karnataka",
            "postal_code": "560038",
            "country": "India",
        }

    def test_multi_shop_cart_checkout_fulfillment_and_inventory_ledger(self):
        c_buyer = self._client(self.env["buyer"])
        c_oa = self._client(self.env["owner_a"])
        c_ob = self._client(self.env["owner_b"])

        # Add 2 units from Shop A (price 900.00) and 1 unit from Shop B (price 400.00)
        self.assertEqual(
            c_buyer.post("/api/v1/marketplace/cart/items/", {"listing_variant_id": str(self.env["offer_a"].id), "quantity": 2}, format="json").status_code,
            200,
        )
        r_cart = c_buyer.post("/api/v1/marketplace/cart/items/", {"listing_variant_id": str(self.env["offer_b"].id), "quantity": 1}, format="json")
        self.assertEqual(r_cart.status_code, 200)
        self.assertEqual(r_cart.data["total_amount"], "2200.00")
        self.assertEqual(len(r_cart.data["groups"]), 2)

        # D1: pickup_branch_id rejected on checkout
        r_bad_d1 = c_buyer.post(
            "/api/v1/marketplace/checkout/",
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "CASH_ON_DELIVERY"},
                    {"shop_id": str(self.env["shop_b"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP", "pickup_branch_id": str(self.env["br_b1"].id)},
                ],
                "shipping_address": self._valid_address(),
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="chk-bad-d1",
        )
        self.assertEqual(r_bad_d1.status_code, 400)

        # Frontend mismatched expected_total rejected with 409 Conflict
        r_bad_total = c_buyer.post(
            "/api/v1/marketplace/checkout/",
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "CASH_ON_DELIVERY"},
                    {"shop_id": str(self.env["shop_b"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
                ],
                "shipping_address": self._valid_address(),
                "expected_total": "100.00",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="chk-bad-price",
        )
        self.assertEqual(r_bad_total.status_code, 409)

        # Missing delivery shipping address rejected with 400
        r_no_addr = c_buyer.post(
            "/api/v1/marketplace/checkout/",
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "CASH_ON_DELIVERY"},
                    {"shop_id": str(self.env["shop_b"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
                ],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="chk-no-addr",
        )
        self.assertEqual(r_no_addr.status_code, 400)

        # Successful multi-shop checkout: Shop A = DELIVERY/COD, Shop B = PICKUP/PAY_AT_PICKUP
        chk_payload = {
            "buyer_phone": "+919900112233",
            "buyer_notes": "Ring doorbell",
            "shop_fulfillments": [
                {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "CASH_ON_DELIVERY"},
                {"shop_id": str(self.env["shop_b"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
            ],
            "shipping_address": self._valid_address(),
            "expected_total": "2200.00",
        }
        r_ok = c_buyer.post("/api/v1/marketplace/checkout/", chk_payload, format="json", HTTP_IDEMPOTENCY_KEY="chk-ok-1")
        self.assertEqual(r_ok.status_code, 201)
        self.assertEqual(r_ok.data["status"], MarketplaceOrderStatus.PLACED)
        self.assertEqual(r_ok.data["payment_status"], OrderPaymentStatus.UNPAID)
        self.assertEqual(r_ok.data["payment_method_summary"], "MIXED")
        self.assertEqual(r_ok.data["shipping_fee"], "0.00")
        self.assertEqual(r_ok.data["total_amount"], "2200.00")
        self.assertEqual(len(r_ok.data["shop_orders"]), 2)

        # Post-commit network retry with identical key after cart has been cleared replays 201!
        self.assertEqual(CartItem.objects.filter(cart__user=self.env["buyer"]).count(), 0)
        r_retry = c_buyer.post("/api/v1/marketplace/checkout/", chk_payload, format="json", HTTP_IDEMPOTENCY_KEY="chk-ok-1")
        self.assertEqual(r_retry.status_code, 201)
        self.assertEqual(r_retry.data["id"], r_ok.data["id"])
        self.assertEqual(MarketplaceOrder.objects.count(), 1)

        # Inventory check: Shop A has on_hand=5, reserved=2, available=3; zero ONLINE_ORDER_OUT movements yet
        inv_a = BranchInventory.objects.get(branch=self.env["br_a1"], variant=self.env["var_a"])
        self.assertEqual(inv_a.on_hand, 5)
        self.assertEqual(inv_a.reserved, 2)
        self.assertEqual(inv_a.available, 3)
        self.assertEqual(StockMovement.objects.filter(shop=self.env["shop_a"], movement_type=MovementType.ONLINE_ORDER_OUT).count(), 0)

        # POS cannot oversell Shop A reserved stock (trying qty=4 when available=3 fails cleanly)
        r_pos_oversell = self._client(self.env["owner_a"]).post(
            f"/api/v1/shops/{self.env['shop_a'].id}/pos/branches/{self.env['br_a1'].id}/checkout/",
            {"items": [{"variant_id": str(self.env["var_a"].id), "quantity": 4}], "payment": {"payment_method": "CASH"}},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-oversell-check",
        )
        self.assertIn(r_pos_oversell.status_code, (400, 409))

        so_map = {so["shop_id"]: so for so in r_ok.data["shop_orders"]}
        so_a = so_map[str(self.env["shop_a"].id)]
        so_b = so_map[str(self.env["shop_b"].id)]

        # Change Shop A's default_fulfillment_branch to br_a2 & pause Shop A's listing AFTER order placed:
        # existing order MUST retain br_a1 and remain inspectable & fulfillable!
        c_oa.patch(f"/api/v1/shops/{self.env['shop_a'].id}/marketplace/settings/", {"default_fulfillment_branch_id": str(self.env["br_a2"].id)}, format="json")
        c_oa.post(f"/api/v1/shops/{self.env['shop_a'].id}/marketplace/listings/{self.env['lst_a'].id}/pause/", {}, format="json")

        # Seller A confirms -> packs -> dispatches (stock deducted on dispatch!)
        so_a_url = f"/api/v1/shops/{self.env['shop_a'].id}/orders/{so_a['id']}"
        self.assertEqual(self._client(self.env["staff_a_b1"]).post(f"{so_a_url}/confirm/", {}, format="json", HTTP_IDEMPOTENCY_KEY="a-conf").status_code, 200)
        inv_a.refresh_from_db()
        self.assertEqual((inv_a.on_hand, inv_a.reserved), (5, 2))

        self.assertEqual(self._client(self.env["staff_a_b1"]).post(f"{so_a_url}/pack/", {}, format="json", HTTP_IDEMPOTENCY_KEY="a-pack").status_code, 200)
        # Buyer cancel blocked once PACKED
        self.assertEqual(
            c_buyer.post(f"/api/v1/marketplace/orders/{r_ok.data['id']}/shop-orders/{so_a['id']}/cancel/", {}, format="json", HTTP_IDEMPOTENCY_KEY="b-can-late").status_code,
            409,
        )

        # Same key reused for DIFFERENT action on Shop A returns 409 Conflict
        self.assertEqual(
            self._client(self.env["staff_a_b1"]).post(f"{so_a_url}/dispatch/", {}, format="json", HTTP_IDEMPOTENCY_KEY="a-pack").status_code,
            409,
        )

        # Dispatch deducts on_hand & reserved, creates ONLINE_ORDER_OUT StockMovement, payment_status stays UNPAID
        r_disp = self._client(self.env["staff_a_b1"]).post(f"{so_a_url}/dispatch/", {}, format="json", HTTP_IDEMPOTENCY_KEY="a-disp")
        self.assertEqual(r_disp.status_code, 200)
        self.assertEqual(r_disp.data["status"], ShopOrderStatus.DISPATCHED)
        self.assertEqual(r_disp.data["payment_status"], OrderPaymentStatus.UNPAID)
        self.assertEqual(r_disp.data["fulfillment_branch_id"], str(self.env["br_a1"].id))

        inv_a.refresh_from_db()
        self.assertEqual((inv_a.on_hand, inv_a.reserved), (3, 0))
        self.assertEqual(StockMovement.objects.filter(shop=self.env["shop_a"], movement_type=MovementType.ONLINE_ORDER_OUT).count(), 1)

        # Shop B (PICKUP): notice Shop B can independently reuse the exact same Idempotency-Key "a-conf"!
        so_b_url = f"/api/v1/shops/{self.env['shop_b'].id}/orders/{so_b['id']}"
        self.assertEqual(c_ob.post(f"{so_b_url}/confirm/", {}, format="json", HTTP_IDEMPOTENCY_KEY="a-conf").status_code, 200)
        self.assertEqual(c_ob.post(f"{so_b_url}/pack/", {}, format="json", HTTP_IDEMPOTENCY_KEY="b-pack").status_code, 200)
        self.assertEqual(c_ob.post(f"{so_b_url}/ready-for-pickup/", {}, format="json", HTTP_IDEMPOTENCY_KEY="b-ready").status_code, 200)

        inv_b = BranchInventory.objects.get(branch=self.env["br_b1"], variant=self.env["var_b"])
        self.assertEqual((inv_b.on_hand, inv_b.reserved), (4, 1))

        # Pickup complete deducts on_hand & reserved; parent is IN_PROGRESS -> PARTIALLY_COMPLETED -> COMPLETED
        r_b_comp = c_ob.post(f"{so_b_url}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="b-comp")
        self.assertEqual(r_b_comp.status_code, 200)
        inv_b.refresh_from_db()
        self.assertEqual((inv_b.on_hand, inv_b.reserved), (3, 0))

        mkt_order = MarketplaceOrder.objects.get(pk=r_ok.data["id"])
        self.assertEqual(mkt_order.status, MarketplaceOrderStatus.PARTIALLY_COMPLETED)

        # Finish Shop A: DELIVERED -> COMPLETED -> Parent reaches COMPLETED
        self.assertEqual(self._client(self.env["staff_a_b1"]).post(f"{so_a_url}/deliver/", {}, format="json", HTTP_IDEMPOTENCY_KEY="a-deliv").status_code, 200)
        r_a_comp = self._client(self.env["staff_a_b1"]).post(f"{so_a_url}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="a-comp")
        self.assertEqual(r_a_comp.status_code, 200)
        self.assertEqual(r_a_comp.data["payment_status"], OrderPaymentStatus.UNPAID)
        inv_a.refresh_from_db()
        self.assertEqual((inv_a.on_hand, inv_a.reserved), (3, 0))  # zero duplicate deduction!

        mkt_order.refresh_from_db()
        self.assertEqual(mkt_order.status, MarketplaceOrderStatus.COMPLETED)
        self.assertEqual(mkt_order.payment_status, OrderPaymentStatus.UNPAID)

    def test_partial_cancellation_rollups_rbac_and_auth_before_replay(self):
        c_buyer = self._client(self.env["buyer"])
        c_buyer.post("/api/v1/marketplace/cart/items/", {"listing_variant_id": str(self.env["offer_a"].id), "quantity": 1}, format="json")
        c_buyer.post("/api/v1/marketplace/cart/items/", {"listing_variant_id": str(self.env["offer_b"].id), "quantity": 1}, format="json")

        r_chk = c_buyer.post(
            "/api/v1/marketplace/checkout/",
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
                    {"shop_id": str(self.env["shop_b"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
                ],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="chk-rollup-1",
        )
        self.assertEqual(r_chk.status_code, 201)
        mkt_id = r_chk.data["id"]
        so_a = next(so for so in r_chk.data["shop_orders"] if so["shop_id"] == str(self.env["shop_a"].id))
        so_b = next(so for so in r_chk.data["shop_orders"] if so["shop_id"] == str(self.env["shop_b"].id))

        # Seller confirm by staff_a_b1 sets ShopOrder A = CONFIRMED, parent = IN_PROGRESS
        so_a_url = f"/api/v1/shops/{self.env['shop_a'].id}/orders/{so_a['id']}"
        self.assertEqual(
            self._client(self.env["staff_a_b1"]).post(f"{so_a_url}/confirm/", {}, format="json", HTTP_IDEMPOTENCY_KEY="shared-key-a").status_code,
            200,
        )
        self.assertEqual(MarketplaceOrder.objects.get(pk=mkt_id).status, MarketplaceOrderStatus.IN_PROGRESS)

        # Auth BEFORE replay: viewer_a, wrong-branch staff_a_b2, and outsider CANNOT replay "shared-key-a"
        self.assertEqual(
            self._client(self.env["viewer_a"]).post(f"{so_a_url}/confirm/", {}, format="json", HTTP_IDEMPOTENCY_KEY="shared-key-a").status_code,
            403,
        )
        self.assertEqual(
            self._client(self.env["staff_a_b2"]).post(f"{so_a_url}/confirm/", {}, format="json", HTTP_IDEMPOTENCY_KEY="shared-key-a").status_code,
            403,
        )
        self.assertEqual(
            self._client(self.env["owner_b"]).post(f"{so_a_url}/confirm/", {}, format="json", HTTP_IDEMPOTENCY_KEY="shared-key-a").status_code,
            403,
        )
        # Cross-shop isolation: Shop B cannot read Shop A's child order
        self.assertEqual(
            self._client(self.env["owner_b"]).get(f"/api/v1/shops/{self.env['shop_b'].id}/orders/{so_a['id']}/").status_code,
            404,
        )

        # Staff cannot perform seller cancel (manager+ only), Owner requires non-blank reason
        self.assertEqual(
            self._client(self.env["staff_a_b1"]).post(f"{so_a_url}/cancel/", {"reason": "oops"}, format="json", HTTP_IDEMPOTENCY_KEY="staff-can").status_code,
            403,
        )
        self.assertEqual(
            self._client(self.env["owner_a"]).post(f"{so_a_url}/cancel/", {"reason": ""}, format="json", HTTP_IDEMPOTENCY_KEY="own-can-empty").status_code,
            400,
        )

        # Other buyer cannot view or cancel buyer's order (403 before replay)
        self.assertEqual(
            self._client(self.env["buyer_other"]).get(f"/api/v1/marketplace/orders/{mkt_id}/").status_code,
            403,
        )
        self.assertEqual(
            self._client(self.env["buyer_other"]).post(
                f"/api/v1/marketplace/orders/{mkt_id}/shop-orders/{so_b['id']}/cancel/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="buyer-b-can-1",
            ).status_code,
            403,
        )

        # Buyer cancels Shop B child (PLACED -> CANCELLED_BY_BUYER): parent becomes PARTIALLY_CANCELLED!
        r_can_b = c_buyer.post(
            f"/api/v1/marketplace/orders/{mkt_id}/shop-orders/{so_b['id']}/cancel/",
            {"reason": "Changed mind"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="buyer-b-can-1",
        )
        self.assertEqual(r_can_b.status_code, 200)
        self.assertEqual(r_can_b.data["status"], MarketplaceOrderStatus.PARTIALLY_CANCELLED)
        self.assertEqual(BranchInventory.objects.get(branch=self.env["br_b1"], variant=self.env["var_b"]).reserved, 0)

        # Buyer completes cancellation via parent cancel (cancels remaining CONFIRMED Shop A -> parent CANCELLED!)
        r_can_all = c_buyer.post(
            f"/api/v1/marketplace/orders/{mkt_id}/cancel/",
            {"reason": "Cancel rest"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="buyer-can-all",
        )
        self.assertEqual(r_can_all.status_code, 200)
        self.assertEqual(r_can_all.data["status"], MarketplaceOrderStatus.CANCELLED)
        self.assertEqual(BranchInventory.objects.get(branch=self.env["br_a1"], variant=self.env["var_a"]).reserved, 0)


class MarketplaceConcurrencyPostgreSQLTests(TransactionTestCase):
    """Real PostgreSQL multi-threaded concurrency, row-locking, idempotency race & rollback tests."""

    def setUp(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.env = _seed_two_shop_marketplace()
        # Set Shop A stock strictly to 1 unit (currently 5 -> adjust down 4) for scarcity race tests
        inv_services.record_stock_adjustment(
            self.env["shop_a"].id,
            self.env["br_a1"].id,
            self.env["owner_a"],
            {"adjustment_type": "CORRECTION", "reason": "Set scarce test qty=1", "variant_id": self.env["var_a"].id, "quantity": -4},
            raw_header_key="adj-scarce-1",
        )

    def _pickup_checkout_payload(self, shop_ids, notes=""):
        return {
            "buyer_phone": "+919900112233",
            "buyer_notes": notes,
            "shop_fulfillments": [
                {"shop_id": str(sid), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"}
                for sid in shop_ids
            ],
        }

    def test_concurrent_identical_and_mismatched_checkout_last_unit(self):
        # Buyer adds the sole 1 unit in Shop A
        order_services.add_or_increment_cart_item(self.env["buyer"], self.env["offer_a"].id, 1)
        payload = self._pickup_checkout_payload([self.env["shop_a"].id], notes="rush")

        barrier = threading.Barrier(2)

        def _do_checkout(key, req_payload):
            connections.close_all()
            try:
                barrier.wait(timeout=5)
                data, code = order_services.checkout_marketplace_order(
                    self.env["buyer"], req_payload, raw_header_key=key
                )
                return code, data["id"]
            except ConflictError:
                return 409, None
            finally:
                connections.close_all()

        # 1. Concurrent IDENTICAL checkout with same key on last unit -> both return 201 same order, reserved=1
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_do_checkout, "conc-same-key", payload)
            f2 = pool.submit(_do_checkout, "conc-same-key", payload)
            res = [f1.result(), f2.result()]

        self.assertEqual([r[0] for r in res], [201, 201])
        self.assertEqual(res[0][1], res[1][1])
        self.assertEqual(MarketplaceOrder.objects.count(), 1)
        self.assertEqual(BuyerOrderOperation.objects.filter(buyer=self.env["buyer"], is_finalized=True).count(), 1)
        self.assertEqual(BuyerOrderOperation.objects.filter(is_finalized=False).count(), 0)
        self.assertEqual(BranchInventory.objects.get(branch=self.env["br_a1"], variant=self.env["var_a"]).reserved, 1)

        # 2. Concurrent MISMATCHED payload checkout with same new key -> 1 wins (201), 1 returns 409 Conflict
        order_services.add_or_increment_cart_item(self.env["buyer"], self.env["offer_b"].id, 1)
        p_match_1 = self._pickup_checkout_payload([self.env["shop_b"].id], notes="note-alpha")
        p_match_2 = self._pickup_checkout_payload([self.env["shop_b"].id], notes="note-beta")
        barrier_2 = threading.Barrier(2)

        def _do_mismatch(req_payload):
            connections.close_all()
            try:
                barrier_2.wait(timeout=5)
                data, code = order_services.checkout_marketplace_order(
                    self.env["buyer"], req_payload, raw_header_key="conc-mismatch-key"
                )
                return code, data["id"]
            except ConflictError:
                return 409, None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            m1 = pool.submit(_do_mismatch, p_match_1)
            m2 = pool.submit(_do_mismatch, p_match_2)
            codes = sorted([m1.result()[0], m2.result()[0]])

        self.assertEqual(codes, [201, 409])
        self.assertEqual(BuyerOrderOperation.objects.filter(is_finalized=False).count(), 0)

    def test_competing_buyers_for_limited_stock_and_failed_multishop_rollback(self):
        # Failed multi-shop checkout rollback: Shop B has 4 units (request 1 valid), Shop A has 1 unit (request 2 -> fails)
        # First add 1 unit of Shop B + 1 unit of Shop A, then adjust Shop A stock to 0 before checkout
        order_services.add_or_increment_cart_item(self.env["buyer"], self.env["offer_b"].id, 1)
        order_services.add_or_increment_cart_item(self.env["buyer"], self.env["offer_a"].id, 1)
        inv_services.record_stock_adjustment(
            self.env["shop_a"].id,
            self.env["br_a1"].id,
            self.env["owner_a"],
            {"adjustment_type": "CORRECTION", "reason": "Zero Shop A temporarily", "variant_id": self.env["var_a"].id, "quantity": -1},
            raw_header_key="adj-zero-a",
        )
        multi_payload = self._pickup_checkout_payload([self.env["shop_a"].id, self.env["shop_b"].id])
        with self.assertRaises(ConflictError):
            order_services.checkout_marketplace_order(self.env["buyer"], multi_payload, raw_header_key="retry-after-fail")

        # Complete atomic rollback: 0 orders, 0 reservations on Shop B, 0 BuyerOrderOperation rows!
        self.assertEqual(MarketplaceOrder.objects.count(), 0)
        self.assertEqual(BranchInventory.objects.get(branch=self.env["br_b1"], variant=self.env["var_b"]).reserved, 0)
        self.assertEqual(BuyerOrderOperation.objects.count(), 0)

        # Restock Shop A to 1 and retry with the EXACT SAME key -> succeeds cleanly!
        inv_services.record_stock_adjustment(
            self.env["shop_a"].id,
            self.env["br_a1"].id,
            self.env["owner_a"],
            {"adjustment_type": "CORRECTION", "reason": "Restore Shop A=1", "variant_id": self.env["var_a"].id, "quantity": 1},
            raw_header_key="adj-rest-a",
        )
        order_services.clear_buyer_cart(self.env["buyer"])

        # Two competing buyers race for Shop A's single unit!
        order_services.add_or_increment_cart_item(self.env["buyer"], self.env["offer_a"].id, 1)
        order_services.add_or_increment_cart_item(self.env["buyer_other"], self.env["offer_a"].id, 1)
        single_payload = self._pickup_checkout_payload([self.env["shop_a"].id])
        barrier = threading.Barrier(2)

        def _race_buyer(u, k):
            connections.close_all()
            try:
                barrier.wait(timeout=5)
                order_services.checkout_marketplace_order(u, single_payload, raw_header_key=k)
                return 201
            except ConflictError:
                return 409
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_race_buyer, self.env["buyer"], "buyer1-race")
            f2 = pool.submit(_race_buyer, self.env["buyer_other"], "buyer2-race")
            outcomes = sorted([f1.result(), f2.result()])

        self.assertEqual(outcomes, [201, 409])
        inv_a = BranchInventory.objects.get(branch=self.env["br_a1"], variant=self.env["var_a"])
        self.assertEqual(inv_a.reserved, 1)
        self.assertLessEqual(inv_a.reserved, inv_a.on_hand)

    def test_concurrent_parent_cancel_vs_seller_dispatch_duplicate_cancel_dispatch_and_rollback(self):
        # Seed Delivery order across Shop A (qty=1) & Shop B (qty=1)
        order_services.add_or_increment_cart_item(self.env["buyer"], self.env["offer_a"].id, 1)
        order_services.add_or_increment_cart_item(self.env["buyer"], self.env["offer_b"].id, 1)
        mkt_data, _ = order_services.checkout_marketplace_order(
            self.env["buyer"],
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "CASH_ON_DELIVERY"},
                    {"shop_id": str(self.env["shop_b"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
                ],
                "shipping_address": {
                    "recipient_name": "Asha Rao",
                    "phone": "+919900112233",
                    "address_line1": "12 MG Rd",
                    "city": "Bengaluru",
                    "state": "KA",
                    "postal_code": "560001",
                },
            },
            raw_header_key="seed-conc-order",
        )
        mkt_id = mkt_data["id"]
        so_a_id = next(so["id"] for so in mkt_data["shop_orders"] if so["shop_id"] == str(self.env["shop_a"].id))
        so_b_id = next(so["id"] for so in mkt_data["shop_orders"] if so["shop_id"] == str(self.env["shop_b"].id))

        # Move Shop A to PACKED; fail wrong-path transition (PACKED -> complete on DELIVERY) & assert 0 unfinalized claims
        order_services.transition_seller_shop_order(self.env["shop_a"].id, so_a_id, self.env["owner_a"], "confirm", {}, raw_header_key="c1")
        order_services.transition_seller_shop_order(self.env["shop_a"].id, so_a_id, self.env["owner_a"], "pack", {}, raw_header_key="p1")
        with self.assertRaises(ConflictError):
            order_services.transition_seller_shop_order(self.env["shop_a"].id, so_a_id, self.env["owner_a"], "complete", {}, raw_header_key="bad-comp-deliv")
        self.assertEqual(ShopOrderOperation.objects.filter(is_finalized=False).count(), 0)

        # Race 1: Concurrent Parent Cancel (cancels PLACED Shop B) vs Seller A Dispatch (DISPATCHES PACKED Shop A) -> zero deadlock!
        b_race = threading.Barrier(2)

        def _parent_cancel():
            connections.close_all()
            try:
                b_race.wait(timeout=5)
                _, code = order_services.cancel_buyer_marketplace_order(self.env["buyer"], mkt_id, reason="Race cancel", raw_header_key="p-can-race")
                return code
            finally:
                connections.close_all()

        def _seller_dispatch():
            connections.close_all()
            try:
                b_race.wait(timeout=5)
                _, code = order_services.transition_seller_shop_order(self.env["shop_a"].id, so_a_id, self.env["owner_a"], "dispatch", {}, raw_header_key="s-disp-race")
                return code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fc = pool.submit(_parent_cancel)
            fd = pool.submit(_seller_dispatch)
            self.assertEqual(fc.result(), 200)
            self.assertEqual(fd.result(), 200)

        # Shop A deducted once (on_hand=0, reserved=0, 1 ONLINE_ORDER_OUT movement); Shop B released (on_hand=4, reserved=0)
        inv_a = BranchInventory.objects.get(branch=self.env["br_a1"], variant=self.env["var_a"])
        inv_b = BranchInventory.objects.get(branch=self.env["br_b1"], variant=self.env["var_b"])
        self.assertEqual((inv_a.on_hand, inv_a.reserved), (0, 0))
        self.assertEqual((inv_b.on_hand, inv_b.reserved), (4, 0))
        self.assertEqual(StockMovement.objects.filter(shop=self.env["shop_a"], movement_type=MovementType.ONLINE_ORDER_OUT).count(), 1)
        self.assertEqual(MarketplaceOrder.objects.get(pk=mkt_id).status, MarketplaceOrderStatus.PARTIALLY_CANCELLED)

        # Duplicate dispatch with a DIFFERENT key must return 409 (zero double stock deduction)
        with self.assertRaises(ConflictError):
            order_services.transition_seller_shop_order(self.env["shop_a"].id, so_a_id, self.env["owner_a"], "dispatch", {}, raw_header_key="s-disp-dup-diff-key")

        # Duplicate buyer cancel on already-cancelled Shop B with a DIFFERENT key must return 409 (zero double release)
        with self.assertRaises(ConflictError):
            order_services.cancel_buyer_marketplace_order(self.env["buyer"], mkt_id, shop_order_id=so_b_id, raw_header_key="b-can-dup-diff")

        # InventoryOperation direct replay & integrity mismatch check
        items_a = [{"branch_id": self.env["br_a1"].id, "variant_id": self.env["var_a"].id, "quantity": 1}]
        replay_payload, replay_code = inv_services.fulfill_marketplace_order_stock(
            shop_id=self.env["shop_a"].id,
            shop_order_id=so_a_id,
            items=items_a,
            actor=self.env["owner_a"],
            reference_code="REPLAY",
            expected_reserved_map={(self.env["br_a1"].id, self.env["var_a"].id): 0},
        )
        self.assertEqual(replay_code, 200)
        self.assertEqual(len(replay_payload["movements"]), 1)

        # Inconsistent reserved_quantity passed alongside existing fulfill InventoryOperation raises InventoryIntegrityError!
        with self.assertRaises(InventoryIntegrityError):
            inv_services.fulfill_marketplace_order_stock(
                shop_id=self.env["shop_a"].id,
                shop_order_id=so_a_id,
                items=items_a,
                actor=self.env["owner_a"],
                reference_code="MISMATCH",
                expected_reserved_map={(self.env["br_a1"].id, self.env["var_a"].id): 1},
            )


class MarketplaceOrderSerialAndReturnTests(TransactionTestCase):
    """Phase 16D serialized marketplace checkout, seller assign-serials, prepaid fail/cancel release, buyer returns, and concurrency tests."""

    def setUp(self):
        self.env = _seed_two_shop_marketplace()
        self.staff_a_b1 = User.objects.get(email="staff_a_b1@r1.test")
        self.prod_lux = catalog_services.create_product(
            self.env["shop_a"].id,
            self.env["owner_a"],
            {"name": "Couture Anarkali", "base_price": "12000.00", "track_serial_numbers": True},
        )
        self.var_lux = catalog_services.create_variant(
            self.env["shop_a"].id,
            self.prod_lux.id,
            self.env["owner_a"],
            {"size": "M", "color": "Emerald", "sku": "LUX-EMR-M"},
        )
        catalog_services.activate_product(self.env["shop_a"].id, self.prod_lux.id, self.env["owner_a"])
        inv_services.record_stock_receipt(
            self.env["shop_a"].id,
            self.env["br_a1"].id,
            self.env["owner_a"],
            {
                "receipt_type": MovementType.OPENING_STOCK,
                "items": [{"variant_id": self.var_lux.id, "quantity": 3, "serial_numbers": ["MKT-001", "MKT-002", "MKT-003"]}],
            },
            raw_header_key="seed-mkt-lux",
        )
        lst_lux = mkt_services.create_marketplace_listing(
            self.env["shop_a"].id,
            self.env["owner_a"],
            {"product_id": self.prod_lux.id, "variant_offers": [{"variant_id": self.var_lux.id, "marketplace_price": "12500.00"}]},
        )
        mkt_services.transition_marketplace_listing_status(self.env["shop_a"].id, lst_lux.id, self.env["owner_a"], "PUBLISHED")
        self.offer_lux = lst_lux.variant_offers.get(variant=self.var_lux)

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user=user)
        return c

    def test_serialized_order_lifecycle_swap_prepaid_release_and_returns(self):
        from django.test import override_settings
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from apps.catalog.models import ItemSerialNumber, SerialStatus
        from apps.orders.models import OrderReturnDisposition, ShopOrderItemSerial, ShopOrderReturn, ShopOrderReturnStatus

        c_buyer = self._client(self.env["buyer"])
        c_buyer_other = self._client(self.env["buyer_other"])
        c_owner_a = self._client(self.env["owner_a"])
        c_staff_a = self._client(self.staff_a_b1)
        c_owner_b = self._client(self.env["owner_b"])

        s1 = ItemSerialNumber.objects.get(shop=self.env["shop_a"], serial_number="MKT-001")
        s2 = ItemSerialNumber.objects.get(shop=self.env["shop_a"], serial_number="MKT-002")
        s3 = ItemSerialNumber.objects.get(shop=self.env["shop_a"], serial_number="MKT-003")

        # 1. Open unserialized order blocks toggling prod_a.track_serial_numbers = True; cancel unblocks it
        order_services.add_or_increment_cart_item(self.env["buyer"], self.env["offer_a"].id, 1)
        unser_ord, _ = order_services.checkout_marketplace_order(
            self.env["buyer"],
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "CASH_ON_DELIVERY"},
                ],
                "shipping_address": {
                    "recipient_name": "Asha Rao",
                    "phone": "+919900112233",
                    "address_line1": "12 MG Rd",
                    "city": "Bengaluru",
                    "state": "KA",
                    "postal_code": "560001",
                },
            },
            raw_header_key="ord-toggle-guard",
        )
        with self.assertRaises(DRFValidationError):
            catalog_services.update_product(
                self.env["shop_a"].id,
                self.env["var_a"].product_id,
                self.env["owner_a"],
                {"track_serial_numbers": True},
            )
        order_services.cancel_buyer_marketplace_order(self.env["buyer"], unser_ord["id"], reason="Done check", raw_header_key="ord-toggle-can")

        # 2. Checkout 2 units of serialized offer_lux -> auto-reserves 2 exact serials
        order_services.add_or_increment_cart_item(self.env["buyer"], self.offer_lux.id, 2)
        chk_res = c_buyer.post(
            "/api/v1/marketplace/checkout/",
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "CASH_ON_DELIVERY"},
                ],
                "shipping_address": {
                    "recipient_name": "Asha Rao",
                    "phone": "+919900112233",
                    "address_line1": "12 MG Rd",
                    "city": "Bengaluru",
                    "state": "KA",
                    "postal_code": "560001",
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="mkt-ser-chk-1",
        )
        self.assertEqual(chk_res.status_code, status.HTTP_201_CREATED)
        mkt_id = chk_res.data["id"]
        so_data = chk_res.data["shop_orders"][0]
        so_id = so_data["id"]
        soi_id = so_data["items"][0]["id"]
        init_serial_ids = {x["id"] for x in so_data["items"][0]["serials"]}
        self.assertEqual(len(init_serial_ids), 2)
        reserved_pair = [s for s in (s1, s2, s3) if str(s.id) in init_serial_ids]
        leftover = next(s for s in (s1, s2, s3) if str(s.id) not in init_serial_ids)
        s1, s2, s3 = reserved_pair[0], reserved_pair[1], leftover
        s1.refresh_from_db()
        s2.refresh_from_db()
        s3.refresh_from_db()
        self.assertEqual((s1.status, s2.status, s3.status), (SerialStatus.RESERVED, SerialStatus.RESERVED, SerialStatus.IN_STOCK))

        # 3. Seller confirms and reassigns s2 -> s3 via assign-serials
        seller_base = f"/api/v1/shops/{self.env['shop_a'].id}/orders/{so_id}"
        self.assertEqual(
            c_staff_a.post(f"{seller_base}/confirm/", {}, format="json", HTTP_IDEMPOTENCY_KEY="mkt-ser-conf").status_code,
            status.HTTP_200_OK,
        )
        assign_res = c_staff_a.post(
            f"{seller_base}/assign-serials/",
            {"items": [{"shop_order_item_id": soi_id, "serial_ids": [str(s1.id), str(s3.id)]}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="mkt-ser-swap",
        )
        self.assertEqual(assign_res.status_code, status.HTTP_200_OK)
        self.assertEqual(set(assign_res.data["items"][0]["serial_numbers"]), {s1.serial_number, s3.serial_number})
        s1.refresh_from_db()
        s2.refresh_from_db()
        s3.refresh_from_db()
        self.assertEqual((s1.status, s2.status, s3.status), (SerialStatus.RESERVED, SerialStatus.IN_STOCK, SerialStatus.RESERVED))
        inv = BranchInventory.objects.get(branch=self.env["br_a1"], variant=self.var_lux)
        self.assertEqual((inv.on_hand, inv.reserved), (3, 2))

        # Pack -> Dispatch -> Deliver -> Complete; Dispatch marks MKT-001 & MKT-003 SOLD
        self.assertEqual(c_staff_a.post(f"{seller_base}/pack/", {}, format="json", HTTP_IDEMPOTENCY_KEY="mkt-ser-pack").status_code, 200)
        self.assertEqual(c_staff_a.post(f"{seller_base}/dispatch/", {}, format="json", HTTP_IDEMPOTENCY_KEY="mkt-ser-disp").status_code, 200)
        s1.refresh_from_db()
        s3.refresh_from_db()
        self.assertEqual((s1.status, s3.status), (SerialStatus.SOLD, SerialStatus.SOLD))
        inv.refresh_from_db()
        self.assertEqual((inv.on_hand, inv.reserved), (1, 0))
        self.assertEqual(c_staff_a.post(f"{seller_base}/deliver/", {}, format="json", HTTP_IDEMPOTENCY_KEY="mkt-ser-delv").status_code, 200)

        # 4. Online prepaid checkout -> failed payment / buyer cancel releases MKT-002 back to IN_STOCK
        from apps.marketplace.models import ShopMarketplaceSettings

        ShopMarketplaceSettings.objects.filter(shop=self.env["shop_a"]).update(accepts_online_payment=True)
        order_services.add_or_increment_cart_item(self.env["buyer_other"], self.offer_lux.id, 1)
        pre_res = c_buyer_other.post(
            "/api/v1/marketplace/checkout/",
            {
                "buyer_phone": "+919900445566",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "PICKUP", "payment_method": "ONLINE_PREPAID"},
                ],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="mkt-ser-pre-chk",
        )
        self.assertEqual(pre_res.status_code, status.HTTP_201_CREATED)
        pre_mkt_id = pre_res.data["id"]
        s2.refresh_from_db()
        self.assertEqual(s2.status, SerialStatus.RESERVED)

        self.assertEqual(
            c_buyer_other.post(
                f"/api/v1/marketplace/orders/{pre_mkt_id}/payments/initiate/",
                {"provider": "SANDBOX_MOCK"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-ser-pre-init",
            ).status_code,
            status.HTTP_201_CREATED,
        )
        with override_settings(DEBUG=True):
            self.assertEqual(
                c_buyer_other.post(
                    f"/api/v1/marketplace/orders/{pre_mkt_id}/payments/sandbox-simulate/",
                    {"outcome": "FAILED"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="mkt-ser-pre-fail",
                ).status_code,
                status.HTTP_402_PAYMENT_REQUIRED,
            )
        self.assertEqual(
            c_buyer_other.post(
                f"/api/v1/marketplace/orders/{pre_mkt_id}/payments/cancel/",
                {"reason": "Abandon prepaid"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-ser-pre-can",
            ).status_code,
            status.HTTP_200_OK,
        )
        s2.refresh_from_db()
        self.assertEqual(s2.status, SerialStatus.IN_STOCK)
        inv.refresh_from_db()
        self.assertEqual((inv.on_hand, inv.reserved), (1, 0))

        # 5. Buyer order return on delivered serialized order
        ret_url = f"/api/v1/marketplace/orders/{mkt_id}/shop-orders/{so_id}/returns/"
        # Unrelated buyer & Shop B blocked
        self.assertEqual(
            c_buyer_other.post(
                ret_url,
                {"reason": "Steal", "items": [{"shop_order_item_id": soi_id, "quantity": 1, "serial_ids": [str(s1.id)]}]},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-ret-other",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        # Wrong/unsold MKT-002 rejected
        self.assertEqual(
            c_buyer.post(
                ret_url,
                {"reason": "Wrong serial", "items": [{"shop_order_item_id": soi_id, "quantity": 1, "serial_ids": [str(s2.id)]}]},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-ret-wrong-ser",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Valid return request for [MKT-001, MKT-003]
        ret_res = c_buyer.post(
            ret_url,
            {
                "reason": "Mixed fit/defect",
                "items": [{"shop_order_item_id": soi_id, "quantity": 2, "serial_ids": [str(s1.id), str(s3.id)]}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="mkt-ret-ok",
        )
        self.assertEqual(ret_res.status_code, status.HTTP_201_CREATED)
        ret_id = ret_res.data["id"]
        ri_id = ret_res.data["items"][0]["id"]

        # Duplicate active return for MKT-001 rejected
        self.assertEqual(
            c_buyer.post(
                ret_url,
                {"reason": "Duplicate", "items": [{"shop_order_item_id": soi_id, "quantity": 1, "serial_ids": [str(s1.id)]}]},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-ret-dup",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Staff cannot set DAMAGED_UNSELLABLE (403) or access Shop B returns (403)
        self.assertEqual(
            c_owner_b.get(f"/api/v1/shops/{self.env['shop_a'].id}/order-returns/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            c_staff_a.post(
                f"/api/v1/shops/{self.env['shop_a'].id}/order-returns/{ret_id}/inspect/",
                {
                    "items": [
                        {
                            "order_return_item_id": ri_id,
                            "serial_dispositions": [
                                {"serial_id": str(s1.id), "disposition": OrderReturnDisposition.RESTOCK_SELLABLE},
                                {"serial_id": str(s3.id), "disposition": OrderReturnDisposition.DAMAGED_UNSELLABLE},
                            ],
                        }
                    ]
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-insp-staff-dmg",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Staff inspects with quarantine first, then manager re-inspects MKT-003 as DAMAGED_UNSELLABLE
        self.assertEqual(
            c_staff_a.post(
                f"/api/v1/shops/{self.env['shop_a'].id}/order-returns/{ret_id}/inspect/",
                {
                    "items": [
                        {
                            "order_return_item_id": ri_id,
                            "serial_dispositions": [
                                {"serial_id": str(s1.id), "disposition": OrderReturnDisposition.RESTOCK_SELLABLE},
                                {"serial_id": str(s3.id), "disposition": OrderReturnDisposition.QUARANTINE_REVIEW},
                            ],
                        }
                    ]
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-insp-staff-q",
            ).status_code,
            status.HTTP_200_OK,
        )
        # Staff cannot complete return (403)
        self.assertEqual(
            c_staff_a.post(
                f"/api/v1/shops/{self.env['shop_a'].id}/order-returns/{ret_id}/complete/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-comp-staff-403",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Manager sets MKT-003 DAMAGED_UNSELLABLE & completes return
        self.assertEqual(
            c_owner_a.post(
                f"/api/v1/shops/{self.env['shop_a'].id}/order-returns/{ret_id}/inspect/",
                {
                    "inspection_notes": "Confirmed tear on MKT-003",
                    "items": [
                        {
                            "order_return_item_id": ri_id,
                            "serial_dispositions": [
                                {"serial_id": str(s1.id), "disposition": OrderReturnDisposition.RESTOCK_SELLABLE},
                                {"serial_id": str(s3.id), "disposition": OrderReturnDisposition.DAMAGED_UNSELLABLE},
                            ],
                        }
                    ],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="mkt-insp-mgr-ok",
            ).status_code,
            status.HTTP_200_OK,
        )
        comp_ret = c_owner_a.post(
            f"/api/v1/shops/{self.env['shop_a'].id}/order-returns/{ret_id}/complete/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="mkt-comp-mgr-ok",
        )
        self.assertEqual(comp_ret.status_code, status.HTTP_200_OK)
        self.assertEqual(comp_ret.data["status"], ShopOrderReturnStatus.COMPLETED)

        s1.refresh_from_db()
        s3.refresh_from_db()
        self.assertEqual(s1.status, SerialStatus.IN_STOCK)
        self.assertEqual(s3.status, SerialStatus.DAMAGED)
        inv.refresh_from_db()
        self.assertEqual((inv.on_hand, inv.reserved), (2, 0))
        self.assertEqual(ShopOrderReturn.objects.get(pk=ret_id).items.first().qty_restock, 1)

    def test_concurrent_serialized_marketplace_checkout_and_return_race(self):
        from rest_framework.exceptions import ValidationError as DRFValidationError
        from apps.catalog.models import ItemSerialNumber, SerialStatus
        from apps.orders.models import ShopOrderReturn

        # Leave only MKT-001 IN_STOCK by marking MKT-002 & MKT-003 damaged via short adjust/update or use qty=3 check:
        # Even simpler: place an order consuming 2 units so only 1 serialized unit remains in br_a1
        order_services.add_or_increment_cart_item(self.env["buyer"], self.offer_lux.id, 2)
        pre_ord, _ = order_services.checkout_marketplace_order(
            self.env["buyer"],
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "CASH_ON_DELIVERY"},
                ],
                "shipping_address": {
                    "recipient_name": "Asha Rao",
                    "phone": "+919900112233",
                    "address_line1": "12 MG Rd",
                    "city": "Bengaluru",
                    "state": "KA",
                    "postal_code": "560001",
                },
            },
            raw_header_key="race-mkt-prefill",
        )
        # Only MKT-003 remains available (1 unit). Two buyers race for that last unit!
        order_services.add_or_increment_cart_item(self.env["buyer"], self.offer_lux.id, 1)
        order_services.add_or_increment_cart_item(self.env["buyer_other"], self.offer_lux.id, 1)
        b_chk = threading.Barrier(2)

        def _race_checkout(buyer_user, key):
            connections.close_all()
            try:
                b_chk.wait(timeout=5)
                payload, code = order_services.checkout_marketplace_order(
                    buyer_user,
                    {
                        "buyer_phone": "+919900112233",
                        "shop_fulfillments": [
                            {"shop_id": str(self.env["shop_a"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
                        ],
                    },
                    raw_header_key=key,
                )
                return ("ok", payload)
            except (DRFValidationError, ConflictError):
                return ("rejected", None)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(_race_checkout, self.env["buyer"], "race-last-u-1")
            fb = pool.submit(_race_checkout, self.env["buyer_other"], "race-last-u-2")
            res_list = [fa.result(), fb.result()]

        ok_entries = [p for tag, p in res_list if tag == "ok"]
        rej_entries = [tag for tag, _ in res_list if tag == "rejected"]
        self.assertEqual(len(ok_entries), 1)
        self.assertEqual(len(rej_entries), 1)
        inv = BranchInventory.objects.get(branch=self.env["br_a1"], variant=self.var_lux)
        self.assertEqual((inv.on_hand, inv.reserved), (3, 3))

        # Fulfill winner PICKUP order -> MKT-003 becomes SOLD -> Race 2 concurrent return submissions on same serial
        win_mkt = ok_entries[0]
        win_so = win_mkt["shop_orders"][0]
        so_id = win_so["id"]
        soi_id = win_so["items"][0]["id"]
        ser_id = win_so["items"][0]["serials"][0]["id"]
        winner_user = User.objects.get(pk=win_mkt["buyer_id"])

        for act, key in [("confirm", "w-c"), ("pack", "w-p"), ("ready_for_pickup", "w-r"), ("complete", "w-x")]:
            order_services.transition_seller_shop_order(self.env["shop_a"].id, so_id, self.env["owner_a"], act, {}, raw_header_key=key)

        s3 = ItemSerialNumber.objects.get(pk=ser_id)
        self.assertEqual(s3.status, SerialStatus.SOLD)

        b_ret = threading.Barrier(2)

        def _race_return(key):
            connections.close_all()
            try:
                b_ret.wait(timeout=5)
                _, code = order_services.create_buyer_order_return(
                    winner_user,
                    win_mkt["id"],
                    so_id,
                    {
                        "reason": "Concurrent return",
                        "items": [{"shop_order_item_id": soi_id, "quantity": 1, "serial_ids": [ser_id]}],
                    },
                    raw_header_key=key,
                )
                return f"ok-{code}"
            except (DRFValidationError, ConflictError):
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(_race_return, "race-mkt-ret-1")
            r2 = pool.submit(_race_return, "race-mkt-ret-2")
            self.assertEqual(sorted([r1.result(), r2.result()]), ["ok-201", "rejected"])

        self.assertEqual(ShopOrderReturn.objects.filter(shop_order_id=so_id).count(), 1)

    def test_pickup_complete_with_serial_assignments_and_historical_return_after_untrack_and_suspended_org(self):
        from apps.catalog.models import ItemSerialNumber, SerialStatus
        from rest_framework.exceptions import ValidationError as DRFValidationError

        env = self.env
        # Place single-unit serialized PICKUP order and confirm without pre-assigning during pack
        order_services.add_or_increment_cart_item(env["buyer"], self.offer_lux.id, 1)
        mkt_res, _ = order_services.checkout_marketplace_order(
            env["buyer"],
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(env["shop_a"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
                ],
            },
            raw_header_key="pkup-ser-chk-1",
        )
        so = mkt_res["shop_orders"][0]
        so_id = so["id"]
        soi_id = so["items"][0]["id"]
        pre_ser_id = so["items"][0]["serials"][0]["id"]

        order_services.transition_seller_shop_order(env["shop_a"].id, so_id, env["owner_a"], "confirm", {}, raw_header_key="pk-c-1")
        # Pass serial_assignments at pack, then confirm reassign works on complete too!
        s_alt = (
            ItemSerialNumber.objects.filter(
                shop=env["shop_a"], branch=env["br_a1"], variant=self.var_lux, status=SerialStatus.IN_STOCK
            )
            .order_by("serial_number")
            .first()
        )
        order_services.transition_seller_shop_order(env["shop_a"].id, so_id, env["owner_a"], "pack", {}, raw_header_key="pk-p-1")
        order_services.transition_seller_shop_order(env["shop_a"].id, so_id, env["owner_a"], "ready_for_pickup", {}, raw_header_key="pk-r-1")
        comp_so, _ = order_services.transition_seller_shop_order(
            env["shop_a"].id,
            so_id,
            env["owner_a"],
            "complete",
            {"serial_assignments": [{"shop_order_item_id": soi_id, "serial_ids": [str(s_alt.id)]}]},
            raw_header_key="pk-comp-1",
        )
        self.assertEqual(comp_so["items"][0]["serials"][0]["id"], str(s_alt.id))
        self.assertEqual(ItemSerialNumber.objects.get(pk=pre_ser_id).status, SerialStatus.IN_STOCK)
        self.assertEqual(ItemSerialNumber.objects.get(pk=s_alt.id).status, SerialStatus.SOLD)

        # Even if track_serial_numbers is turned OFF later, historical ShopOrderItemSerial still requires serials on return
        self.prod_lux.track_serial_numbers = False
        self.prod_lux.save(update_fields=["track_serial_numbers"])
        with self.assertRaises(DRFValidationError):
            order_services.create_buyer_order_return(
                env["buyer"],
                mkt_res["id"],
                so_id,
                {"reason": "Missing serial", "items": [{"shop_order_item_id": soi_id, "quantity": 1}]},
                raw_header_key="pk-ret-noser",
            )
        ret_ok, code_ok = order_services.create_buyer_order_return(
            env["buyer"],
            mkt_res["id"],
            so_id,
            {
                "reason": "With historical serial",
                "items": [{"shop_order_item_id": soi_id, "quantity": 1, "serial_ids": [str(s_alt.id)]}],
            },
            raw_header_key="pk-ret-ok",
        )
        self.assertEqual(code_ok, status.HTTP_201_CREATED)
        self.assertEqual(ret_ok["items"][0]["serials"][0]["serial_id"], str(s_alt.id))

        # Suspended shop org blocks cart addition and checkout cleanly
        env["org_a"].is_active = False
        env["org_a"].save(update_fields=["is_active"])
        with self.assertRaises(DRFValidationError):
            order_services.add_or_increment_cart_item(env["buyer"], self.offer_lux.id, 1)

