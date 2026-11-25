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
    BranchTransfer,
    InventoryOperation,
    MovementType,
    OperationType,
    ReasonCode,
    StockMovement,
    TransferStatus,
)
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.shops import services as shop_services
from apps.shops.models import (
    BranchAccessScope,
    BranchRole,
    BranchStatus,
    ShopRole,
    ShopStatus,
)

User = get_user_model()


class InventoryFunctionalAndSecurityTests(APITestCase):
    """Phase 6 functional, zero-stock, idempotency, ledger reversal, transfer recovery, and RBAC tests."""

    def setUp(self):
        self.owner1 = User.objects.create_user(email="inv_owner1@r1.test", password="Password123!")
        self.admin_no_shop_mem = User.objects.create_user(email="inv_admin_nosm@r1.test", password="Password123!")
        self.shop_mgr_all = User.objects.create_user(email="inv_mgr_all@r1.test", password="Password123!")
        self.branch_mgr_a = User.objects.create_user(email="inv_bm_a@r1.test", password="Password123!")
        self.branch_mgr_b = User.objects.create_user(email="inv_bm_b@r1.test", password="Password123!")
        self.shop_staff = User.objects.create_user(email="inv_staff@r1.test", password="Password123!")
        self.shop_viewer = User.objects.create_user(email="inv_viewer@r1.test", password="Password123!")
        self.org_mgr_no_shop = User.objects.create_user(email="inv_orgmgr_nosm@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="inv_outsider@r2.test", password="Password123!")

        self.org1 = Organization.objects.create(name="Tailored Threads Ltd")
        self.org2 = Organization.objects.create(name="Competitor Clothiers")

        self.mem_owner1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner1, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        # Active Org ADMIN with ZERO ShopMembership on shop1
        self.mem_admin_nosm = OrganizationMembership.objects.create(
            organization=self.org1, user=self.admin_no_shop_mem, role=OrganizationRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.mem_mgr_all = OrganizationMembership.objects.create(
            organization=self.org1, user=self.shop_mgr_all, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_bm_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.branch_mgr_a, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_bm_b = OrganizationMembership.objects.create(
            organization=self.org1, user=self.branch_mgr_b, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff = OrganizationMembership.objects.create(
            organization=self.org1, user=self.shop_staff, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_viewer = OrganizationMembership.objects.create(
            organization=self.org1, user=self.shop_viewer, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )
        # Non-admin Org MANAGER without any ShopMembership
        self.mem_org_mgr_no_shop = OrganizationMembership.objects.create(
            organization=self.org1, user=self.org_mgr_no_shop, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_outsider = OrganizationMembership.objects.create(
            organization=self.org2, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

        self.shop1 = shop_services.create_shop(
            self.org1.id, self.owner1, {"name": "Metro Apparel", "code": "MTR"}, owner_membership_id=self.mem_owner1.id
        )
        self.branch_a = shop_services.create_branch(self.shop1.id, self.owner1, {"name": "Branch Alpha", "code": "ALPH"})
        self.branch_b = shop_services.create_branch(self.shop1.id, self.owner1, {"name": "Branch Beta", "code": "BETA"})
        self.branch_c = shop_services.create_branch(self.shop1.id, self.owner1, {"name": "Branch Gamma", "code": "GAMM"})
        shop_services.activate_shop(self.shop1.id, self.owner1)

        shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_mgr_all.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ALL_BRANCHES
        )
        sm_bm_a = shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_bm_a.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        sm_bm_b = shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_bm_b.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop1.id, self.branch_a.id, self.owner1, sm_bm_a.id, BranchRole.BRANCH_MANAGER)
        shop_services.assign_branch_staff(self.shop1.id, self.branch_b.id, self.owner1, sm_bm_b.id, BranchRole.BRANCH_MANAGER)
        shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_staff.id, ShopRole.SHOP_STAFF, scope=BranchAccessScope.ALL_BRANCHES
        )
        shop_services.assign_shop_member(
            self.shop1.id, self.owner1, self.mem_viewer.id, ShopRole.SHOP_VIEWER, scope=BranchAccessScope.ALL_BRANCHES
        )

        # Catalog SKUs on shop1 (ACTIVE, DRAFT, plus an active variant never stocked)
        self.cat1 = catalog_services.create_category(self.shop1.id, self.owner1, {"name": "Shirts"})
        self.prod1 = catalog_services.create_product(
            self.shop1.id, self.owner1, {"name": "Oxford Classic", "category_id": self.cat1.id}
        )
        catalog_services.activate_product(self.shop1.id, self.prod1.id, self.owner1)
        self.var1 = catalog_services.create_variant(
            self.shop1.id, self.prod1.id, self.owner1, {"size": "M", "color": "Blue", "sku": "OXF-BLU-M"}
        )
        self.var2 = catalog_services.create_variant(
            self.shop1.id, self.prod1.id, self.owner1, {"size": "L", "color": "Blue", "sku": "OXF-BLU-L"}
        )
        self.var_zero = catalog_services.create_variant(
            self.shop1.id, self.prod1.id, self.owner1, {"size": "XL", "color": "White", "sku": "OXF-WHT-XL"}
        )

        # External Shop 2 for cross-tenant isolation
        self.shop2 = shop_services.create_shop(
            self.org2.id, self.outsider, {"name": "Ext Boutique", "code": "EXT"}, owner_membership_id=self.mem_outsider.id
        )
        self.branch_ext = shop_services.create_branch(self.shop2.id, self.outsider, {"name": "Ext Main", "code": "EXTM"})
        shop_services.activate_shop(self.shop2.id, self.outsider)
        self.prod_ext = catalog_services.create_product(self.shop2.id, self.outsider, {"name": "Ext Coat"})
        catalog_services.activate_product(self.shop2.id, self.prod_ext.id, self.outsider)
        self.var_ext = catalog_services.create_variant(
            self.shop2.id, self.prod_ext.id, self.outsider, {"size": "M", "color": "Black", "sku": "EXT-BLK-M"}
        )

    def _client(self, user, org=None, shop=None):
        client = APIClient()
        client.force_authenticate(user=user)
        if org:
            client.credentials(
                **({"HTTP_X_ORGANIZATION_ID": str(org.id)} | ({"HTTP_X_SHOP_ID": str(shop.id)} if shop else {}))
            )
        return client

    def test_lossless_decimal_canonicalization(self):
        self.assertEqual(inv_services.canonicalize_decimal(Decimal("0")), "0")
        self.assertEqual(inv_services.canonicalize_decimal(Decimal("-0.00")), "0")
        self.assertEqual(inv_services.canonicalize_decimal(Decimal("10.500")), "10.5")
        self.assertEqual(inv_services.canonicalize_decimal(Decimal("10.50")), "10.5")
        self.assertEqual(inv_services.canonicalize_decimal(Decimal("10.5")), "10.5")
        self.assertEqual(inv_services.canonicalize_decimal(Decimal("1E+3")), "1000")
        big = "123456789012345678901234567890.123456789012345"
        self.assertEqual(inv_services.canonicalize_decimal(Decimal(f"{big}00")), big)
        self.assertEqual(
            inv_services.canonicalize_decimal(Decimal("1E-40")),
            "0.0000000000000000000000000000000000000001",
        )
        for bad in ("NaN", "Infinity", "-Infinity"):
            with self.assertRaises(DRFValidationError):
                inv_services.canonicalize_decimal(bad)

    def test_zero_stock_variants_receipts_and_adjustments(self):
        c_owner = self._client(self.owner1, self.org1, self.shop1)

        # Before any stock row exists, zero-stock active variants appear with zero quantities
        sum_res = c_owner.get(f"/api/v1/shops/{self.shop1.id}/inventory/summary/")
        self.assertEqual(sum_res.status_code, status.HTTP_200_OK)
        self.assertEqual(sum_res.data["count"], 3)
        self.assertEqual(BranchInventory.objects.filter(shop=self.shop1).count(), 0)
        for row in sum_res.data["results"]:
            self.assertEqual((row["on_hand"], row["reserved"], row["available"], row["incoming"]), (0, 0, 0, 0))

        br_res = c_owner.get(f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/")
        self.assertEqual(br_res.status_code, status.HTTP_200_OK)
        self.assertEqual(br_res.data["count"], 3)

        # Malformed UUID query params return 400 (never 500)
        self.assertEqual(
            c_owner.get(f"/api/v1/shops/{self.shop1.id}/inventory/summary/?category=bad-uuid").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            c_owner.get(f"/api/v1/shops/{self.shop1.id}/inventory/summary/?branch=bad-uuid").status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Multi-item receipt creates 1 InventoryOperation + 2 StockMovements
        rec_res = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/receipts/",
            {
                "receipt_type": "PURCHASE_RECEIPT",
                "reference_code": "PO-101",
                "reason": "Spring delivery",
                "items": [
                    {"variant_id": str(self.var1.id), "quantity": 10},
                    {"variant_id": str(self.var2.id), "quantity": 4},
                ],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="rec-001",
        )
        self.assertEqual(rec_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(rec_res.data["movements"]), 2)
        self.assertEqual(InventoryOperation.objects.filter(shop=self.shop1).count(), 1)
        self.assertEqual(StockMovement.objects.filter(shop=self.shop1).count(), 2)

        # var_zero STILL appears as 0 in summary/branch/variant endpoints without DB row
        in_stock_only = c_owner.get(f"/api/v1/shops/{self.shop1.id}/inventory/summary/?in_stock_only=true")
        self.assertEqual(in_stock_only.data["count"], 2)

        var_zero_det = c_owner.get(f"/api/v1/shops/{self.shop1.id}/variants/{self.var_zero.id}/inventory/")
        self.assertEqual(var_zero_det.status_code, status.HTTP_200_OK)
        self.assertEqual(var_zero_det.data["totals"]["on_hand"], 0)

        # Negative stock prevented on DAMAGE > available
        bad_dmg = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/adjustments/",
            {
                "adjustment_type": "DAMAGE",
                "variant_id": str(self.var1.id),
                "quantity": 15,
                "reason": "Water damage",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="adj-fail-neg",
        )
        self.assertEqual(bad_dmg.status_code, status.HTTP_400_BAD_REQUEST)
        # Failed transaction left no InventoryOperation so same key succeeds after fixing qty
        ok_dmg = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/adjustments/",
            {
                "adjustment_type": "DAMAGE",
                "variant_id": str(self.var1.id),
                "quantity": 2,
                "reason": "Water damage",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="adj-fail-neg",
        )
        self.assertEqual(ok_dmg.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ok_dmg.data["movements"][0]["after_on_hand"], 8)

        # PHYSICAL_COUNT computes delta atomically; requires non-empty reason
        bad_pc = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/adjustments/",
            {"adjustment_type": "PHYSICAL_COUNT", "variant_id": str(self.var1.id), "counted_quantity": 6, "reason": "  "},
            format="json",
            HTTP_IDEMPOTENCY_KEY="adj-pc-noreason",
        )
        self.assertEqual(bad_pc.status_code, status.HTTP_400_BAD_REQUEST)

        ok_pc = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/adjustments/",
            {"adjustment_type": "PHYSICAL_COUNT", "variant_id": str(self.var1.id), "counted_quantity": 6, "reason": "Cycle count"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="adj-pc-1",
        )
        self.assertEqual(ok_pc.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ok_pc.data["movements"][0]["quantity_delta"], -2)

    def test_idempotency_validation_replay_conflict_and_db_constraint(self):
        c_owner = self._client(self.owner1, self.org1, self.shop1)
        url = f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/receipts/"
        payload = {
            "receipt_type": "PURCHASE_RECEIPT",
            "items": [
                {"variant_id": str(self.var2.id), "quantity": 3},
                {"variant_id": str(self.var1.id), "quantity": 5},
            ],
        }

        # Missing / blank / whitespace / control char / mismatched header+body rejected with 400
        self.assertEqual(c_owner.post(url, payload, format="json").status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            c_owner.post(url, {**payload, "idempotency_key": ""}, format="json").status_code, status.HTTP_400_BAD_REQUEST
        )
        self.assertEqual(
            c_owner.post(url, payload, format="json", HTTP_IDEMPOTENCY_KEY="   ").status_code, status.HTTP_400_BAD_REQUEST
        )
        self.assertEqual(
            c_owner.post(url, {**payload, "idempotency_key": "bad\nkey"}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            c_owner.post(url, {**payload, "idempotency_key": "k1"}, format="json", HTTP_IDEMPOTENCY_KEY="k2").status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # DB CheckConstraint rejects blank/space-only idempotency_key even bypassing services
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryOperation.objects.create(
                    shop=self.shop1,
                    operation_type=OperationType.RECEIPT,
                    idempotency_key="   ",
                    request_hash="abc",
                    actor=self.owner1,
                )

        # Same key + logically identical request (swapped item order!) replays 201 without duplicating stock
        r1 = c_owner.post(url, payload, format="json", HTTP_IDEMPOTENCY_KEY="idem-replay-1")
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)

        swapped_payload = {
            "receipt_type": "PURCHASE_RECEIPT",
            "items": [
                {"variant_id": str(self.var1.id), "quantity": 5},
                {"variant_id": str(self.var2.id), "quantity": 3},
            ],
        }
        r2 = c_owner.post(url, swapped_payload, format="json", HTTP_IDEMPOTENCY_KEY="idem-replay-1")
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r2.data["operation_id"], r1.data["operation_id"])
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 5)

        # Same key + different payload -> 409 Conflict
        diff_payload = {
            "receipt_type": "PURCHASE_RECEIPT",
            "items": [{"variant_id": str(self.var1.id), "quantity": 9}],
        }
        r3 = c_owner.post(url, diff_payload, format="json", HTTP_IDEMPOTENCY_KEY="idem-replay-1")
        self.assertEqual(r3.status_code, status.HTTP_409_CONFLICT)

    def test_transfer_lifecycle_idempotency_recovery_and_reversals(self):
        c_owner = self._client(self.owner1, self.org1, self.shop1)
        inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch_a.id,
            self.owner1,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var1.id, "quantity": 20}]},
            raw_header_key="seed-trf-1",
        )

        # Transfer creation idempotency: same key replays same transfer; same key diff payload returns 409
        t_payload = {
            "source_branch_id": str(self.branch_a.id),
            "destination_branch_id": str(self.branch_b.id),
            "notes": "Restock Beta",
            "items": [{"variant_id": str(self.var1.id), "quantity": 7}],
        }
        tc1 = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/inventory/transfers/",
            t_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="trf-create-1",
        )
        self.assertEqual(tc1.status_code, status.HTTP_201_CREATED)
        tc2 = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/inventory/transfers/",
            t_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="trf-create-1",
        )
        self.assertEqual(tc2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(tc2.data["id"], tc1.data["id"])
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/transfers/",
                {**t_payload, "notes": "Changed"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="trf-create-1",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )
        # Draft does NOT reduce source on_hand
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 20)

        t_id = tc1.data["id"]
        # Dispatch reduces source on_hand immediately and increases Beta incoming (not available!)
        disp = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/inventory/transfers/{t_id}/dispatch/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="trf-disp-1",
        )
        self.assertEqual(disp.status_code, status.HTTP_200_OK)
        self.assertEqual(disp.data["status"], TransferStatus.DISPATCHED)
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 13)

        beta_det = c_owner.get(f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_b.id}/inventory/")
        beta_v1 = next(x for x in beta_det.data["results"] if x["variant_id"] == str(self.var1.id))
        self.assertEqual((beta_v1["on_hand"], beta_v1["available"], beta_v1["incoming"]), (0, 0, 7))

        # Cannot dispatch again with different key (409) or cancel dispatched transfer (409)
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/transfers/{t_id}/dispatch/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="trf-disp-dup",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/transfers/{t_id}/cancel/",
                {"reason": "Too late"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="trf-cancel-bad",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Deactivate Beta while transfer is DISPATCHED -> standard receive blocked; redirect to Gamma succeeds!
        shop_services.update_branch(self.shop1.id, self.branch_b.id, self.owner1, {"status": BranchStatus.INACTIVE})
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/transfers/{t_id}/receive/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="trf-recv-inactive",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        redir = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/inventory/transfers/{t_id}/redirect/",
            {"target_branch_id": str(self.branch_c.id), "reason": "Beta closed for renovation"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="trf-redir-1",
        )
        self.assertEqual(redir.status_code, status.HTTP_200_OK)
        self.assertEqual(redir.data["status"], TransferStatus.RECEIVED)
        self.assertEqual(redir.data["destination_branch"], str(self.branch_b.id))
        self.assertEqual(redir.data["received_branch"], str(self.branch_c.id))
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_c, variant=self.var1).on_hand, 7)

        # Cannot double-receive after redirect
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/transfers/{t_id}/receive/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="trf-recv-after-redir",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Test return_dispatched_transfer recovery flow + reversal immutability
        shop_services.update_branch(self.shop1.id, self.branch_b.id, self.owner1, {"status": BranchStatus.ACTIVE})
        t2, _ = inv_services.create_transfer(
            self.shop1.id,
            self.owner1,
            {
                "source_branch_id": self.branch_a.id,
                "destination_branch_id": self.branch_b.id,
                "items": [{"variant_id": self.var1.id, "quantity": 5}],
            },
            raw_header_key="t2-c",
        )
        inv_services.dispatch_transfer(self.shop1.id, t2["id"], self.owner1, raw_header_key="t2-d")
        shop_services.update_branch(self.shop1.id, self.branch_b.id, self.owner1, {"status": BranchStatus.MAINTENANCE})
        ret = c_owner.post(
            f"/api/v1/shops/{self.shop1.id}/inventory/transfers/{t2['id']}/return/",
            {"reason": "Beta under maintenance"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="t2-ret",
        )
        self.assertEqual(ret.status_code, status.HTTP_200_OK)
        self.assertEqual(ret.data["status"], TransferStatus.RETURNED)
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 13)

        # Reversals: cannot reverse TRANSFER_OUT, cannot reverse twice (409), ledger immutable
        trf_mv = StockMovement.objects.filter(shop=self.shop1, movement_type=MovementType.TRANSFER_OUT).first()
        self.assertEqual(
            c_owner.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/movements/{trf_mv.id}/reverse/",
                {"reason": "Invalid"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="rev-trf-no",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        with self.assertRaises(DjangoValidationError):
            trf_mv.reason = "Tampered"
            trf_mv.save()
        with self.assertRaises(DjangoValidationError):
            trf_mv.delete()

        # Ledger pagination works cleanly (50 default, max 200)
        mov_res = c_owner.get(f"/api/v1/shops/{self.shop1.id}/inventory/movements/?page_size=2")
        self.assertEqual(mov_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mov_res.data["results"]), 2)
        self.assertIn("count", mov_res.data)

    def test_permissions_org_admin_without_shop_mem_branch_policies_and_reversals(self):
        # Org ADMIN with NO ShopMembership can access & operate across shop1 branches
        c_admin = self._client(self.admin_no_shop_mem, self.org1, self.shop1)
        admin_rec = c_admin.post(
            f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/receipts/",
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": str(self.var1.id), "quantity": 10}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="admin-rec-1",
        )
        self.assertEqual(admin_rec.status_code, status.HTTP_201_CREATED)
        rec_mv_id = admin_rec.data["movements"][0]["id"]

        # Org MANAGER with NO ShopMembership is denied (403)
        c_orgmgr = self._client(self.org_mgr_no_shop, self.org1, self.shop1)
        self.assertEqual(
            c_orgmgr.get(f"/api/v1/shops/{self.shop1.id}/inventory/summary/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # STAFF and VIEWER are strictly read-only
        for ro_user in (self.shop_staff, self.shop_viewer):
            rc = self._client(ro_user, self.org1, self.shop1)
            self.assertEqual(rc.get(f"/api/v1/shops/{self.shop1.id}/inventory/summary/").status_code, status.HTTP_200_OK)
            self.assertEqual(
                rc.post(
                    f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/receipts/",
                    {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": str(self.var1.id), "quantity": 1}]},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"ro-rec-{ro_user.id}",
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )

        # BRANCH_MANAGER A can adjust Branch A, cannot touch Branch B, cannot reverse PURCHASE_RECEIPT
        c_bm_a = self._client(self.branch_mgr_a, self.org1, self.shop1)
        self.assertEqual(
            c_bm_a.get(f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_b.id}/inventory/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            c_bm_a.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/movements/{rec_mv_id}/reverse/",
                {"reason": "BM cannot reverse supplier receipt"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="bm-rev-rec-denied",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        adj_a = c_bm_a.post(
            f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/adjustments/",
            {"adjustment_type": "LOSS", "variant_id": str(self.var1.id), "quantity": 2, "reason": "Missing tag"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="bm-adj-a",
        )
        self.assertEqual(adj_a.status_code, status.HTTP_201_CREATED)
        adj_mv_id = adj_a.data["movements"][0]["id"]

        # BM A CAN reverse their branch-local adjustment, then duplicate reversal with new key -> 409
        rev_a = c_bm_a.post(
            f"/api/v1/shops/{self.shop1.id}/inventory/movements/{adj_mv_id}/reverse/",
            {"reason": "Found under counter"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="bm-rev-a-1",
        )
        self.assertEqual(rev_a.status_code, status.HTTP_201_CREATED)
        self.assertEqual(rev_a.data["movements"][0]["movement_type"], MovementType.REVERSAL_IN)
        self.assertEqual(rev_a.data["movements"][0]["after_on_hand"], 10)
        self.assertEqual(
            c_bm_a.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/movements/{adj_mv_id}/reverse/",
                {"reason": "Duplicate attempt"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="bm-rev-a-dup",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Put Branch B in MAINTENANCE: BM B can record negative LOSS, but positive PHYSICAL_COUNT blocked (400)
        inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch_b.id,
            self.owner1,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var1.id, "quantity": 5}]},
            raw_header_key="seed-b",
        )
        shop_services.update_branch(self.shop1.id, self.branch_b.id, self.branch_mgr_b, {"status": BranchStatus.MAINTENANCE})
        c_bm_b = self._client(self.branch_mgr_b, self.org1, self.shop1)
        self.assertEqual(
            c_bm_b.post(
                f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_b.id}/inventory/adjustments/",
                {"adjustment_type": "PHYSICAL_COUNT", "variant_id": str(self.var1.id), "counted_quantity": 8, "reason": "Upward"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="bm-maint-up",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            c_bm_b.post(
                f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_b.id}/inventory/adjustments/",
                {"adjustment_type": "DAMAGE", "variant_id": str(self.var1.id), "quantity": 1, "reason": "Damaged in maint"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="bm-maint-down",
            ).status_code,
            status.HTTP_201_CREATED,
        )
        # Shop-wide Admin CAN reverse on MAINTENANCE/INACTIVE branch; BM cannot
        maint_dmg_mv = StockMovement.objects.filter(branch=self.branch_b, movement_type=MovementType.ADJUSTMENT_OUT).first()
        self.assertEqual(
            c_bm_b.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/movements/{maint_dmg_mv.id}/reverse/",
                {"reason": "BM denied"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="bm-maint-rev",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            c_admin.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/movements/{maint_dmg_mv.id}/reverse/",
                {"reason": "Admin audited fix"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="adm-maint-rev",
            ).status_code,
            status.HTTP_201_CREATED,
        )

        # Cross-shop negative tests & header tampering
        c_outsider = self._client(self.outsider, self.org2, self.shop2)
        self.assertEqual(c_outsider.get(f"/api/v1/shops/{self.shop1.id}/inventory/summary/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            c_admin.post(
                f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_a.id}/inventory/receipts/",
                {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": str(self.var_ext.id), "quantity": 2}]},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cross-var-1",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            c_admin.post(
                f"/api/v1/shops/{self.shop1.id}/inventory/transfers/",
                {
                    "source_branch_id": str(self.branch_a.id),
                    "destination_branch_id": str(self.branch_ext.id),
                    "items": [{"variant_id": str(self.var1.id), "quantity": 1}],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="cross-br-1",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_inactive_branch_idempotency_replay_denied_for_branch_manager(self):
        # Seed branch_b then deactivate non-primary branch_b
        inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch_b.id,
            self.owner1,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var1.id, "quantity": 10}]},
            raw_header_key="find1-seed-b",
        )
        shop_services.update_branch(self.shop1.id, self.branch_b.id, self.owner1, {"status": BranchStatus.INACTIVE})

        adj_url = f"/api/v1/shops/{self.shop1.id}/branches/{self.branch_b.id}/inventory/adjustments/"
        adj_payload = {
            "adjustment_type": "DAMAGE",
            "variant_id": str(self.var1.id),
            "quantity": 3,
            "reason": "Water damage during closure",
        }
        # 1. Shop-wide manager adjusts stock on INACTIVE branch using key K
        c_admin = self._client(self.admin_no_shop_mem, self.org1, self.shop1)
        res_ok = c_admin.post(adj_url, adj_payload, format="json", HTTP_IDEMPOTENCY_KEY="K-inactive")
        self.assertEqual(res_ok.status_code, status.HTTP_201_CREATED)
        op_id = res_ok.data["operation_id"]
        mov_count_after_admin = StockMovement.objects.filter(branch=self.branch_b).count()
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_b, variant=self.var1).on_hand, 7)

        # 2. Assigned BRANCH_MANAGER submits IDENTICAL request with key K -> denied 403, no replay or mutation
        c_bm_b = self._client(self.branch_mgr_b, self.org1, self.shop1)
        res_denied = c_bm_b.post(adj_url, adj_payload, format="json", HTTP_IDEMPOTENCY_KEY="K-inactive")
        self.assertEqual(res_denied.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_b, variant=self.var1).on_hand, 7)
        self.assertEqual(StockMovement.objects.filter(branch=self.branch_b).count(), mov_count_after_admin)

        # 3. Authorized Shop-Wide Manager retry still replays cached response cleanly
        res_replay = c_admin.post(adj_url, adj_payload, format="json", HTTP_IDEMPOTENCY_KEY="K-inactive")
        self.assertEqual(res_replay.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_replay.data["operation_id"], op_id)
        self.assertEqual(StockMovement.objects.filter(branch=self.branch_b).count(), mov_count_after_admin)

    def test_transfer_pagination_ordering_isolation_and_empty_patch(self):
        inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch_a.id,
            self.owner1,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var1.id, "quantity": 20}]},
            raw_header_key="pg-seed-1",
        )
        inv_services.record_stock_receipt(
            self.shop2.id,
            self.branch_ext.id,
            self.outsider,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var_ext.id, "quantity": 5}]},
            raw_header_key="pg-seed-ext",
        )
        b_ext2 = shop_services.create_branch(self.shop2.id, self.outsider, {"name": "Ext Sub", "code": "EXTS"})
        t_ext, _ = inv_services.create_transfer(
            self.shop2.id,
            self.outsider,
            {"source_branch_id": self.branch_ext.id, "destination_branch_id": b_ext2.id, "items": [{"variant_id": self.var_ext.id, "quantity": 1}]},
            raw_header_key="pg-ext-trf",
        )

        # Create 3 transfers in shop1: t1, t2 (involving branch_b), and t3 (branch_a -> branch_c)
        t1, _ = inv_services.create_transfer(
            self.shop1.id,
            self.owner1,
            {"source_branch_id": self.branch_a.id, "destination_branch_id": self.branch_b.id, "items": [{"variant_id": self.var1.id, "quantity": 2}]},
            raw_header_key="pg-t1",
        )
        t2, _ = inv_services.create_transfer(
            self.shop1.id,
            self.owner1,
            {"source_branch_id": self.branch_a.id, "destination_branch_id": self.branch_b.id, "items": [{"variant_id": self.var1.id, "quantity": 3}]},
            raw_header_key="pg-t2",
        )
        t3, _ = inv_services.create_transfer(
            self.shop1.id,
            self.owner1,
            {"source_branch_id": self.branch_a.id, "destination_branch_id": self.branch_c.id, "items": [{"variant_id": self.var1.id, "quantity": 4}]},
            raw_header_key="pg-t3",
        )

        # Paginated list preserves count, next/previous, descending order, and tenant isolation
        c_owner = self._client(self.owner1, self.org1, self.shop1)
        p1 = c_owner.get(f"/api/v1/shops/{self.shop1.id}/inventory/transfers/?page_size=2&page=1")
        self.assertEqual(p1.status_code, status.HTTP_200_OK)
        self.assertEqual(p1.data["count"], 3)
        self.assertIsNotNone(p1.data["next"])
        self.assertIsNone(p1.data["previous"])
        self.assertEqual([row["id"] for row in p1.data["results"]], [t3["id"], t2["id"]])
        self.assertNotIn(t_ext["id"], [row["id"] for row in p1.data["results"]])

        p2 = c_owner.get(f"/api/v1/shops/{self.shop1.id}/inventory/transfers/?page_size=2&page=2")
        self.assertEqual(p2.status_code, status.HTTP_200_OK)
        self.assertEqual([row["id"] for row in p2.data["results"]], [t1["id"]])

        # Branch Manager B sees only transfers involving branch_b (t2, t1)
        c_bm_b = self._client(self.branch_mgr_b, self.org1, self.shop1)
        bm_list = c_bm_b.get(f"/api/v1/shops/{self.shop1.id}/inventory/transfers/")
        self.assertEqual(bm_list.status_code, status.HTTP_200_OK)
        self.assertEqual(bm_list.data["count"], 2)
        self.assertEqual([row["id"] for row in bm_list.data["results"]], [t2["id"], t1["id"]])

        # Empty PATCH {} on transfer rejected with 400
        ops_before = InventoryOperation.objects.filter(shop=self.shop1).count()
        empty_patch = c_owner.patch(
            f"/api/v1/shops/{self.shop1.id}/inventory/transfers/{t1['id']}/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="empty-patch-1",
        )
        self.assertEqual(empty_patch.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(InventoryOperation.objects.filter(shop=self.shop1).count(), ops_before)

    def test_edit_and_cancel_transfer_blocked_in_pending_setup_at_service_layer(self):
        inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch_a.id,
            self.owner1,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var1.id, "quantity": 10}]},
            raw_header_key="pend-trf-seed",
        )
        draft, _ = inv_services.create_transfer(
            self.shop1.id,
            self.owner1,
            {
                "source_branch_id": self.branch_a.id,
                "destination_branch_id": self.branch_b.id,
                "notes": "Original notes",
                "items": [{"variant_id": self.var1.id, "quantity": 4}],
            },
            raw_header_key="pend-trf-create",
        )

        # Simulate shop transitioning back to PENDING_SETUP while draft exists
        self.shop1.__class__.objects.filter(pk=self.shop1.id).update(status=ShopStatus.PENDING_SETUP)

        with self.assertRaises(PermissionDenied):
            inv_services.edit_transfer(
                self.shop1.id,
                draft["id"],
                self.owner1,
                {"notes": "Should fail"},
                raw_header_key="pend-trf-edit",
            )

        with self.assertRaises(PermissionDenied):
            inv_services.cancel_transfer(
                self.shop1.id,
                draft["id"],
                self.owner1,
                {"reason": "Should fail"},
                raw_header_key="pend-trf-cancel",
            )

        trf_db = BranchTransfer.objects.get(pk=draft["id"])
        self.assertEqual(trf_db.status, TransferStatus.DRAFT)
        self.assertEqual(trf_db.notes, "Original notes")
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 10)

    def test_receive_transfer_blocked_in_pending_setup_at_service_layer(self):
        inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch_a.id,
            self.owner1,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var1.id, "quantity": 10}]},
            raw_header_key="pend-recv-seed",
        )
        dispatched, _ = inv_services.create_transfer(
            self.shop1.id,
            self.owner1,
            {
                "source_branch_id": self.branch_a.id,
                "destination_branch_id": self.branch_b.id,
                "items": [{"variant_id": self.var1.id, "quantity": 4}],
            },
            raw_header_key="pend-recv-create",
        )
        inv_services.dispatch_transfer(self.shop1.id, dispatched["id"], self.owner1, raw_header_key="pend-recv-disp")

        mov_count_before = StockMovement.objects.filter(shop=self.shop1).count()
        ops_count_before = InventoryOperation.objects.filter(shop=self.shop1).count()

        # Simulate shop transitioning back to PENDING_SETUP while transfer is DISPATCHED
        self.shop1.__class__.objects.filter(pk=self.shop1.id).update(status=ShopStatus.PENDING_SETUP)

        for actor, key in ((self.owner1, "pend-recv-owner"), (self.branch_mgr_b, "pend-recv-bm")):
            with self.assertRaises(PermissionDenied):
                inv_services.receive_transfer(
                    self.shop1.id,
                    dispatched["id"],
                    actor,
                    raw_header_key=key,
                )

        trf_db = BranchTransfer.objects.get(pk=dispatched["id"])
        self.assertEqual(trf_db.status, TransferStatus.DISPATCHED)
        self.assertIsNone(trf_db.received_branch_id)
        self.assertEqual(BranchInventory.objects.get(branch=self.branch_a, variant=self.var1).on_hand, 6)
        self.assertFalse(BranchInventory.objects.filter(branch=self.branch_b, variant=self.var1).exists())
        self.assertEqual(StockMovement.objects.filter(shop=self.shop1).count(), mov_count_before)
        self.assertEqual(InventoryOperation.objects.filter(shop=self.shop1).count(), ops_count_before)

    def test_record_customer_return_service_rbac_idempotency_and_inactive_sku(self):
        ret_ref = uuid.uuid4()
        payload = {
            "reference_code": "RET-00001",
            "reason": "Customer return restock test",
            "items": [{"variant_id": self.var1.id, "quantity": 3}],
        }
        # Staff and viewer cannot invoke record_customer_return
        for non_mgr in (self.shop_staff, self.shop_viewer, self.branch_mgr_b, self.outsider):
            with self.assertRaises(PermissionDenied):
                inv_services.record_customer_return(
                    self.shop1.id,
                    self.branch_a.id,
                    non_mgr,
                    payload,
                    raw_header_key="cret-1",
                    reference_id=ret_ref,
                )

        # Branch Manager A succeeds and creates BranchInventory + CUSTOMER_RETURN movement
        res, code = inv_services.record_customer_return(
            self.shop1.id,
            self.branch_a.id,
            self.branch_mgr_a,
            payload,
            raw_header_key="cret-1",
            reference_id=ret_ref,
        )
        self.assertEqual(code, status.HTTP_201_CREATED)
        inv = BranchInventory.objects.get(branch=self.branch_a, variant=self.var1)
        self.assertEqual(inv.on_hand, 3)
        mv = StockMovement.objects.get(operation_id=res["operation_id"], variant=self.var1)
        self.assertEqual(mv.movement_type, MovementType.CUSTOMER_RETURN)
        self.assertEqual(mv.quantity_delta, 3)
        self.assertEqual(mv.before_on_hand, 0)
        self.assertEqual(mv.after_on_hand, 3)

        # Idempotent replay by manager returns 201 without double-crediting
        res_replay, code_replay = inv_services.record_customer_return(
            self.shop1.id,
            self.branch_a.id,
            self.branch_mgr_a,
            payload,
            raw_header_key="cret-1",
            reference_id=ret_ref,
        )
        self.assertEqual(code_replay, status.HTTP_201_CREATED)
        self.assertEqual(res_replay["operation_id"], res["operation_id"])
        inv.refresh_from_db()
        self.assertEqual(inv.on_hand, 3)

        # Auth runs BEFORE idempotency replay: staff reusing manager's key still gets 403
        with self.assertRaises(PermissionDenied):
            inv_services.record_customer_return(
                self.shop1.id,
                self.branch_a.id,
                self.shop_staff,
                payload,
                raw_header_key="cret-1",
                reference_id=ret_ref,
            )

        # Idempotency conflict raises ConflictError
        with self.assertRaises(inv_services.ConflictError):
            inv_services.record_customer_return(
                self.shop1.id,
                self.branch_a.id,
                self.branch_mgr_a,
                {
                    "reference_code": "RET-00001",
                    "reason": "Customer return restock test",
                    "items": [{"variant_id": self.var1.id, "quantity": 4}],
                },
                raw_header_key="cret-1",
                reference_id=ret_ref,
            )

        # Inactive variant or archived product cannot be restocked
        catalog_services.deactivate_variant(self.shop1.id, self.prod1.id, self.var2.id, self.owner1)
        with self.assertRaises(DRFValidationError):
            inv_services.record_customer_return(
                self.shop1.id,
                self.branch_a.id,
                self.owner1,
                {"reference_code": "RET-00002", "items": [{"variant_id": self.var2.id, "quantity": 1}]},
                raw_header_key="cret-inactive-var",
            )
        catalog_services.archive_product(self.shop1.id, self.prod1.id, self.owner1)
        with self.assertRaises(DRFValidationError):
            inv_services.record_customer_return(
                self.shop1.id,
                self.branch_a.id,
                self.owner1,
                {"reference_code": "RET-00003", "items": [{"variant_id": self.var1.id, "quantity": 1}]},
                raw_header_key="cret-archived-prod",
            )


