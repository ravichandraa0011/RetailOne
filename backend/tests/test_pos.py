from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.catalog.codes import build_catalog_qr_payload
from apps.inventory import services as inv_services
from apps.inventory.models import (
    BranchInventory,
    InventoryOperation,
    MovementType,
    OperationType,
    StockMovement,
)
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.pos import services as pos_services
from apps.pos.models import (
    POSOperation,
    POSPayment,
    POSPaymentMethod,
    POSPaymentStatus,
    POSSale,
    POSSaleStatus,
    SalePaymentStatus,
)
from apps.shops import services as shop_services
from apps.shops.models import (
    BranchAccessScope,
    BranchRole,
    BranchStatus,
    ShopRole,
)

User = get_user_model()


class POSFunctionalAndSecurityTests(APITestCase):
    """Phase 7B1 tests: Lookup, draft lifecycle, cash/external payments, recovery, idempotency, receipts, RBAC."""

    def setUp(self):
        self.owner = User.objects.create_user(email="pos_owner@r1.test", password="Password123!")
        self.mgr_all = User.objects.create_user(email="pos_mgr_all@r1.test", password="Password123!")
        self.bm_a = User.objects.create_user(email="pos_bm_a@r1.test", password="Password123!")
        self.staff_a = User.objects.create_user(email="pos_staff_a@r1.test", password="Password123!")
        self.staff_b = User.objects.create_user(email="pos_staff_b@r1.test", password="Password123!")
        self.viewer_a = User.objects.create_user(email="pos_viewer_a@r1.test", password="Password123!")
        self.orgmgr_nosm = User.objects.create_user(email="pos_orgmgr_nosm@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="pos_outsider@r2.test", password="Password123!")

        self.org1 = Organization.objects.create(name="Kala Counter Retail")
        self.org2 = Organization.objects.create(name="Other Merchant Co")

        self.mem_owner = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_mgr_all = OrganizationMembership.objects.create(
            organization=self.org1, user=self.mgr_all, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_bm_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.bm_a, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.staff_a, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_staff_b = OrganizationMembership.objects.create(
            organization=self.org1, user=self.staff_b, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_viewer_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.viewer_a, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )
        self.mem_orgmgr_nosm = OrganizationMembership.objects.create(
            organization=self.org1, user=self.orgmgr_nosm, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_outsider = OrganizationMembership.objects.create(
            organization=self.org2, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

        self.shop = shop_services.create_shop(
            self.org1.id,
            self.owner,
            {"name": "Kala Silk House", "code": "KSH"},
            owner_membership_id=self.mem_owner.id,
        )
        self.branch_a = shop_services.create_branch(self.shop.id, self.owner, {"name": "Branch A", "code": "BRA"})
        self.branch_b = shop_services.create_branch(self.shop.id, self.owner, {"name": "Branch B", "code": "BRB"})
        shop_services.activate_shop(self.shop.id, self.owner)

        self.shop2 = shop_services.create_shop(
            self.org2.id,
            self.outsider,
            {"name": "Other Shop", "code": "OTH"},
            owner_membership_id=self.mem_outsider.id,
        )
        self.branch_other = shop_services.create_branch(
            self.shop2.id, self.outsider, {"name": "Other Main", "code": "OMN"}
        )
        shop_services.activate_shop(self.shop2.id, self.outsider)

        # Assign roles cleanly
        shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_mgr_all.id, ShopRole.SHOP_MANAGER, BranchAccessScope.ALL_BRANCHES
        )
        sm_bm_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_bm_a.id, ShopRole.SHOP_MANAGER, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_bm_a.id, BranchRole.BRANCH_MANAGER)

        sm_staff_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_a.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_staff_a.id, BranchRole.BRANCH_STAFF)

        sm_staff_b = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_b.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_b.id, self.owner, sm_staff_b.id, BranchRole.BRANCH_STAFF)

        sm_viewer_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_viewer_a.id, ShopRole.SHOP_VIEWER, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_viewer_a.id, BranchRole.BRANCH_VIEWER)

        # Products & Variants
        self.p1 = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Cotton Kurta", "product_code": "KRT01", "base_price": "499.95"},
        )
        self.v1 = catalog_services.create_variant(
            self.shop.id,
            self.p1.id,
            self.owner,
            {"size": "M", "color": "Ivory", "sku": "KRT-IVR-M", "internal_barcode": "890123450001"},
        )
        self.v2 = catalog_services.create_variant(
            self.shop.id,
            self.p1.id,
            self.owner,
            {
                "size": "L",
                "color": "Indigo",
                "sku": "KRT-IND-L",
                "internal_barcode": "890123450002",
                "price_override": "549.50",
            },
        )
        catalog_services.activate_product(self.shop.id, self.p1.id, self.owner)

        self.p_draft = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Draft Trouser", "product_code": "DRF01", "base_price": "799.00"},
        )
        self.v_draft = catalog_services.create_variant(
            self.shop.id,
            self.p_draft.id,
            self.owner,
            {"size": "32", "color": "Black", "sku": "DRF-BLK-32"},
        )

        # Seed inventory in Branch A & B
        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "idempotency_key": "seed-pos-a",
                "receipt_type": MovementType.OPENING_STOCK,
                "items": [
                    {"variant_id": str(self.v1.id), "quantity": 10},
                    {"variant_id": str(self.v2.id), "quantity": 5},
                ],
            },
        )
        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_b.id,
            self.owner,
            {
                "idempotency_key": "seed-pos-b",
                "receipt_type": MovementType.OPENING_STOCK,
                "items": [{"variant_id": str(self.v1.id), "quantity": 4}],
            },
        )

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user=user)
        return c

    def test_catalog_lookup_barcode_sku_pricing_and_branch_isolation(self):
        c_staff_a = self._client(self.staff_a)
        url_a = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/catalog/"

        # Exact barcode lookup prioritizes v2 and returns authoritative price_override & branch stock
        res = c_staff_a.get(url_a, {"barcode": "890123450002"})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["count"], 1)
        row = res.data["results"][0]
        self.assertEqual(row["sku"], "KRT-IND-L")
        self.assertEqual(row["unit_price"], "549.50")
        self.assertEqual(row["available"], 5)

        # Search by product code excludes draft products
        res_search = c_staff_a.get(url_a, {"search": "KRT01"})
        self.assertEqual(res_search.status_code, status.HTTP_200_OK)
        self.assertEqual(res_search.data["count"], 2)
        skus = {r["sku"] for r in res_search.data["results"]}
        self.assertEqual(skus, {"KRT-IVR-M", "KRT-IND-L"})

        # Branch B staff cannot look up Branch A catalog
        c_staff_b = self._client(self.staff_b)
        res_denied = c_staff_b.get(url_a)
        self.assertEqual(res_denied.status_code, status.HTTP_403_FORBIDDEN)

        # Branch B catalog shows v2 available=0 and hides it when in_stock_only=true
        url_b = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_b.id}/catalog/"
        res_b_stock = c_staff_b.get(url_b, {"in_stock_only": "true"})
        self.assertEqual(res_b_stock.status_code, status.HTTP_200_OK)
        self.assertEqual([r["sku"] for r in res_b_stock.data["results"]], ["KRT-IVR-M"])

    def test_fast_cash_checkout_decimal_change_inventory_and_receipt(self):
        c_staff_a = self._client(self.staff_a)
        checkout_url = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/checkout/"

        # Reject underpaid cash
        bad_res = c_staff_a.post(
            checkout_url,
            {
                "items": [{"variant_id": str(self.v1.id), "quantity": 2}],
                "payment": {"payment_method": "CASH", "amount": "999.90", "tendered_amount": "500.00"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="chk-underpay",
        )
        self.assertEqual(bad_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(POSSale.objects.count(), 0)

        # 3 * 499.95 = 1499.85; tendered 2000.00 -> change 500.15
        res = c_staff_a.post(
            checkout_url,
            {
                "customer_name": "Aditi Sharma",
                "customer_phone": "9876543210",
                "items": [{"variant_id": str(self.v1.id), "quantity": 3}],
                "payment": {
                    "payment_method": "CASH",
                    "tendered_amount": "2000.00",
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="chk-cash-1",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        sale_data = res.data["sale"]
        rcpt_data = res.data["receipt"]
        self.assertEqual(sale_data["sale_number"], "POS-00001")
        self.assertEqual(sale_data["receipt_number"], "RCP-00001")
        self.assertEqual(sale_data["status"], POSSaleStatus.COMPLETED)
        self.assertEqual(sale_data["payment_status"], SalePaymentStatus.PAID)
        self.assertEqual(sale_data["subtotal_amount"], "1499.85")
        self.assertEqual(sale_data["discount_amount"], "0.00")
        self.assertEqual(sale_data["tax_amount"], "0.00")
        self.assertEqual(sale_data["total_amount"], "1499.85")
        self.assertEqual(sale_data["cash_change_given"], "500.15")
        self.assertFalse(sale_data["tax_configured"])

        self.assertEqual(rcpt_data["document_title"], "Sales Receipt")
        self.assertIn("non-taxable", rcpt_data["tax_disclaimer"].lower())

        # Inventory deducted via SALE_DEDUCTION
        inv = BranchInventory.objects.get(branch=self.branch_a, variant=self.v1)
        self.assertEqual(inv.on_hand, 7)
        mv = StockMovement.objects.get(
            branch=self.branch_a, variant=self.v1, movement_type=MovementType.SALE_DEDUCTION
        )
        self.assertEqual(mv.quantity_delta, -3)
        self.assertEqual(mv.reference_code, "POS-00001")

        # Receipt GET endpoint accessible to Branch A Viewer, denied to Branch B Staff
        receipt_url = f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_data['id']}/receipt/"
        self.assertEqual(self._client(self.viewer_a).get(receipt_url).status_code, status.HTTP_200_OK)
        self.assertEqual(self._client(self.staff_b).get(receipt_url).status_code, status.HTTP_404_NOT_FOUND)

    def test_fast_checkout_atomic_rollback_on_insufficient_stock(self):
        c_staff_a = self._client(self.staff_a)
        checkout_url = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/checkout/"
        res = c_staff_a.post(
            checkout_url,
            {
                "items": [{"variant_id": str(self.v2.id), "quantity": 99}],
                "payment": {"payment_method": "CASH", "tendered_amount": "60000.00"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="chk-fail-stock",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(POSSale.objects.count(), 0)
        self.assertEqual(POSPayment.objects.count(), 0)
        self.assertEqual(InventoryOperation.objects.filter(operation_type=OperationType.SALE_DEDUCTION).count(), 0)
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.v2).on_hand, 5)

    def test_external_upi_card_confirmation_lifecycle_and_cancellation(self):
        c_staff_a = self._client(self.staff_a)
        sales_url = f"/api/v1/shops/{self.shop.id}/pos/sales/"

        # 1. Create Draft -> NO stock deducted
        draft_res = c_staff_a.post(
            sales_url,
            {
                "branch_id": str(self.branch_a.id),
                "items": [{"variant_id": str(self.v2.id), "quantity": 2}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-draft-1",
        )
        self.assertEqual(draft_res.status_code, status.HTTP_201_CREATED)
        sale_id = draft_res.data["id"]
        self.assertEqual(draft_res.data["total_amount"], "1099.00")
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.v2).on_hand, 5)

        # 2. Record unconfirmed EXTERNAL_UPI -> stays PENDING; completion blocked
        pay_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/",
            {
                "payment_method": POSPaymentMethod.EXTERNAL_UPI,
                "amount": "1099.00",
                "confirmed_received": False,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-pay-pending",
        )
        self.assertEqual(pay_res.status_code, status.HTTP_201_CREATED)
        pay1_id = pay_res.data["payment"]["id"]
        self.assertEqual(pay_res.data["payment"]["status"], POSPaymentStatus.PENDING)
        self.assertEqual(pay_res.data["sale"]["payment_status"], SalePaymentStatus.UNPAID)

        comp_blocked = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/complete/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-comp-blocked",
        )
        self.assertEqual(comp_blocked.status_code, status.HTTP_400_BAD_REQUEST)

        # 3. Fail the pending UPI attempt -> payment_status becomes FAILED
        fail_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/{pay1_id}/fail/",
            {"failure_reason": "UPI timeout"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-pay-fail",
        )
        self.assertEqual(fail_res.status_code, status.HTTP_200_OK)
        self.assertEqual(fail_res.data["payment"]["status"], POSPaymentStatus.FAILED)
        self.assertEqual(fail_res.data["sale"]["payment_status"], SalePaymentStatus.FAILED)

        # 4. External payment cannot specify change (tendered != amount)
        bad_card = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/",
            {
                "payment_method": POSPaymentMethod.EXTERNAL_CARD,
                "amount": "1099.00",
                "tendered_amount": "1200.00",
                "confirmed_received": True,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-card-bad",
        )
        self.assertEqual(bad_card.status_code, status.HTTP_400_BAD_REQUEST)

        # 5. Record PENDING EXTERNAL_CARD then explicitly confirm it
        card_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/",
            {
                "payment_method": POSPaymentMethod.EXTERNAL_CARD,
                "amount": "1099.00",
                "confirmed_received": False,
                "external_reference": "POS-TERMINAL-8891",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-card-pending",
        )
        self.assertEqual(card_res.status_code, status.HTTP_201_CREATED)
        pay2_id = card_res.data["payment"]["id"]

        conf_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/{pay2_id}/confirm/",
            {"confirmation_notes": "Slip signed by customer"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-card-confirm",
        )
        self.assertEqual(conf_res.status_code, status.HTTP_200_OK)
        self.assertEqual(conf_res.data["payment"]["status"], POSPaymentStatus.CONFIRMED)
        self.assertEqual(conf_res.data["sale"]["payment_status"], SalePaymentStatus.PAID)

        # Editing items now refused because confirmed payment exists
        edit_locked = c_staff_a.patch(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/",
            {"items": [{"variant_id": str(self.v2.id), "quantity": 1}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-edit-locked",
        )
        self.assertEqual(edit_locked.status_code, status.HTTP_409_CONFLICT)

        # Complete sale succeeds and deducts 2 units
        comp_ok = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/complete/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-comp-ok",
        )
        self.assertEqual(comp_ok.status_code, status.HTTP_200_OK)
        self.assertEqual(comp_ok.data["sale"]["status"], POSSaleStatus.COMPLETED)
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.v2).on_hand, 3)

        # Cannot cancel COMPLETED sale
        cancel_completed = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/cancel/",
            {"reason": "Too late"},
            format="json",
        )
        self.assertEqual(cancel_completed.status_code, status.HTTP_409_CONFLICT)

        # Unpaid draft CAN be cancelled and stays non-deducted
        d2 = c_staff_a.post(
            sales_url,
            {
                "branch_id": str(self.branch_a.id),
                "items": [{"variant_id": str(self.v1.id), "quantity": 1}],
            },
            format="json",
        )
        d2_id = d2.data["id"]
        c2 = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{d2_id}/cancel/",
            {"reason": "Customer changed mind"},
            format="json",
        )
        self.assertEqual(c2.status_code, status.HTTP_200_OK)
        self.assertEqual(c2.data["status"], POSSaleStatus.CANCELLED)

    def test_payment_recovery_when_stock_drops_before_completion(self):
        c_staff_a = self._client(self.staff_a)

        # Draft for 3 units of v2 (currently 5 available in Branch A)
        draft_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/",
            {
                "branch_id": str(self.branch_a.id),
                "items": [{"variant_id": str(self.v2.id), "quantity": 3}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="rec-draft",
        )
        self.assertEqual(draft_res.status_code, status.HTTP_201_CREATED)
        sale_id = draft_res.data["id"]

        # Record confirmed external UPI payment BEFORE stock runs out
        pay_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/",
            {
                "payment_method": POSPaymentMethod.EXTERNAL_UPI,
                "amount": "1648.50",
                "confirmed_received": True,
                "external_reference": "UTR-99112233",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="rec-pay",
        )
        self.assertEqual(pay_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(pay_res.data["sale"]["payment_status"], SalePaymentStatus.PAID)

        # Simulate another cashier / adjustment taking 4 units -> only 1 remains
        inv_services.record_stock_adjustment(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "idempotency_key": "rec-drop-stock",
                "adjustment_type": "LOSS",
                "variant_id": str(self.v2.id),
                "quantity": 4,
                "reason": "Simulated concurrent sale drop",
            },
        )
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.v2).on_hand, 1)

        # Complete sale encounters insufficient stock -> returns 409 and preserves CONFIRMED payment + reconciliation flag
        comp_fail = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/complete/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rec-complete-1",
        )
        self.assertEqual(comp_fail.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(comp_fail.data["code"], "insufficient_stock_payment_preserved")
        self.assertTrue(comp_fail.data["reconciliation_required"])

        sale_db = POSSale.objects.get(pk=sale_id)
        self.assertEqual(sale_db.status, POSSaleStatus.DRAFT)
        self.assertEqual(sale_db.receipt_number, "")
        self.assertTrue(sale_db.reconciliation_required)
        self.assertEqual(sale_db.confirmed_paid_amount, Decimal("1648.50"))
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.v2).on_hand, 1)
        self.assertEqual(StockMovement.objects.filter(reference_id=sale_db.id).count(), 0)

        # Cancelling a sale with confirmed payment is blocked to preserve payment audit
        cancel_blocked = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/cancel/",
            {"reason": "Try cancel paid draft"},
            format="json",
        )
        self.assertEqual(cancel_blocked.status_code, status.HTTP_409_CONFLICT)

        # Restock branch by 5 (1 -> 6) and retry completion (even with the SAME idempotency key!)
        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "idempotency_key": "rec-restock",
                "receipt_type": MovementType.PURCHASE_RECEIPT,
                "items": [{"variant_id": str(self.v2.id), "quantity": 5}],
            },
        )

        comp_retry = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/complete/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rec-complete-1",
        )
        self.assertEqual(comp_retry.status_code, status.HTTP_200_OK)
        self.assertEqual(comp_retry.data["sale"]["status"], POSSaleStatus.COMPLETED)
        self.assertFalse(comp_retry.data["sale"]["reconciliation_required"])
        self.assertEqual(comp_retry.data["receipt"]["receipt_number"], "RCP-00001")
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.v2).on_hand, 3)

    def test_idempotency_replay_conflict_and_auth_before_replay(self):
        c_staff_a = self._client(self.staff_a)
        c_staff_b = self._client(self.staff_b)

        # Blank key rejected
        blank_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/checkout/",
            {
                "items": [{"variant_id": str(self.v1.id), "quantity": 1}],
                "payment": {"payment_method": "CASH"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="   ",
        )
        self.assertEqual(blank_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Create sale draft with idempotency key
        draft_url = f"/api/v1/shops/{self.shop.id}/pos/sales/"
        payload = {
            "branch_id": str(self.branch_a.id),
            "items": [{"variant_id": str(self.v1.id), "quantity": 1}],
        }
        r1 = c_staff_a.post(draft_url, payload, format="json", HTTP_IDEMPOTENCY_KEY="pos-idem-1")
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)

        # Same key + identical payload replays exact original response without extra row
        r2 = c_staff_a.post(draft_url, payload, format="json", HTTP_IDEMPOTENCY_KEY="pos-idem-1")
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r1.data["id"], r2.data["id"])
        self.assertEqual(POSSale.objects.count(), 1)

        # Same key + different payload -> 409 Conflict
        r3 = c_staff_a.post(
            draft_url,
            {"branch_id": str(self.branch_a.id), "items": [{"variant_id": str(self.v1.id), "quantity": 2}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-idem-1",
        )
        self.assertEqual(r3.status_code, status.HTTP_409_CONFLICT)

        # Branch B staff replaying Branch A's draft idempotency key on Branch A MUST receive 403 BEFORE replay
        r4 = c_staff_b.post(draft_url, payload, format="json", HTTP_IDEMPOTENCY_KEY="pos-idem-1")
        self.assertEqual(r4.status_code, status.HTTP_403_FORBIDDEN)

    def test_rbac_viewer_org_manager_outsider_and_shop_lifecycle_restrictions(self):
        sales_url = f"/api/v1/shops/{self.shop.id}/pos/sales/"
        draft_payload = {
            "branch_id": str(self.branch_a.id),
            "items": [{"variant_id": str(self.v1.id), "quantity": 1}],
        }

        # Viewer denied POS writes
        self.assertEqual(self._client(self.viewer_a).post(sales_url, draft_payload, format="json").status_code, 403)
        # Org manager without ShopMembership denied POS read & write
        self.assertEqual(self._client(self.orgmgr_nosm).get(sales_url).status_code, 403)
        self.assertEqual(self._client(self.orgmgr_nosm).post(sales_url, draft_payload, format="json").status_code, 403)
        # Cross-shop outsider denied
        self.assertEqual(self._client(self.outsider).get(sales_url).status_code, 403)

        # Deactivate Branch B on an ACTIVE shop -> Branch B checkout blocked (400)
        shop_services.deactivate_branch(self.shop.id, self.branch_b.id, self.owner)
        res_inactive_br = self._client(self.owner).post(
            f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_b.id}/checkout/",
            {
                "items": [{"variant_id": str(self.v1.id), "quantity": 1}],
                "payment": {"payment_method": "CASH"},
            },
            format="json",
        )
        self.assertEqual(res_inactive_br.status_code, status.HTTP_400_BAD_REQUEST)

        # Deactivated shop denies POS writes (403); reactivated with primary_branch restores POS
        shop_services.deactivate_shop(self.shop.id, self.owner)
        self.assertEqual(self._client(self.owner).post(sales_url, draft_payload, format="json").status_code, 403)
        shop_services.reactivate_shop(self.shop.id, self.owner, primary_branch_id=self.branch_a.id)
        self.assertEqual(self._client(self.owner).post(sales_url, draft_payload, format="json").status_code, 201)

    def test_pos_operation_immutability(self):
        c_staff_a = self._client(self.staff_a)
        res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/",
            {
                "branch_id": str(self.branch_a.id),
                "items": [{"variant_id": str(self.v1.id), "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="immut-op-1",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        op = POSOperation.objects.get(shop=self.shop, idempotency_key="immut-op-1")
        with self.assertRaises(Exception):
            op.save()
        with self.assertRaises(Exception):
            op.delete()

    def test_confirm_payment_preserves_reference_and_notes_unless_explicitly_cleared(self):
        c_staff_a = self._client(self.staff_a)
        draft_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/",
            {
                "branch_id": str(self.branch_a.id),
                "items": [{"variant_id": str(self.v1.id), "quantity": 1}],
            },
            format="json",
        )
        self.assertEqual(draft_res.status_code, status.HTTP_201_CREATED)
        sale_id = draft_res.data["id"]

        pay_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/",
            {
                "payment_method": POSPaymentMethod.EXTERNAL_UPI,
                "amount": "499.95",
                "confirmed_received": False,
                "external_reference": "UTR-KEEP-9988",
                "confirmation_notes": "Customer showed UPI app screen",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ref-keep-pay",
        )
        self.assertEqual(pay_res.status_code, status.HTTP_201_CREATED)
        pay_id = pay_res.data["payment"]["id"]

        # Confirm with blank strings -> must NOT erase saved external_reference or confirmation_notes
        conf_res = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/{pay_id}/confirm/",
            {"external_reference": "", "confirmation_notes": ""},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ref-keep-confirm",
        )
        self.assertEqual(conf_res.status_code, status.HTTP_200_OK)
        self.assertEqual(conf_res.data["payment"]["status"], POSPaymentStatus.CONFIRMED)
        self.assertEqual(conf_res.data["payment"]["external_reference"], "UTR-KEEP-9988")
        self.assertEqual(conf_res.data["payment"]["confirmation_notes"], "Customer showed UPI app screen")

        # Ambiguous clear flag + non-empty reference is rejected
        d2 = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/",
            {"branch_id": str(self.branch_a.id), "items": [{"variant_id": str(self.v1.id), "quantity": 1}]},
            format="json",
        ).data["id"]
        p2 = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{d2}/payments/",
            {
                "payment_method": POSPaymentMethod.EXTERNAL_CARD,
                "amount": "499.95",
                "confirmed_received": False,
                "external_reference": "TEMP-REF",
            },
            format="json",
        ).data["payment"]["id"]
        bad_clear = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{d2}/payments/{p2}/confirm/",
            {"external_reference": "NEW-REF", "clear_external_reference": True},
            format="json",
        )
        self.assertEqual(bad_clear.status_code, status.HTTP_400_BAD_REQUEST)

        # Explicit clear_external_reference=True clears cleanly
        ok_clear = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{d2}/payments/{p2}/confirm/",
            {"clear_external_reference": True},
            format="json",
        )
        self.assertEqual(ok_clear.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_clear.data["payment"]["external_reference"], "")

    def test_catalog_lookup_handles_unpriced_and_zero_price_variants_safely(self):
        # Create active unpriced product/variant and zero-price product/variant
        p_unpriced = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Unpriced Scarf", "product_code": "UNP01"},
        )
        v_unpriced = catalog_services.create_variant(
            self.shop.id,
            p_unpriced.id,
            self.owner,
            {"size": "Free", "color": "Red", "sku": "UNP-RED-F", "internal_barcode": "890999900001"},
        )
        catalog_services.activate_product(self.shop.id, p_unpriced.id, self.owner)

        p_zero = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Zero Promo Bag", "product_code": "ZRO01", "base_price": "0.00"},
        )
        v_zero = catalog_services.create_variant(
            self.shop.id,
            p_zero.id,
            self.owner,
            {"size": "Free", "color": "White", "sku": "ZRO-WHT-F", "internal_barcode": "890999900002"},
        )
        catalog_services.activate_product(self.shop.id, p_zero.id, self.owner)

        c_staff_a = self._client(self.staff_a)
        catalog_url = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/catalog/"

        # 1. General catalog lookup returns priced variants cleanly and excludes unpriced/zero-price
        res_list = c_staff_a.get(catalog_url)
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        skus = {r["sku"] for r in res_list.data["results"]}
        self.assertEqual(skus, {"KRT-IVR-M", "KRT-IND-L"})

        # 2. Exact barcode/SKU lookup targeting unpriced variant returns clear 400 validation error
        res_unpriced_bc = c_staff_a.get(catalog_url, {"barcode": "890999900001"})
        self.assertEqual(res_unpriced_bc.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("no configured selling price", str(res_unpriced_bc.data).lower())

        res_unpriced_sku = c_staff_a.get(catalog_url, {"search": "UNP-RED-F"})
        self.assertEqual(res_unpriced_sku.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("no configured selling price", str(res_unpriced_sku.data).lower())

        # Exact barcode lookup for zero-price variant rejects zero-price POS policy cleanly
        res_zero_bc = c_staff_a.get(catalog_url, {"barcode": "890999900002"})
        self.assertEqual(res_zero_bc.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("zero-price", str(res_zero_bc.data).lower())

        # 3. Neither unpriced nor 0.00 variants can create draft sales or fast checkouts
        for bad_vid in (v_unpriced.id, v_zero.id):
            d_bad = c_staff_a.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/",
                {"branch_id": str(self.branch_a.id), "items": [{"variant_id": str(bad_vid), "quantity": 1}]},
                format="json",
            )
            self.assertEqual(d_bad.status_code, status.HTTP_400_BAD_REQUEST)

            c_bad = c_staff_a.post(
                f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/checkout/",
                {
                    "items": [{"variant_id": str(bad_vid), "quantity": 1}],
                    "payment": {"payment_method": "CASH"},
                },
                format="json",
            )
            self.assertEqual(c_bad.status_code, status.HTTP_400_BAD_REQUEST)

        self.assertEqual(POSSale.objects.count(), 0)
        self.assertEqual(POSPayment.objects.count(), 0)

    def test_idempotency_replay_after_price_change_deactivation_and_all_mutations_auth_first(self):
        c_staff_a = self._client(self.staff_a)
        c_staff_b = self._client(self.staff_b)

        # 1. atomic_checkout with omitted payment.amount replays even after price change AND product deactivation
        chk_url = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/checkout/"
        chk_payload = {
            "items": [{"variant_id": str(self.v1.id), "quantity": 1}],
            "payment": {"payment_method": "CASH"},
        }
        r_chk_1 = c_staff_a.post(chk_url, chk_payload, format="json", HTTP_IDEMPOTENCY_KEY="chk-stable-key")
        self.assertEqual(r_chk_1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r_chk_1.data["sale"]["total_amount"], "499.95")

        # Change catalog base_price and deactivate v1, then retry same request -> replays 201 cleanly
        catalog_services.update_product(self.shop.id, self.p1.id, self.owner, {"base_price": "699.00"})
        catalog_services.deactivate_variant(self.shop.id, self.p1.id, self.v1.id, self.owner)

        r_chk_replay = c_staff_a.post(chk_url, chk_payload, format="json", HTTP_IDEMPOTENCY_KEY="chk-stable-key")
        self.assertEqual(r_chk_replay.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r_chk_replay.data["sale"]["id"], r_chk_1.data["sale"]["id"])
        self.assertEqual(r_chk_replay.data["sale"]["total_amount"], "499.95")
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.v1).on_hand, 9)

        # Same key with changed payment or cart returns 409 Conflict
        r_chk_conflict = c_staff_a.post(
            chk_url,
            {"items": [{"variant_id": str(self.v1.id), "quantity": 2}], "payment": {"payment_method": "CASH"}},
            format="json",
            HTTP_IDEMPOTENCY_KEY="chk-stable-key",
        )
        self.assertEqual(r_chk_conflict.status_code, status.HTTP_409_CONFLICT)

        # Auth before replay on atomic_checkout: Branch B staff gets 403
        r_chk_b = c_staff_b.post(chk_url, chk_payload, format="json", HTTP_IDEMPOTENCY_KEY="chk-stable-key")
        self.assertEqual(r_chk_b.status_code, status.HTTP_403_FORBIDDEN)

        # Test create_draft_sale replay after archiving the product
        p_arch = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Archivable Scarf", "product_code": "ARC01", "base_price": "350.00"},
        )
        v_arch = catalog_services.create_variant(
            self.shop.id,
            p_arch.id,
            self.owner,
            {"size": "One", "color": "Tan", "sku": "ARC-TAN-1"},
        )
        catalog_services.activate_product(self.shop.id, p_arch.id, self.owner)
        draft_url = f"/api/v1/shops/{self.shop.id}/pos/sales/"
        arch_draft_payload = {
            "branch_id": str(self.branch_a.id),
            "items": [{"variant_id": str(v_arch.id), "quantity": 1}],
        }
        d_arch_res = c_staff_a.post(draft_url, arch_draft_payload, format="json", HTTP_IDEMPOTENCY_KEY="draft-deact-key")
        self.assertEqual(d_arch_res.status_code, status.HTTP_201_CREATED)

        catalog_services.archive_product(self.shop.id, p_arch.id, self.owner)
        d_arch_replay = c_staff_a.post(draft_url, arch_draft_payload, format="json", HTTP_IDEMPOTENCY_KEY="draft-deact-key")
        self.assertEqual(d_arch_replay.status_code, status.HTTP_201_CREATED)
        self.assertEqual(d_arch_replay.data["id"], d_arch_res.data["id"])

        draft_payload = {
            "branch_id": str(self.branch_a.id),
            "items": [{"variant_id": str(self.v2.id), "quantity": 1}],
        }
        sale_id = c_staff_a.post(draft_url, draft_payload, format="json", HTTP_IDEMPOTENCY_KEY="auth-create-key").data["id"]
        self.assertEqual(
            c_staff_b.post(draft_url, draft_payload, format="json", HTTP_IDEMPOTENCY_KEY="auth-create-key").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # 2. Verify auth-before-replay across ALL remaining POS mutation services (Branch B staff -> 403)
        upd_payload = {"notes": "Counter 1", "items": [{"variant_id": str(self.v2.id), "quantity": 1}]}
        self.assertEqual(
            c_staff_a.patch(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/",
                upd_payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-upd-key",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            c_staff_b.patch(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/",
                upd_payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-upd-key",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Fail pending payment key + Confirm payment key + Complete sale key + Cancel draft key
        fail_pay_payload = {
            "payment_method": POSPaymentMethod.EXTERNAL_UPI,
            "amount": "549.50",
            "confirmed_received": False,
        }
        p_fail_id = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/",
            fail_pay_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="auth-pay-key",
        ).data["payment"]["id"]
        self.assertEqual(
            c_staff_b.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/",
                fail_pay_payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-pay-key",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.assertEqual(
            c_staff_a.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/{p_fail_id}/fail/",
                {"failure_reason": "timeout"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-fail-key",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            c_staff_b.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/{p_fail_id}/fail/",
                {"failure_reason": "timeout"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-fail-key",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        p_ok_id = c_staff_a.post(
            f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/",
            {"payment_method": POSPaymentMethod.EXTERNAL_CARD, "amount": "549.50", "confirmed_received": False},
            format="json",
            HTTP_IDEMPOTENCY_KEY="auth-pay2-key",
        ).data["payment"]["id"]
        self.assertEqual(
            c_staff_a.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/{p_ok_id}/confirm/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-conf-key",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            c_staff_b.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/payments/{p_ok_id}/confirm/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-conf-key",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.assertEqual(
            c_staff_a.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/complete/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-comp-key",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            c_staff_b.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{sale_id}/complete/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-comp-key",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        d_cancel_id = c_staff_a.post(draft_url, draft_payload, format="json").data["id"]
        self.assertEqual(
            c_staff_a.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{d_cancel_id}/cancel/",
                {"reason": "walked out"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-cancel-key",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            c_staff_b.post(
                f"/api/v1/shops/{self.shop.id}/pos/sales/{d_cancel_id}/cancel/",
                {"reason": "walked out"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="auth-cancel-key",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_pos_qr_scan_lookup_and_isolation(self):
        c_staff_a = self._client(self.staff_a)
        url_a = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/catalog/"

        # Scanning variant QR payload via search bar or explicit ?qr= resolves exact active variant
        v2_qr = build_catalog_qr_payload(None, self.shop.id, self.p1.id, self.v2.id)
        res_search_qr = c_staff_a.get(url_a, {"search": v2_qr})
        self.assertEqual(res_search_qr.status_code, status.HTTP_200_OK)
        self.assertEqual(res_search_qr.data["count"], 1)
        row = res_search_qr.data["results"][0]
        self.assertEqual(row["variant_id"], str(self.v2.id))
        self.assertEqual(row["sku"], "KRT-IND-L")
        self.assertEqual(row["barcode_type"], "INTERNAL_CODE128")

        res_param_qr = c_staff_a.get(url_a, {"qr": build_catalog_qr_payload(None, self.shop.id, self.p1.id)})
        self.assertEqual(res_param_qr.status_code, status.HTTP_200_OK)
        self.assertEqual(res_param_qr.data["count"], 2)

        # Draft product QR is excluded cleanly in POS lookup
        draft_qr = build_catalog_qr_payload(None, self.shop.id, self.p_draft.id, self.v_draft.id)
        res_draft = c_staff_a.get(url_a, {"qr": draft_qr})
        self.assertEqual(res_draft.status_code, status.HTTP_200_OK)
        self.assertEqual(res_draft.data["count"], 0)

        # Unpriced variant QR enforces clear POS pricing policy error
        p_unp = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Unpriced QR Scarf"},
        )
        v_unp = catalog_services.create_variant(
            self.shop.id,
            p_unp.id,
            self.owner,
            {"size": "Free", "color": "Gold", "sku": "QR-UNP-GLD"},
        )
        catalog_services.activate_product(self.shop.id, p_unp.id, self.owner)
        res_unpriced = c_staff_a.get(url_a, {"qr": build_catalog_qr_payload(None, self.shop.id, p_unp.id, v_unp.id)})
        self.assertEqual(res_unpriced.status_code, status.HTTP_400_BAD_REQUEST)

        # Cross-shop QR payload is denied (403)
        other_owner = User.objects.create_user(email="pos_other_qr@r2.test", password="Password123!")
        other_org = Organization.objects.create(name="Other QR Retail")
        other_mem = OrganizationMembership.objects.create(
            organization=other_org, user=other_owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        other_shop = shop_services.create_shop(
            other_org.id, other_owner, {"name": "Foreign Shop", "code": "FGN"}, owner_membership_id=other_mem.id
        )
        other_prod = catalog_services.create_product(other_shop.id, other_owner, {"name": "Foreign Tunic"})
        foreign_qr = build_catalog_qr_payload(None, other_shop.id, other_prod.id)
        self.assertEqual(c_staff_a.get(url_a, {"qr": foreign_qr}).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(c_staff_a.get(url_a, {"search": foreign_qr}).status_code, status.HTTP_403_FORBIDDEN)


class POSConcurrencyTests(TransactionTestCase):
    """Real PostgreSQL concurrency tests for oversell prevention, duplicate checkout keys, and sequence allocation."""

    def setUp(self):
        self.owner = User.objects.create_user(email="conc_pos_owner@r1.test", password="Password123!")
        self.org = Organization.objects.create(name="Conc POS Group")
        self.mem = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.shop = shop_services.create_shop(
            self.org.id, self.owner, {"name": "Conc POS Shop", "code": "CPOS"}, owner_membership_id=self.mem.id
        )
        self.branch = shop_services.create_branch(self.shop.id, self.owner, {"name": "Main", "code": "MAIN"})
        shop_services.activate_shop(self.shop.id, self.owner)

        self.prod = catalog_services.create_product(
            self.shop.id, self.owner, {"name": "Linen Shirt", "base_price": "800.00"}
        )
        self.var_limited = catalog_services.create_variant(
            self.shop.id, self.prod.id, self.owner, {"size": "M", "color": "White", "sku": "LIN-WHT-M"}
        )
        self.var_seq = catalog_services.create_variant(
            self.shop.id, self.prod.id, self.owner, {"size": "L", "color": "Blue", "sku": "LIN-BLU-L"}
        )
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)

        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch.id,
            self.owner,
            {
                "idempotency_key": "conc-pos-seed",
                "receipt_type": MovementType.OPENING_STOCK,
                "items": [
                    {"variant_id": str(self.var_limited.id), "quantity": 1},
                    {"variant_id": str(self.var_seq.id), "quantity": 10},
                ],
            },
        )

    def test_concurrent_oversell_prevention_and_duplicate_idempotency(self):
        # 1. Duplicate Idempotency-Key on var_seq (qty=2): strictly 1 checkout executes
        def _checkout(variant_id, qty, key):
            connections.close_all()
            try:
                payload, _ = pos_services.atomic_checkout(
                    self.shop.id,
                    self.branch.id,
                    self.owner,
                    {
                        "items": [{"variant_id": str(variant_id), "quantity": qty}],
                        "payment": {"payment_method": POSPaymentMethod.CASH},
                    },
                    raw_header_key=key,
                )
                return ("ok", payload["sale"]["id"], payload["receipt"]["receipt_number"])
            except (DRFValidationError, inv_services.ConflictError):
                return ("rejected", None, None)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_checkout, self.var_seq.id, 2, "conc-dup-key")
            f2 = pool.submit(_checkout, self.var_seq.id, 2, "conc-dup-key")
            res1 = f1.result()
            res2 = f2.result()

        self.assertEqual((res1[0], res2[0]), ("ok", "ok"))
        self.assertEqual(res1[1], res2[1])
        self.assertEqual(BranchInventory.objects.get(branch=self.branch, variant=self.var_seq).on_hand, 8)
        self.assertEqual(POSSale.objects.count(), 1)

        # 2. Remaining var_limited is 1; two cashiers try to sell 1 simultaneously -> strictly 1 ok, 1 rejected
        with ThreadPoolExecutor(max_workers=2) as pool:
            c1 = pool.submit(_checkout, self.var_limited.id, 1, "conc-oversell-a")
            c2 = pool.submit(_checkout, self.var_limited.id, 1, "conc-oversell-b")
            outcomes = sorted([c1.result()[0], c2.result()[0]])

        self.assertEqual(outcomes, ["ok", "rejected"])
        inv_limited = BranchInventory.objects.get(branch=self.branch, variant=self.var_limited)
        self.assertEqual(inv_limited.on_hand, 0)
        self.assertEqual(POSSale.objects.filter(status=POSSaleStatus.COMPLETED).count(), 2)

        # 3. Four concurrent single-unit sales on var_seq allocate unique, gapless POS & RCP numbers
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_checkout, self.var_seq.id, 1, f"conc-seq-{i}") for i in range(4)]
            seq_results = [f.result() for f in futs]

        self.assertTrue(all(r[0] == "ok" for r in seq_results))
        self.assertEqual(BranchInventory.objects.get(branch=self.branch, variant=self.var_seq).on_hand, 4)
        all_sales = list(POSSale.objects.order_by("sale_number"))
        self.assertEqual(
            [s.sale_number for s in all_sales],
            ["POS-00001", "POS-00002", "POS-00003", "POS-00004", "POS-00005", "POS-00006"],
        )
        self.assertEqual(
            sorted(s.receipt_number for s in all_sales),
            ["RCP-00001", "RCP-00002", "RCP-00003", "RCP-00004", "RCP-00005", "RCP-00006"],
        )


class POSSerialTrackingTests(TransactionTestCase):
    """Phase 16D POS serial lookup, draft reservation/swap/release, checkout validation, and concurrency tests."""

    def setUp(self):
        import threading  # noqa: F401
        self.owner = User.objects.create_user(email="pos_ser_owner@r1.test", password="Password123!")
        self.staff_a = User.objects.create_user(email="pos_ser_staff_a@r1.test", password="Password123!")
        self.staff_b = User.objects.create_user(email="pos_ser_staff_b@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="pos_ser_out@r2.test", password="Password123!")

        self.org1 = Organization.objects.create(name="Kala Serial Retail")
        self.org2 = Organization.objects.create(name="Rival Serial Co")
        self.mem_owner = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.staff_a, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_staff_b = OrganizationMembership.objects.create(
            organization=self.org1, user=self.staff_b, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_out = OrganizationMembership.objects.create(
            organization=self.org2, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

        self.shop = shop_services.create_shop(
            self.org1.id, self.owner, {"name": "Kala Silk Studio", "code": "KSS"}, owner_membership_id=self.mem_owner.id
        )
        self.branch_a = shop_services.create_branch(self.shop.id, self.owner, {"name": "Main", "code": "MN"})
        self.branch_b = shop_services.create_branch(self.shop.id, self.owner, {"name": "Annex", "code": "AN"})
        shop_services.activate_shop(self.shop.id, self.owner)

        sm_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_a.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_a.id, BranchRole.BRANCH_STAFF)
        sm_b = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_b.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_b.id, self.owner, sm_b.id, BranchRole.BRANCH_STAFF)

        self.shop2 = shop_services.create_shop(
            self.org2.id, self.outsider, {"name": "Rival Shop", "code": "RVL"}, owner_membership_id=self.mem_out.id
        )
        self.branch_ext = shop_services.create_branch(self.shop2.id, self.outsider, {"name": "Ext", "code": "EX"})
        shop_services.activate_shop(self.shop2.id, self.outsider)

        self.prod_lux = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Banarasi Bridals", "base_price": "15000.00", "track_serial_numbers": True},
        )
        self.v_lux = catalog_services.create_variant(
            self.shop.id, self.prod_lux.id, self.owner, {"size": "OS", "color": "Crimson", "sku": "LUX-CRM"}
        )
        catalog_services.activate_product(self.shop.id, self.prod_lux.id, self.owner)

        self.prod_plain = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Plain Scarf", "base_price": "500.00", "track_serial_numbers": False},
        )
        self.v_plain = catalog_services.create_variant(
            self.shop.id, self.prod_plain.id, self.owner, {"size": "OS", "color": "White", "sku": "PLN-WHT"}
        )
        catalog_services.activate_product(self.shop.id, self.prod_plain.id, self.owner)

        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "receipt_type": MovementType.OPENING_STOCK,
                "items": [
                    {"variant_id": self.v_lux.id, "quantity": 3, "serial_numbers": ["SER-A1", "SER-A2", "SER-A3"]},
                    {"variant_id": self.v_plain.id, "quantity": 4},
                ],
            },
            raw_header_key="pos-ser-seed-a",
        )
        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_b.id,
            self.owner,
            {
                "receipt_type": MovementType.OPENING_STOCK,
                "items": [{"variant_id": self.v_lux.id, "quantity": 1, "serial_numbers": ["SER-B1"]}],
            },
            raw_header_key="pos-ser-seed-b",
        )

        ext_prod = catalog_services.create_product(
            self.shop2.id, self.outsider, {"name": "Ext Bridal", "base_price": "9999.00", "track_serial_numbers": True}
        )
        ext_var = catalog_services.create_variant(
            self.shop2.id, ext_prod.id, self.outsider, {"size": "OS", "color": "Blue", "sku": "EXT-BLU"}
        )
        catalog_services.activate_product(self.shop2.id, ext_prod.id, self.outsider)
        inv_services.record_stock_receipt(
            self.shop2.id,
            self.branch_ext.id,
            self.outsider,
            {"receipt_type": MovementType.OPENING_STOCK, "items": [{"variant_id": ext_var.id, "quantity": 1, "serial_numbers": ["SER-X1"]}]},
            raw_header_key="pos-ser-seed-ext",
        )

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user=user)
        return c

    def test_pos_serial_lookup_draft_reservation_swap_cancel_checkout_and_toggle_guard(self):
        from apps.catalog.models import ItemSerialNumber, SerialStatus
        from apps.pos.models import POSSaleItemSerial

        s1 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="SER-A1")
        s2 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="SER-A2")
        s3 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="SER-A3")
        sb1 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="SER-B1")
        sx1 = ItemSerialNumber.objects.get(shop=self.shop2, serial_number="SER-X1")

        c_a = self._client(self.staff_a)
        cat_url = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/catalog/"
        ser_url = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/serials/"

        # 1. Branch serials list returns paginated IN_STOCK serials scoped strictly to Branch A
        s_res = c_a.get(ser_url, {"variant_id": str(self.v_lux.id), "status": "IN_STOCK"})
        self.assertEqual(s_res.status_code, status.HTTP_200_OK)
        self.assertEqual(s_res.data["count"], 3)
        self.assertEqual([r["serial_number"] for r in s_res.data["results"]], ["SER-A1", "SER-A2", "SER-A3"])

        # Cross-tenant serial endpoint blocked (403)
        self.assertEqual(
            c_a.get(f"/api/v1/shops/{self.shop2.id}/pos/branches/{self.branch_ext.id}/serials/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # 2. QR & text lookup on catalog returns matched_serial
        qr_s1 = build_catalog_qr_payload(None, self.shop.id, self.prod_lux.id, self.v_lux.id, s1.id)
        cat_qr = c_a.get(cat_url, {"qr": qr_s1})
        self.assertEqual(cat_qr.status_code, status.HTTP_200_OK)
        self.assertEqual(cat_qr.data["results"][0]["matched_serial"]["serial_number"], "SER-A1")

        # Wrong branch serial QR rejected
        qr_sb1 = build_catalog_qr_payload(None, self.shop.id, self.prod_lux.id, self.v_lux.id, sb1.id)
        self.assertEqual(c_a.get(cat_url, {"qr": qr_sb1}).status_code, status.HTTP_400_BAD_REQUEST)
        # External shop serial QR rejected (cross-tenant PermissionDenied -> 403)
        qr_sx1 = build_catalog_qr_payload(None, self.shop2.id, sx1.product_id, sx1.variant_id, sx1.id)
        self.assertEqual(c_a.get(cat_url, {"qr": qr_sx1}).status_code, status.HTTP_403_FORBIDDEN)

        # 3. Draft POS sale requires serial_ids for serialized product and reserves exact units
        sales_url = f"/api/v1/shops/{self.shop.id}/pos/sales/"
        missing_ser = c_a.post(
            sales_url,
            {"branch_id": str(self.branch_a.id), "items": [{"variant_id": str(self.v_lux.id), "quantity": 1}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ser-draft-missing",
        )
        self.assertEqual(missing_ser.status_code, status.HTTP_400_BAD_REQUEST)

        d1_res = c_a.post(
            sales_url,
            {
                "branch_id": str(self.branch_a.id),
                "items": [
                    {"variant_id": str(self.v_lux.id), "quantity": 1, "serial_ids": [str(s1.id)]},
                    {"variant_id": str(self.v_plain.id), "quantity": 1},
                ],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ser-draft-1",
        )
        self.assertEqual(d1_res.status_code, status.HTTP_201_CREATED)
        d1_id = d1_res.data["id"]
        s1.refresh_from_db()
        self.assertEqual(s1.status, SerialStatus.RESERVED)
        inv_lux = BranchInventory.objects.get(branch=self.branch_a, variant=self.v_lux)
        self.assertEqual((inv_lux.on_hand, inv_lux.reserved, inv_lux.available), (3, 1, 2))

        # Cannot toggle unserialized product to track_serial_numbers=True while open DRAFT sale holds it
        self.assertEqual(
            self._client(self.owner)
            .patch(
                f"/api/v1/shops/{self.shop.id}/products/{self.prod_plain.id}/",
                {"track_serial_numbers": True},
                format="json",
            )
            .status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # 4. Patch draft swapping SER-A1 -> SER-A2 releases SER-A1 back to IN_STOCK & reserves SER-A2
        patch_res = c_a.patch(
            f"{sales_url}{d1_id}/",
            {"items": [{"variant_id": str(self.v_lux.id), "quantity": 1, "serial_ids": [str(s2.id)]}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ser-draft-patch",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        s1.refresh_from_db()
        s2.refresh_from_db()
        self.assertEqual(s1.status, SerialStatus.IN_STOCK)
        self.assertEqual(s2.status, SerialStatus.RESERVED)

        # Duplicate sale prevention: another draft cannot claim RESERVED SER-A2
        dup_res = c_a.post(
            sales_url,
            {
                "branch_id": str(self.branch_a.id),
                "items": [{"variant_id": str(self.v_lux.id), "quantity": 1, "serial_ids": [str(s2.id)]}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ser-draft-dup",
        )
        self.assertEqual(dup_res.status_code, status.HTTP_400_BAD_REQUEST)

        # 5. Pay & complete draft transitions SER-A2 -> SOLD and includes serials in receipt
        pay_res = c_a.post(
            f"{sales_url}{d1_id}/payments/",
            {"payment_method": "CASH", "amount": "15000.00", "tendered_amount": "15000.00", "confirmed_received": True},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ser-pay-1",
        )
        self.assertEqual(pay_res.status_code, status.HTTP_201_CREATED)
        comp_res = c_a.post(f"{sales_url}{d1_id}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="ser-comp-1")
        self.assertEqual(comp_res.status_code, status.HTTP_200_OK)
        s2.refresh_from_db()
        self.assertEqual(s2.status, SerialStatus.SOLD)
        inv_lux.refresh_from_db()
        self.assertEqual((inv_lux.on_hand, inv_lux.reserved), (2, 0))

        rcp_res = c_a.get(f"{sales_url}{d1_id}/receipt/")
        self.assertEqual(rcp_res.status_code, status.HTTP_200_OK)
        self.assertEqual(rcp_res.data["items"][0]["serial_numbers"], ["SER-A2"])

        # Fast checkout attempting already-SOLD SER-A2 must fail
        chk_url = f"/api/v1/shops/{self.shop.id}/pos/branches/{self.branch_a.id}/checkout/"
        sold_again = c_a.post(
            chk_url,
            {
                "items": [{"variant_id": str(self.v_lux.id), "quantity": 1, "serial_ids": [str(s2.id)]}],
                "payment": {"payment_method": "CASH", "amount": "15000.00", "tendered_amount": "15000.00"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ser-sold-again",
        )
        self.assertEqual(sold_again.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(POSSaleItemSerial.objects.filter(serial_item=s2).count(), 1)

        # 6. Draft with SER-A3 cancelled releases SER-A3 back to IN_STOCK
        d2_res = c_a.post(
            sales_url,
            {"branch_id": str(self.branch_a.id), "items": [{"variant_id": str(self.v_lux.id), "quantity": 1, "serial_ids": [str(s3.id)]}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ser-draft-2",
        )
        self.assertEqual(d2_res.status_code, status.HTTP_201_CREATED)
        s3.refresh_from_db()
        self.assertEqual(s3.status, SerialStatus.RESERVED)
        can_res = c_a.post(
            f"{sales_url}{d2_res.data['id']}/cancel/",
            {"reason": "Customer changed mind"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ser-cancel-2",
        )
        self.assertEqual(can_res.status_code, status.HTTP_200_OK)
        s3.refresh_from_db()
        self.assertEqual(s3.status, SerialStatus.IN_STOCK)
        inv_lux.refresh_from_db()
        self.assertEqual((inv_lux.on_hand, inv_lux.reserved), (2, 0))

    def test_pos_concurrent_same_serial_checkout_race(self):
        import threading
        from apps.catalog.models import ItemSerialNumber, SerialStatus
        from apps.inventory.services import ConflictError
        from apps.pos.models import POSSaleItemSerial

        s1 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="SER-A1")
        barrier = threading.Barrier(2)

        def _checkout(worker_key, actor):
            connections.close_all()
            try:
                barrier.wait(timeout=5)
                _, code = pos_services.atomic_checkout(
                    self.shop.id,
                    self.branch_a.id,
                    actor,
                    {
                        "items": [{"variant_id": str(self.v_lux.id), "quantity": 1, "serial_ids": [str(s1.id)]}],
                        "payment": {
                            "payment_method": POSPaymentMethod.CASH,
                            "amount": Decimal("15000.00"),
                            "tendered_amount": Decimal("15000.00"),
                            "confirmed_received": True,
                        },
                    },
                    raw_header_key=worker_key,
                )
                return f"ok-{code}"
            except (DRFValidationError, ConflictError):
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_checkout, "race-ser-1", self.owner)
            f2 = pool.submit(_checkout, "race-ser-2", self.staff_a)
            outcomes = sorted([f1.result(), f2.result()])

        self.assertEqual(outcomes, ["ok-201", "rejected"])
        s1.refresh_from_db()
        self.assertEqual(s1.status, SerialStatus.SOLD)
        self.assertEqual(POSSaleItemSerial.objects.filter(serial_item=s1).count(), 1)
        inv_lux = BranchInventory.objects.get(branch=self.branch_a, variant=self.v_lux)
        self.assertEqual((inv_lux.on_hand, inv_lux.reserved), (2, 0))

