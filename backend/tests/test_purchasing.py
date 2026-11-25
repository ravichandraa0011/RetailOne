from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import uuid
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, connections, transaction
from django.test import TransactionTestCase
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.inventory import services as inv_services
from apps.inventory.models import (
    BranchInventory,
    InventoryOperation,
    MovementType,
    ReasonCode,
    StockMovement,
)
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.purchasing import services as pur_services
from apps.purchasing.models import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    PurchaseReceipt,
    PurchasingOperation,
    PurchasingOperationType,
    Supplier,
    SupplierStatus,
)
from apps.shops import services as shop_services
from apps.shops.models import (
    BranchAccessScope,
    BranchRole,
    BranchStatus,
    ShopRole,
)

User = get_user_model()


class PurchasingFunctionalAndSecurityTests(APITestCase):
    """Phase 7A tests: Suppliers, PO lifecycle, partial/damaged receiving, idempotency, RBAC, and rollback."""

    def setUp(self):
        self.owner1 = User.objects.create_user(email="pur_owner1@r1.test", password="Password123!")
        self.admin_nosm = User.objects.create_user(email="pur_admin_nosm@r1.test", password="Password123!")
        self.mgr_all = User.objects.create_user(email="pur_mgr_all@r1.test", password="Password123!")
        self.bm_a = User.objects.create_user(email="pur_bm_a@r1.test", password="Password123!")
        self.bm_b = User.objects.create_user(email="pur_bm_b@r1.test", password="Password123!")
        self.staff = User.objects.create_user(email="pur_staff@r1.test", password="Password123!")
        self.viewer = User.objects.create_user(email="pur_viewer@r1.test", password="Password123!")
        self.orgmgr_nosm = User.objects.create_user(email="pur_orgmgr_nosm@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="pur_outsider@r2.test", password="Password123!")

        self.org1 = Organization.objects.create(name="Vastra Retail Group")
        self.org2 = Organization.objects.create(name="Rival Garments Ltd")

        self.mem_owner1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner1, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_admin_nosm = OrganizationMembership.objects.create(
            organization=self.org1, user=self.admin_nosm, role=OrganizationRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.mem_mgr_all = OrganizationMembership.objects.create(
            organization=self.org1, user=self.mgr_all, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_bm_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.bm_a, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_bm_b = OrganizationMembership.objects.create(
            organization=self.org1, user=self.bm_b, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff = OrganizationMembership.objects.create(
            organization=self.org1, user=self.staff, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_viewer = OrganizationMembership.objects.create(
            organization=self.org1, user=self.viewer, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )
        self.mem_orgmgr_nosm = OrganizationMembership.objects.create(
            organization=self.org1, user=self.orgmgr_nosm, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_outsider = OrganizationMembership.objects.create(
            organization=self.org2, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

        self.shop1 = shop_services.create_shop(
            self.org1.id, self.owner1, {"name": "Vastra Flagship", "code": "VFL"}, owner_membership_id=self.mem_owner1.id
        )
        self.branch_a = shop_services.create_branch(self.shop1.id, self.owner1, {"name": "Branch A", "code": "BRA"})
        self.branch_b = shop_services.create_branch(self.shop1.id, self.owner1, {"name": "Branch B", "code": "BRB"})
        shop_services.activate_shop(self.shop1.id, self.owner1)

        shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_mgr_all.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ALL_BRANCHES
        )
        sm_a = shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_bm_a.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        sm_b = shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_bm_b.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop1.id, self.branch_a.id, self.owner1, sm_a.id, BranchRole.BRANCH_MANAGER)
        shop_services.assign_branch_staff(self.shop1.id, self.branch_b.id, self.owner1, sm_b.id, BranchRole.BRANCH_MANAGER)
        shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_staff.id, ShopRole.SHOP_STAFF, scope=BranchAccessScope.ALL_BRANCHES
        )
        shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_viewer.id, ShopRole.SHOP_VIEWER, scope=BranchAccessScope.ALL_BRANCHES
        )

        self.prod1 = catalog_services.create_product(
            self.shop1.id, self.owner1, {"name": "Linen Kurta", "base_price": "1999.00"}
        )
        catalog_services.activate_product(self.shop1.id, self.prod1.id, self.owner1)
        self.var1 = catalog_services.create_variant(
            self.shop1.id, self.prod1.id, self.owner1, {"size": "M", "color": "Ivory", "sku": "KRT-IVR-M"}
        )
        self.var2 = catalog_services.create_variant(
            self.shop1.id, self.prod1.id, self.owner1, {"size": "L", "color": "Ivory", "sku": "KRT-IVR-L"}
        )

        # Cross-tenant shop2
        self.shop2 = shop_services.create_shop(
            self.org2.id, self.outsider, {"name": "Rival Hub", "code": "RVL"}, owner_membership_id=self.mem_outsider.id
        )
        self.branch_ext = shop_services.create_branch(self.shop2.id, self.outsider, {"name": "Ext Branch", "code": "EXT"})
        shop_services.activate_shop(self.shop2.id, self.outsider)
        self.prod_ext = catalog_services.create_product(self.shop2.id, self.outsider, {"name": "Rival Jacket"})
        catalog_services.activate_product(self.shop2.id, self.prod_ext.id, self.outsider)
        self.var_ext = catalog_services.create_variant(
            self.shop2.id, self.prod_ext.id, self.outsider, {"size": "M", "color": "Black", "sku": "RVL-BLK-M"}
        )

    def _client(self, user, org=None, shop=None):
        client = APIClient()
        client.force_authenticate(user=user)
        if org:
            client.credentials(
                **({"HTTP_X_ORGANIZATION_ID": str(org.id)} | ({"HTTP_X_SHOP_ID": str(shop.id)} if shop else {}))
            )
        return client

    def test_supplier_crud_permissions_isolation_mapping_and_deactivation(self):
        c_admin = self._client(self.admin_nosm, self.org1, self.shop1)
        c_bm_a = self._client(self.bm_a, self.org1, self.shop1)
        c_staff = self._client(self.staff, self.org1, self.shop1)
        c_outsider = self._client(self.outsider, self.org2, self.shop2)

        # Org Admin without ShopMembership can create supplier
        s1 = c_admin.post(
            f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/",
            {
                "name": "Surat Textile Mills",
                "contact_person": "Asha Mehta",
                "email": "asha@surat.test",
                "phone": "+919900011223",
                "city": "Surat",
                "payment_terms": "Net 30",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="sup-create-1",
        )
        self.assertEqual(s1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(s1.data["purchase_orders_count"], 0)
        sup_id = s1.data["id"]

        # Update supplier preserves purchase_orders_count field consistently with GET
        s1_upd = c_admin.patch(
            f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/{sup_id}/",
            {"city": "Ahmedabad"},
            format="json",
        )
        self.assertEqual(s1_upd.status_code, status.HTTP_200_OK)
        self.assertEqual(s1_upd.data["purchase_orders_count"], 0)

        # Case-insensitive unique supplier name enforced per shop
        dup_ci = c_admin.post(
            f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/",
            {"name": "surat textile mills"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="sup-create-dup-ci",
        )
        self.assertEqual(dup_ci.status_code, status.HTTP_400_BAD_REQUEST)

        # Non-shop-wide roles denied supplier writes; read permitted for active shop members
        for blocked in (c_bm_a, c_staff):
            self.assertEqual(
                blocked.post(
                    f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/",
                    {"name": "Blocked Vendor"},
                    format="json",
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                blocked.get(f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/").status_code,
                status.HTTP_200_OK,
            )

        # Cross-tenant isolation & Org MANAGER without ShopMembership denied
        self.assertEqual(
            c_outsider.get(f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        c_orgmgr = self._client(self.orgmgr_nosm, self.org1, self.shop1)
        self.assertEqual(
            c_orgmgr.get(f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Supplier-product mapping rejects cross-shop variant and persists Decimal cost
        self.assertEqual(
            c_admin.post(
                f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/{sup_id}/products/",
                {"variant_id": str(self.var_ext.id), "last_cost_price": "450.50"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        sp_res = c_admin.post(
            f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/{sup_id}/products/",
            {"variant_id": str(self.var1.id), "supplier_sku": "STM-KRT-M", "last_cost_price": "512.75", "min_order_quantity": 5},
            format="json",
        )
        self.assertEqual(sp_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(sp_res.data["last_cost_price"], "512.75")

        # Create a PO linked to s1, then deactivate supplier -> blocks new POs, preserves old PO, PROTECT prevents delete
        po_res = c_admin.post(
            f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/",
            {
                "supplier_id": sup_id,
                "destination_branch_id": str(self.branch_a.id),
                "items": [{"variant_id": str(self.var1.id), "ordered_quantity": 5, "unit_cost": "500.00"}],
            },
            format="json",
        )
        self.assertEqual(po_res.status_code, status.HTTP_201_CREATED)

        deact = c_admin.post(f"/api/v1/shops/{self.shop1.id}/purchasing/suppliers/{sup_id}/deactivate/", {}, format="json")
        self.assertEqual(deact.status_code, status.HTTP_200_OK)
        self.assertEqual(deact.data["status"], SupplierStatus.INACTIVE)
        self.assertEqual(deact.data["purchase_orders_count"], 1)

        self.assertEqual(
            c_admin.post(
                f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/",
                {
                    "supplier_id": sup_id,
                    "destination_branch_id": str(self.branch_a.id),
                    "items": [{"variant_id": str(self.var1.id), "ordered_quantity": 2, "unit_cost": "500.00"}],
                },
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        # Historical PO still accessible
        self.assertEqual(
            c_admin.get(f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_res.data['id']}/").status_code,
            status.HTTP_200_OK,
        )
        # Hard deletion blocked by PROTECT
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Supplier.objects.get(pk=sup_id).delete()

    def test_po_lifecycle_decimal_totals_edit_immutability_and_no_stock_before_receive(self):
        c_owner = self._client(self.owner1, self.org1, self.shop1)
        c_bm_a = self._client(self.bm_a, self.org1, self.shop1)
        c_bm_b = self._client(self.bm_b, self.org1, self.shop1)

        sup, _ = pur_services.create_supplier(self.shop1.id, self.owner1, {"name": "Jaipur Weavers"})

        # Cross-shop destination branch and cross-shop variant rejected
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/",
                {
                    "supplier_id": sup["id"],
                    "destination_branch_id": str(self.branch_ext.id),
                    "items": [{"variant_id": str(self.var1.id), "ordered_quantity": 4, "unit_cost": "100.00"}],
                },
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/",
                {
                    "supplier_id": sup["id"],
                    "destination_branch_id": str(self.branch_a.id),
                    "items": [{"variant_id": str(self.var_ext.id), "ordered_quantity": 4, "unit_cost": "100.00"}],
                },
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Branch Manager A creates PO for Branch A; BM B denied touching Branch A
        self.assertEqual(
            c_bm_b.post(
                f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/",
                {
                    "supplier_id": sup["id"],
                    "destination_branch_id": str(self.branch_a.id),
                    "items": [{"variant_id": str(self.var1.id), "ordered_quantity": 3, "unit_cost": "123.45"}],
                },
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        po_res = c_bm_a.post(
            f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/",
            {
                "supplier_id": sup["id"],
                "destination_branch_id": str(self.branch_a.id),
                "subtotal_amount": "1.00",  # Untrusted client field ignored; server recalculates!
                "total_amount": "1.00",
                "items": [
                    {"variant_id": str(self.var1.id), "ordered_quantity": 3, "unit_cost": "123.45", "tax_amount": "18.50"},
                    {"variant_id": str(self.var2.id), "ordered_quantity": 2, "unit_cost": "200.10", "tax_amount": "0.00"},
                ],
            },
            format="json",
        )
        self.assertEqual(po_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(po_res.data["subtotal_amount"], "770.55")  # 3*123.45 + 2*200.10 = 370.35 + 400.20
        self.assertEqual(po_res.data["tax_amount"], "18.50")
        self.assertEqual(po_res.data["total_amount"], "789.05")
        self.assertTrue(po_res.data["tax_configured"])
        self.assertIn("Automated statutory GST", po_res.data["tax_disclaimer"])
        po_id = po_res.data["id"]

        # Edit DRAFT PO works
        edit_res = c_bm_a.patch(
            f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/",
            {
                "notes": "Updated draft note",
                "items": [
                    {"variant_id": str(self.var1.id), "ordered_quantity": 10, "unit_cost": "100.00", "tax_amount": "0.00"}
                ],
            },
            format="json",
        )
        self.assertEqual(edit_res.status_code, status.HTTP_200_OK)
        self.assertEqual(edit_res.data["total_amount"], "1000.00")

        # BM A submits PO; BM A CANNOT approve PO (403); Shop Owner approves PO
        sub_res = c_bm_a.post(f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/submit/", {}, format="json")
        self.assertEqual(sub_res.status_code, status.HTTP_200_OK)
        self.assertEqual(sub_res.data["status"], PurchaseOrderStatus.SUBMITTED)

        self.assertEqual(
            c_bm_a.post(f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/approve/", {}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Cannot edit submitted or approved PO
        self.assertEqual(
            c_owner.patch(
                f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/",
                {"notes": "Silent edit"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        app_res = c_owner.post(f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/approve/", {}, format="json")
        self.assertEqual(app_res.status_code, status.HTTP_200_OK)
        self.assertEqual(app_res.data["status"], PurchaseOrderStatus.APPROVED)

        # Still ZERO inventory and ZERO stock movements before receiving
        self.assertEqual(BranchInventory.objects.filter(shop=self.shop1).count(), 0)
        self.assertEqual(StockMovement.objects.filter(shop=self.shop1).count(), 0)

        # Pre-receipt cancel on another PO works; post-receipt cancel fails
        po2, _ = pur_services.create_purchase_order(
            self.shop1.id,
            self.owner1,
            {
                "supplier_id": sup["id"],
                "destination_branch_id": self.branch_a.id,
                "items": [{"variant_id": str(self.var1.id), "ordered_quantity": 2, "unit_cost": "50.00"}],
            },
        )
        can_res = c_bm_a.post(
            f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po2['id']}/cancel/",
            {"reason": "Duplicate"},
            format="json",
        )
        self.assertEqual(can_res.status_code, status.HTTP_200_OK)
        self.assertEqual(can_res.data["status"], PurchaseOrderStatus.CANCELLED)

    def test_partial_damaged_zero_accepted_receiving_idempotency_rbac_and_rollback(self):
        c_owner = self._client(self.owner1, self.org1, self.shop1)
        c_bm_a = self._client(self.bm_a, self.org1, self.shop1)
        c_bm_b = self._client(self.bm_b, self.org1, self.shop1)
        c_staff = self._client(self.staff, self.org1, self.shop1)

        sup, _ = pur_services.create_supplier(self.shop1.id, self.owner1, {"name": "Ludhiana Knits"})
        po, _ = pur_services.create_purchase_order(
            self.shop1.id,
            self.owner1,
            {
                "supplier_id": sup["id"],
                "destination_branch_id": self.branch_a.id,
                "items": [
                    {"variant_id": str(self.var1.id), "ordered_quantity": 10, "unit_cost": "250.00"},
                    {"variant_id": str(self.var2.id), "ordered_quantity": 5, "unit_cost": "250.00"},
                ],
            },
        )
        po_id = po["id"]
        po_item_v1 = next(x["id"] for x in po["items"] if x["variant"] == str(self.var1.id))
        po_item_v2 = next(x["id"] for x in po["items"] if x["variant"] == str(self.var2.id))
        rec_url = f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/receive/"

        # Receiving DRAFT PO blocked (409 Conflict)
        self.assertEqual(
            c_bm_a.post(
                rec_url,
                {"items": [{"purchase_order_item_id": po_item_v1, "accepted_quantity": 1}]},
                format="json",
                HTTP_IDEMPOTENCY_KEY="pre-approve-rec",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        pur_services.approve_purchase_order(self.shop1.id, po_id, self.owner1)

        # Mandatory idempotency key checks (missing / blank / whitespace / control char)
        for bad_headers in ({}, {"HTTP_IDEMPOTENCY_KEY": "   "}, {"HTTP_IDEMPOTENCY_KEY": "bad\nkey"}):
            self.assertEqual(
                c_bm_a.post(
                    rec_url,
                    {"items": [{"purchase_order_item_id": po_item_v1, "accepted_quantity": 2}]},
                    format="json",
                    **bad_headers,
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )

        # DB non-blank check constraint & immutability on PurchasingOperation
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PurchasingOperation.objects.create(
                    shop=self.shop1,
                    operation_type=PurchasingOperationType.PO_RECEIVE,
                    idempotency_key="   ",
                    request_hash="x",
                    actor=self.owner1,
                )

        # Receipt #1: Partial delivery (v1: 4 accepted, 2 damaged, 1 rejected)
        rec1_payload = {
            "supplier_invoice_number": "LDK-901",
            "items": [
                {
                    "purchase_order_item_id": po_item_v1,
                    "accepted_quantity": 4,
                    "damaged_quantity": 2,
                    "rejected_quantity": 1,
                    "discrepancy_reason": "2 torn, 1 wrong color",
                }
            ],
        }
        r1 = c_bm_a.post(rec_url, rec1_payload, format="json", HTTP_IDEMPOTENCY_KEY="grn-key-1")
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r1.data["po_status"], PurchaseOrderStatus.PARTIALLY_RECEIVED)
        self.assertIsNotNone(r1.data["inventory_operation"])

        # Only accepted units (4) entered BranchInventory via Phase 6 StockMovement (not damaged/rejected!)
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 4)
        mv = StockMovement.objects.get(shop=self.shop1, reference_id=uuid.UUID(r1.data["id"]))
        self.assertEqual(mv.movement_type, MovementType.PURCHASE_RECEIPT)
        self.assertEqual(mv.reason_code, ReasonCode.SUPPLIER_RECEIPT)
        self.assertEqual(mv.reference_type, "PURCHASE_RECEIPT")
        self.assertEqual(mv.quantity_delta, 4)

        # Receipt #1 replay -> same receipt, stock stays 4
        r1_replay = c_bm_a.post(rec_url, rec1_payload, format="json", HTTP_IDEMPOTENCY_KEY="grn-key-1")
        self.assertEqual(r1_replay.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r1_replay.data["id"], r1.data["id"])
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 4)

        # Same key + different payload -> 409 Conflict
        r1_conflict = c_bm_a.post(
            rec_url,
            {"items": [{"purchase_order_item_id": po_item_v1, "accepted_quantity": 1}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="grn-key-1",
        )
        self.assertEqual(r1_conflict.status_code, status.HTTP_409_CONFLICT)

        # Unauthorized users (BM of branch B and STAFF) CANNOT replay cached key -> 403
        for unauth_client in (c_bm_b, c_staff):
            self.assertEqual(
                unauth_client.post(rec_url, rec1_payload, format="json", HTTP_IDEMPOTENCY_KEY="grn-key-1").status_code,
                status.HTTP_403_FORBIDDEN,
            )

        # Cannot cancel PO once any receipt exists (409)
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/cancel/",
                {"reason": "Too late"},
                format="json",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Receipt #2: Zero-accepted (100% damaged) delivery succeeds cleanly without creating 0-delta StockMovement
        mov_before_zero = StockMovement.objects.filter(shop=self.shop1).count()
        r2 = c_bm_a.post(
            rec_url,
            {
                "supplier_invoice_number": "LDK-902",
                "items": [
                    {
                        "purchase_order_item_id": po_item_v2,
                        "accepted_quantity": 0,
                        "damaged_quantity": 2,
                        "rejected_quantity": 0,
                        "discrepancy_reason": "Wet cartons",
                    }
                ],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="grn-key-zero-acc",
        )
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(r2.data["inventory_operation"])
        self.assertEqual(StockMovement.objects.filter(shop=self.shop1).count(), mov_before_zero)

        # Over-receiving prevented (v1 remaining = 10 - 4 - 2 = 4; requesting 5 -> 400)
        self.assertEqual(
            c_bm_a.post(
                rec_url,
                {"items": [{"purchase_order_item_id": po_item_v1, "accepted_quantity": 5}]},
                format="json",
                HTTP_IDEMPOTENCY_KEY="grn-over-rec",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Atomic rollback when inventory service rejects archived variant
        catalog_services.archive_product(self.shop1.id, self.prod1.id, self.owner1)
        receipts_before = PurchaseReceipt.objects.filter(shop=self.shop1).count()
        ops_before = PurchasingOperation.objects.filter(shop=self.shop1).count()
        fail_rec = c_bm_a.post(
            rec_url,
            {"items": [{"purchase_order_item_id": po_item_v1, "accepted_quantity": 2}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="grn-arch-rollback",
        )
        self.assertEqual(fail_rec.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(PurchaseReceipt.objects.filter(shop=self.shop1).count(), receipts_before)
        self.assertEqual(PurchasingOperation.objects.filter(shop=self.shop1).count(), ops_before)
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 4)

        # Reactivate product, receive remaining, and also verify close-short path on another PO
        catalog_services.activate_product(self.shop1.id, self.prod1.id, self.owner1)
        close_res = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/close-short/",
            {"reason": "Vendor discontinued remaining balance"},
            format="json",
        )
        self.assertEqual(close_res.status_code, status.HTTP_200_OK)
        self.assertEqual(close_res.data["status"], PurchaseOrderStatus.CLOSED_SHORT)

        # Immutable PurchaseReceipt guards & pagination check
        grn = PurchaseReceipt.objects.first()
        with self.assertRaises(DjangoValidationError):
            grn.delivery_notes = "Tampered"
            grn.save()
        with self.assertRaises(DjangoValidationError):
            grn.delete()

        grn_list = c_owner.get(f"/api/v1/shops/{self.shop1.id}/purchasing/receipts/?page_size=1")
        self.assertEqual(grn_list.status_code, status.HTTP_200_OK)
        self.assertEqual(grn_list.data["count"], 2)
        self.assertEqual(len(grn_list.data["results"]), 1)
        self.assertIsNotNone(grn_list.data["next"])

    def test_approved_po_cancel_authorization_before_idempotency_replay(self):
        c_owner = self._client(self.owner1, self.org1, self.shop1)
        c_bm_a = self._client(self.bm_a, self.org1, self.shop1)
        sup, _ = pur_services.create_supplier(self.shop1.id, self.owner1, {"name": "Delhi Apparels"})
        po, _ = pur_services.create_purchase_order(
            self.shop1.id,
            self.owner1,
            {
                "supplier_id": sup["id"],
                "destination_branch_id": self.branch_a.id,
                "items": [{"variant_id": str(self.var1.id), "ordered_quantity": 5, "unit_cost": "100.00"}],
            },
        )
        po_id = po["id"]
        pur_services.approve_purchase_order(self.shop1.id, po_id, self.owner1)
        cancel_url = f"/api/v1/shops/{self.shop1.id}/purchasing/purchase-orders/{po_id}/cancel/"
        cancel_payload = {"reason": "Vendor unable to dispatch"}

        # 0. Before cancellation, assigned BRANCH_MANAGER cannot cancel an APPROVED PO -> 403
        self.assertEqual(
            c_bm_a.post(cancel_url, cancel_payload, format="json", HTTP_IDEMPOTENCY_KEY="bm-pre-app-cancel").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # 1. Shop-Wide Manager cancels the approved PO
        res_ok = c_owner.post(cancel_url, cancel_payload, format="json", HTTP_IDEMPOTENCY_KEY="cancel-app-key-1")
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        self.assertEqual(res_ok.data["status"], PurchaseOrderStatus.CANCELLED)

        ops_count_after_cancel = PurchasingOperation.objects.filter(shop=self.shop1).count()

        # 2. Same authorized Shop-Wide Manager repeating key + payload replays original result
        res_replay = c_owner.post(cancel_url, cancel_payload, format="json", HTTP_IDEMPOTENCY_KEY="cancel-app-key-1")
        self.assertEqual(res_replay.status_code, status.HTTP_200_OK)
        self.assertEqual(res_replay.data["id"], po_id)
        self.assertEqual(PurchasingOperation.objects.filter(shop=self.shop1).count(), ops_count_after_cancel)

        # 3 & 4. Assigned BRANCH_MANAGER replaying that exact key receives 403 without mutating state
        res_bm_replay = c_bm_a.post(cancel_url, cancel_payload, format="json", HTTP_IDEMPOTENCY_KEY="cancel-app-key-1")
        self.assertEqual(res_bm_replay.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(PurchaseOrder.objects.get(pk=po_id).status, PurchaseOrderStatus.CANCELLED)
        self.assertEqual(PurchaseReceipt.objects.filter(purchase_order_id=po_id).count(), 0)
        self.assertEqual(BranchInventory.objects.filter(shop=self.shop1).count(), 0)
        self.assertEqual(PurchasingOperation.objects.filter(shop=self.shop1).count(), ops_count_after_cancel)

        # 5. Shop-Wide Manager repeating same key with different payload returns 409 Conflict
        res_conflict = c_owner.post(
            cancel_url,
            {"reason": "Different reason"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="cancel-app-key-1",
        )
        self.assertEqual(res_conflict.status_code, status.HTTP_409_CONFLICT)


class PurchasingConcurrencyTests(TransactionTestCase):
    """Real PostgreSQL concurrency tests for PO receiving races and duplicate idempotency keys."""

    def setUp(self):
        self.owner = User.objects.create_user(email="conc_pur_owner@r1.test", password="Password123!")
        self.org = Organization.objects.create(name="Conc Apparel Pvt")
        self.mem = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.shop = shop_services.create_shop(
            self.org.id, self.owner, {"name": "Conc Purchasing", "code": "CPUR"}, owner_membership_id=self.mem.id
        )
        self.b1 = shop_services.create_branch(self.shop.id, self.owner, {"name": "Main", "code": "MAIN"})
        shop_services.activate_shop(self.shop.id, self.owner)
        self.prod = catalog_services.create_product(self.shop.id, self.owner, {"name": "Denim Jacket"})
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)
        self.var = catalog_services.create_variant(
            self.shop.id, self.prod.id, self.owner, {"size": "M", "color": "Indigo", "sku": "DNM-IND-M"}
        )
        self.sup, _ = pur_services.create_supplier(self.shop.id, self.owner, {"name": "Denim Supplier"})
        self.po, _ = pur_services.create_purchase_order(
            self.shop.id,
            self.owner,
            {
                "supplier_id": self.sup["id"],
                "destination_branch_id": self.b1.id,
                "items": [{"variant_id": str(self.var.id), "ordered_quantity": 10, "unit_cost": "500.00"}],
            },
        )
        pur_services.approve_purchase_order(self.shop.id, self.po["id"], self.owner)
        self.po_item_id = self.po["items"][0]["id"]

    def test_concurrent_po_receive_remaining_and_duplicate_idempotency(self):
        # 1. Two threads try to receive the same 4 units with the SAME idempotency key -> executes strictly once
        def _recv(qty, key):
            connections.close_all()
            try:
                res, _ = pur_services.receive_purchase_order(
                    self.shop.id,
                    self.po["id"],
                    self.owner,
                    {"items": [{"purchase_order_item_id": self.po_item_id, "accepted_quantity": qty}]},
                    raw_header_key=key,
                )
                return ("ok", res["id"])
            except (DRFValidationError, inv_services.ConflictError):
                return ("rejected", None)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_recv, 4, "conc-grn-dup")
            f2 = pool.submit(_recv, 4, "conc-grn-dup")
            s1, id1 = f1.result()
            s2, id2 = f2.result()

        self.assertEqual((s1, s2), ("ok", "ok"))
        self.assertEqual(id1, id2)
        self.assertEqual(BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand, 4)
        self.assertEqual(PurchaseReceipt.objects.filter(purchase_order_id=self.po["id"]).count(), 1)

        # 2. Remaining is 6; two threads try to receive 6 simultaneously with DIFFERENT keys -> 1 succeeds, 1 rejected
        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(_recv, 6, "conc-rem-a")
            r2 = pool.submit(_recv, 6, "conc-rem-b")
            outcomes = sorted([r1.result()[0], r2.result()[0]])

        self.assertEqual(outcomes, ["ok", "rejected"])
        self.assertEqual(BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand, 10)
        self.assertEqual(PurchaseReceipt.objects.filter(purchase_order_id=self.po["id"]).count(), 2)
        po_db = PurchaseOrder.objects.get(pk=self.po["id"])
        self.assertEqual(po_db.status, PurchaseOrderStatus.RECEIVED)
        po_item_db = PurchaseOrderItem.objects.get(pk=self.po_item_id)
        self.assertEqual(po_item_db.remaining_quantity, 0)