class InventoryConcurrencyTests(TransactionTestCase):
    """Real PostgreSQL concurrent row-locking, deadlock-freedom, idempotency, and race tests."""

    def setUp(self):
        self.owner = User.objects.create_user(email="conc_inv_owner@r1.test", password="Password123!")
        self.org = Organization.objects.create(name="Concurrent Threads Co")
        self.mem = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.shop = shop_services.create_shop(
            self.org.id, self.owner, {"name": "Concurrent Shop", "code": "CNINV"}, owner_membership_id=self.mem.id
        )
        self.b1 = shop_services.create_branch(self.shop.id, self.owner, {"name": "B1", "code": "B1"})
        self.b2 = shop_services.create_branch(self.shop.id, self.owner, {"name": "B2", "code": "B2"})
        shop_services.activate_shop(self.shop.id, self.owner)

        self.prod = catalog_services.create_product(self.shop.id, self.owner, {"name": "Conc Shirt"})
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)
        self.var = catalog_services.create_variant(
            self.shop.id, self.prod.id, self.owner, {"size": "M", "color": "Navy", "sku": "CONC-NVY-M"}
        )

    def test_concurrent_receipts_idempotency_and_oversell_protection(self):
        # 1. Parallel cold-start receipts on brand new SKU (lazy BranchInventory creation)
        def _recv(qty, key):
            connections.close_all()
            try:
                return inv_services.record_stock_receipt(
                    self.shop.id,
                    self.b1.id,
                    self.owner,
                    {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var.id, "quantity": qty}]},
                    raw_header_key=key,
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_recv, 4, "par-rec-1")
            f2 = pool.submit(_recv, 6, "par-rec-2")
            f1.result()
            f2.result()

        self.assertEqual(BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand, 10)
        self.assertEqual(StockMovement.objects.filter(branch=self.b1, variant=self.var).count(), 2)

        # 2. Parallel duplicate idempotency_key receipt -> executes strictly once
        with ThreadPoolExecutor(max_workers=2) as pool:
            d1 = pool.submit(_recv, 5, "dup-idem-key")
            d2 = pool.submit(_recv, 5, "dup-idem-key")
            r1, _ = d1.result()
            r2, _ = d2.result()

        self.assertEqual(r1["operation_id"], r2["operation_id"])
        self.assertEqual(BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand, 15)

        # 3. Over-dispatch race: b1 has 15; two DRAFT transfers of 10 each dispatch concurrently -> 1 wins
        t_a, _ = inv_services.create_transfer(
            self.shop.id,
            self.owner,
            {"source_branch_id": self.b1.id, "destination_branch_id": self.b2.id, "items": [{"variant_id": self.var.id, "quantity": 10}]},
            raw_header_key="t-race-a",
        )
        t_b, _ = inv_services.create_transfer(
            self.shop.id,
            self.owner,
            {"source_branch_id": self.b1.id, "destination_branch_id": self.b2.id, "items": [{"variant_id": self.var.id, "quantity": 10}]},
            raw_header_key="t-race-b",
        )

        def _dispatch(tid, key):
            connections.close_all()
            try:
                inv_services.dispatch_transfer(self.shop.id, tid, self.owner, raw_header_key=key)
                return "ok"
            except DRFValidationError:
                return "insufficient"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            ra = pool.submit(_dispatch, t_a["id"], "disp-race-a")
            rb = pool.submit(_dispatch, t_b["id"], "disp-race-b")
            outcomes = sorted([ra.result(), rb.result()])

        self.assertEqual(outcomes, ["insufficient", "ok"])
        self.assertEqual(BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand, 5)

    def test_opposite_transfers_double_receive_return_vs_receive_and_duplicate_reversal(self):
        # Seed both b1 and b2
        inv_services.record_stock_receipt(
            self.shop.id, self.b1.id, self.owner, {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": self.var.id, "quantity": 10}]}, raw_header_key="s-b1"
        )
        inv_services.record_stock_receipt(
            self.shop.id, self.b2.id, self.owner, {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": self.var.id, "quantity": 10}]}, raw_header_key="s-b2"
        )

        # Opposite-direction transfers B1->B2 (qty 4) and B2->B1 (qty 3) dispatched & received concurrently
        t12, _ = inv_services.create_transfer(
            self.shop.id, self.owner, {"source_branch_id": self.b1.id, "destination_branch_id": self.b2.id, "items": [{"variant_id": self.var.id, "quantity": 4}]}, raw_header_key="t12-c"
        )
        t21, _ = inv_services.create_transfer(
            self.shop.id, self.owner, {"source_branch_id": self.b2.id, "destination_branch_id": self.b1.id, "items": [{"variant_id": self.var.id, "quantity": 3}]}, raw_header_key="t21-c"
        )

        def _disp(tid, key):
            connections.close_all()
            try:
                return inv_services.dispatch_transfer(self.shop.id, tid, self.owner, raw_header_key=key)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_disp, t12["id"], "t12-d")
            f2 = pool.submit(_disp, t21["id"], "t21-d")
            f1.result()
            f2.result()

        # Concurrent receive vs double-receive on t12 -> strictly one wins
        def _recv_trf(tid, key):
            connections.close_all()
            try:
                inv_services.receive_transfer(self.shop.id, tid, self.owner, raw_header_key=key)
                return "received"
            except inv_services.ConflictError:
                return "conflict"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            rr1 = pool.submit(_recv_trf, t12["id"], "r12-a")
            rr2 = pool.submit(_recv_trf, t12["id"], "r12-b")
            self.assertEqual(sorted([rr1.result(), rr2.result()]), ["conflict", "received"])

        # Concurrent receive vs return on t21 -> strictly one wins
        def _ret_trf(tid, key):
            connections.close_all()
            try:
                inv_services.return_dispatched_transfer(self.shop.id, tid, self.owner, {"reason": "Cancel ship"}, raw_header_key=key)
                return "returned"
            except inv_services.ConflictError:
                return "conflict"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            rc_recv = pool.submit(_recv_trf, t21["id"], "r21-recv")
            rc_ret = pool.submit(_ret_trf, t21["id"], "r21-ret")
            res_set = sorted([rc_recv.result(), rc_ret.result()])
        self.assertTrue(res_set in (["conflict", "received"], ["conflict", "returned"]))

        # Shop total remains strictly conserved at 20 units
        tot = (
            BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand
            + BranchInventory.objects.get(branch=self.b2, variant=self.var).on_hand
        )
        self.assertEqual(tot, 20)

        # Concurrent duplicate movement reversal race on a reversible 2-unit receipt -> strictly 1 succeeds, 1 hits conflict
        extra_rec, _ = inv_services.record_stock_receipt(
            self.shop.id,
            self.b1.id,
            self.owner,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": self.var.id, "quantity": 2}]},
            raw_header_key="rev-conc-seed",
        )
        seed_mv_id = extra_rec["movements"][0]["id"]

        def _rev(key):
            connections.close_all()
            try:
                inv_services.reverse_stock_movement(self.shop.id, seed_mv_id, self.owner, {"reason": "Audit"}, raw_header_key=key)
                return "reversed"
            except (inv_services.ConflictError, DRFValidationError):
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            rv1 = pool.submit(_rev, "rv-conc-1")
            rv2 = pool.submit(_rev, "rv-conc-2")
            rv_outcomes = sorted([rv1.result(), rv2.result()])
        self.assertEqual(rv_outcomes, ["rejected", "reversed"])

    def test_concurrent_adjustments_and_branch_deactivation_during_transfer(self):
        inv_services.record_stock_receipt(
            self.shop.id,
            self.b1.id,
            self.owner,
            {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": self.var.id, "quantity": 10}]},
            raw_header_key="adj-conc-seed",
        )

        # Concurrent adjustments (DAMAGE 6 vs DAMAGE 6 on on_hand=10 -> strictly 1 succeeds, 1 rejected)
        def _adj(key):
            connections.close_all()
            try:
                inv_services.record_stock_adjustment(
                    self.shop.id,
                    self.b1.id,
                    self.owner,
                    {"adjustment_type": ReasonCode.DAMAGE, "variant_id": self.var.id, "quantity": 6, "reason": "Spill"},
                    raw_header_key=key,
                )
                return "ok"
            except DRFValidationError:
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            a1 = pool.submit(_adj, "adj-race-1")
            a2 = pool.submit(_adj, "adj-race-2")
            self.assertEqual(sorted([a1.result(), a2.result()]), ["ok", "rejected"])
        self.assertEqual(BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand, 4)

        # Concurrent branch deactivation vs transfer receive on non-primary b2 -> serialized cleanly
        t_dis, _ = inv_services.create_transfer(
            self.shop.id,
            self.owner,
            {"source_branch_id": self.b1.id, "destination_branch_id": self.b2.id, "items": [{"variant_id": self.var.id, "quantity": 3}]},
            raw_header_key="t-deact-c",
        )
        inv_services.dispatch_transfer(self.shop.id, t_dis["id"], self.owner, raw_header_key="t-deact-d")

        def _deact():
            connections.close_all()
            try:
                shop_services.update_branch(self.shop.id, self.b2.id, self.owner, {"status": BranchStatus.INACTIVE})
                return "deactivated"
            finally:
                connections.close_all()

        def _try_recv():
            connections.close_all()
            try:
                inv_services.receive_transfer(self.shop.id, t_dis["id"], self.owner, raw_header_key="t-deact-r")
                return "received"
            except DRFValidationError:
                return "blocked"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fd = pool.submit(_deact)
            fr = pool.submit(_try_recv)
            d_res = fd.result()
            r_res = fr.result()

        self.assertEqual(d_res, "deactivated")
        self.assertIn(r_res, ("received", "blocked"))
        if r_res == "blocked":
            self.assertEqual(BranchTransfer.objects.get(pk=t_dis["id"]).status, TransferStatus.DISPATCHED)
        else:
            self.assertEqual(BranchTransfer.objects.get(pk=t_dis["id"]).status, TransferStatus.RECEIVED)

    def test_concurrent_customer_return_restocks(self):
        def _ret(qty, key):
            connections.close_all()
            try:
                _, code = inv_services.record_customer_return(
                    self.shop.id,
                    self.b1.id,
                    self.owner,
                    {"reference_code": key, "items": [{"variant_id": self.var.id, "quantity": qty}]},
                    raw_header_key=key,
                )
                return code
            finally:
                connections.close_all()

        inv_before = BranchInventory.objects.filter(branch=self.b1, variant=self.var).first()
        before = inv_before.on_hand if inv_before else 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_ret, 2, "conc-ret-1")
            f2 = pool.submit(_ret, 3, "conc-ret-2")
            self.assertEqual(f1.result(), status.HTTP_201_CREATED)
            self.assertEqual(f2.result(), status.HTTP_201_CREATED)

        after = BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand
        self.assertEqual(after, before + 5)
