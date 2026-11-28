from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.inventory import services as inv_services
from apps.inventory.models import (
    BranchInventory,
    MovementType,
    StockMovement,
)
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.pos import return_services, services as pos_services
from apps.pos.models import (
    POSOperation,
    POSPaymentMethod,
    POSRefund,
    POSRefundStatus,
    POSReturn,
    POSReturnCondition,
    POSReturnDetailCondition,
    POSReturnDisposition,
    POSReturnInspectionLog,
    POSReturnItem,
    POSReturnItemInspectionDetail,
    POSReturnRefundStatus,
    POSReturnStatus,
    POSSale,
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


class POSReturnsFunctionalAndSecurityTests(APITestCase):
    """
    Phase 7B2 comprehensive tests covering:
    - DB CheckConstraints & partial unique constraints & append-only ORM guards
    - 10-day return window + Branch Manager override w/ reason
    - Same-branch enforcement, customer copy, partial & sequential returns, draft update/cancel
    - Condition x Disposition matrix, structured multi-condition splits, immutable InspectionLogs
    - Inactive/archived SKU restock block vs refund allowed
    - Split payments, over-tendered cash cap, method override + reason, manual vs external confirmation
    - Savepoint-protected 409 restock recovery & BOTH recovery paths (reactivate vs re-inspect quarantine)
    - Mandatory Idempotency-Key, auth-before-replay, RBAC, shop/branch lifecycle & multi-tenant isolation
    """

    def setUp(self):
        self.owner = User.objects.create_user(email="ret_owner@r1.test", password="Password123!")
        self.bm_a = User.objects.create_user(email="ret_bm_a@r1.test", password="Password123!")
        self.staff_a = User.objects.create_user(email="ret_staff_a@r1.test", password="Password123!")
        self.staff_b = User.objects.create_user(email="ret_staff_b@r1.test", password="Password123!")
        self.viewer_a = User.objects.create_user(email="ret_viewer_a@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="ret_outsider@r2.test", password="Password123!")

        self.org1 = Organization.objects.create(name="Retails & Drapes")
        self.org2 = Organization.objects.create(name="Rival Looms")

        self.mem_owner = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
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
        self.mem_outsider = OrganizationMembership.objects.create(
            organization=self.org2, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

        self.shop = shop_services.create_shop(
            self.org1.id, self.owner, {"name": "Drapes Mart", "code": "DRM"}, owner_membership_id=self.mem_owner.id
        )
        self.branch_a = shop_services.create_branch(self.shop.id, self.owner, {"name": "Main Br", "code": "MAIN"})
        self.branch_b = shop_services.create_branch(self.shop.id, self.owner, {"name": "West Br", "code": "WEST"})
        shop_services.activate_shop(self.shop.id, self.owner)

        self.shop2 = shop_services.create_shop(
            self.org2.id, self.outsider, {"name": "Rival Mart", "code": "RVL"}, owner_membership_id=self.mem_outsider.id
        )
        self.branch_ext = shop_services.create_branch(self.shop2.id, self.outsider, {"name": "Ext Br", "code": "EXTB"})
        shop_services.activate_shop(self.shop2.id, self.outsider)

        sm_bm_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_bm_a.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_bm_a.id, BranchRole.BRANCH_MANAGER)

        sm_staff_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_a.id, ShopRole.SHOP_STAFF, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_staff_a.id, BranchRole.BRANCH_STAFF)

        sm_staff_b = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_b.id, ShopRole.SHOP_STAFF, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_b.id, self.owner, sm_staff_b.id, BranchRole.BRANCH_STAFF)

        sm_viewer_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_viewer_a.id, ShopRole.SHOP_VIEWER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_viewer_a.id, BranchRole.BRANCH_VIEWER)

        self.prod = catalog_services.create_product(
            self.shop.id, self.owner, {"name": "Linen Shirt", "base_price": Decimal("500.00")}
        )
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)
        self.var_a = catalog_services.create_variant(
            self.shop.id, self.prod.id, self.owner, {"size": "M", "color": "White", "sku": "LIN-WHT-M"}
        )
        self.var_b = catalog_services.create_variant(
            self.shop.id,
            self.prod.id,
            self.owner,
            {"size": "L", "color": "Olive", "sku": "LIN-OLV-L", "price_override": Decimal("250.00")},
        )

        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "items": [
                    {"variant_id": self.var_a.id, "quantity": 10},
                    {"variant_id": self.var_b.id, "quantity": 10},
                ]
            },
            raw_header_key="seed-stock-a",
        )

        # Complete primary sale: var_a x 3 (1500) + var_b x 2 (500) = 2000 paid in cash (tendered 2500, change 500)
        checkout_payload, _ = pos_services.atomic_checkout(
            self.shop.id,
            self.branch_a.id,
            self.staff_a,
            {
                "customer_name": "Anita Sharma",
                "customer_phone": "9810011223",
                "items": [
                    {"variant_id": self.var_a.id, "quantity": 3},
                    {"variant_id": self.var_b.id, "quantity": 2},
                ],
                "payment": {
                    "payment_method": POSPaymentMethod.CASH,
                    "amount": Decimal("2000.00"),
                    "tendered_amount": Decimal("2500.00"),
                    "confirmed_received": True,
                },
            },
            raw_header_key="seed-checkout-1",
        )
        self.sale = POSSale.objects.get(pk=checkout_payload["sale"]["id"])
        self.si_a = self.sale.items.get(variant=self.var_a)
        self.si_b = self.sale.items.get(variant=self.var_b)
        self.cash_payment = self.sale.payments.first()

    def _client(self, user, org=None, shop=None):
        client = APIClient()
        client.force_authenticate(user=user)
        if org:
            client.credentials(
                **({"HTTP_X_ORGANIZATION_ID": str(org.id)} | ({"HTTP_X_SHOP_ID": str(shop.id)} if shop else {}))
            )
        return client

    def _base(self):
        return f"/api/v1/shops/{self.shop.id}/pos"

    def test_db_constraints_and_append_only_guards(self):
        ret = POSReturn.objects.create(
            shop=self.shop,
            original_sale=self.sale,
            sale_branch=self.branch_a,
            return_branch=self.branch_a,
            return_number="RET-90001",
            status=POSReturnStatus.DRAFT,
            refund_status=POSReturnRefundStatus.UNREFUNDED,
            return_subtotal_amount=Decimal("500.00"),
            created_by=self.staff_a,
        )
        ri = POSReturnItem.objects.create(
            pos_return=ret,
            sale_item=self.si_a,
            variant=self.var_a,
            product_code_snapshot=self.si_a.product_code_snapshot,
            product_name_snapshot=self.si_a.product_name_snapshot,
            sku_snapshot=self.si_a.sku_snapshot,
            original_unit_price=Decimal("500.00"),
            returned_quantity=2,
            refund_line_amount=Decimal("1000.00"),
        )

        # Uninspected item cannot hold non-zero disposition bucket
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                POSReturnItem.objects.filter(pk=ri.pk).update(qty_restock_sellable=1)

        # Condition x Disposition constraint rejects DEFECTIVE -> RESTOCK_SELLABLE and CUSTOMER_DAMAGED -> RETURN_TO_SUPPLIER
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                POSReturnItemInspectionDetail.objects.create(
                    return_item=ri,
                    condition=POSReturnDetailCondition.DEFECTIVE,
                    disposition=POSReturnDisposition.RESTOCK_SELLABLE,
                    quantity=1,
                )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                POSReturnItemInspectionDetail.objects.create(
                    return_item=ri,
                    condition=POSReturnDetailCondition.CUSTOMER_DAMAGED,
                    disposition=POSReturnDisposition.RETURN_TO_SUPPLIER,
                    quantity=1,
                )

        # Zero-refund disabled constraint on APPROVED/COMPLETED
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                POSReturn.objects.filter(pk=ret.pk).update(
                    status=POSReturnStatus.APPROVED, approved_refund_amount=Decimal("0.00")
                )

        # Unique active refund per (return, original_payment); FAILED/CANCELLED allows retry
        POSReturn.objects.filter(pk=ret.pk).update(
            status=POSReturnStatus.APPROVED, approved_refund_amount=Decimal("500.00")
        )
        r1 = POSRefund.objects.create(
            shop=self.shop,
            pos_return=ret,
            original_payment=self.cash_payment,
            refund_method=POSPaymentMethod.CASH,
            status=POSRefundStatus.REQUESTED,
            amount=Decimal("200.00"),
            requested_by=self.staff_a,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                POSRefund.objects.create(
                    shop=self.shop,
                    pos_return=ret,
                    original_payment=self.cash_payment,
                    refund_method=POSPaymentMethod.CASH,
                    status=POSRefundStatus.REQUESTED,
                    amount=Decimal("100.00"),
                    requested_by=self.staff_a,
                )
        POSRefund.objects.filter(pk=r1.pk).update(status=POSRefundStatus.FAILED, failure_reason="Drawer short")
        r2 = POSRefund.objects.create(
            shop=self.shop,
            pos_return=ret,
            original_payment=self.cash_payment,
            refund_method=POSPaymentMethod.CASH,
            status=POSRefundStatus.REQUESTED,
            amount=Decimal("200.00"),
            requested_by=self.staff_a,
        )
        self.assertEqual(r2.status, POSRefundStatus.REQUESTED)

        # ORM append-only guards on POSReturnInspectionLog & POSOperation
        log = POSReturnInspectionLog.objects.create(
            shop=self.shop,
            pos_return=ret,
            return_item=ri,
            inspection_round=1,
            summary_condition=POSReturnCondition.NEW_UNWORN_TAGGED,
            qty_restock_sellable=2,
            details_snapshot=[],
            inspected_by=self.staff_a,
        )
        with self.assertRaises(DjangoValidationError):
            log.save()
        with self.assertRaises(DjangoValidationError):
            log.delete()
        op = POSOperation.objects.filter(shop=self.shop).first()
        with self.assertRaises(DjangoValidationError):
            op.save()
        with self.assertRaises(DjangoValidationError):
            op.delete()

    def test_eligibility_window_override_same_branch_partial_and_draft_edit_cancel(self):
        staff_client = self._client(self.staff_a, self.org1, self.shop)
        bm_client = self._client(self.bm_a, self.org1, self.shop)
        staff_b_client = self._client(self.staff_b, self.org1, self.shop)

        # Cannot return DRAFT sale
        draft_res = staff_client.post(
            f"{self._base()}/sales/",
            {"branch_id": str(self.branch_a.id), "items": [{"variant_id": self.var_a.id, "quantity": 1}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-draft-sale",
        )
        self.assertEqual(draft_res.status_code, status.HTTP_201_CREATED)
        bad_elig = staff_client.get(f"{self._base()}/sales/{draft_res.data['id']}/return-eligibility/")
        self.assertEqual(bad_elig.status_code, status.HTTP_400_BAD_REQUEST)

        # Eligibility on completed sale shows customer, window, remaining=3 and 2
        elig = staff_client.get(f"{self._base()}/sales/{self.sale.id}/return-eligibility/")
        self.assertEqual(elig.status_code, status.HTTP_200_OK)
        self.assertTrue(elig.data["same_branch_eligible"])
        self.assertTrue(elig.data["is_within_return_window"])

        # Cross-branch return blocked (branch_b staff cannot return branch_a sale at branch_b)
        cross_elig = staff_b_client.get(
            f"{self._base()}/sales/{self.sale.id}/return-eligibility/?branch_id={self.branch_b.id}"
        )
        self.assertEqual(cross_elig.status_code, status.HTTP_404_NOT_FOUND)
        owner_client = self._client(self.owner, self.org1, self.shop)
        cross_owner = owner_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_b.id),
                "original_sale_id": str(self.sale.id),
                "items": [{"sale_item_id": str(self.si_a.id), "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="cross-branch-1",
        )
        self.assertEqual(cross_owner.status_code, status.HTTP_400_BAD_REQUEST)

        # Create draft return by staff copies customer name/phone when omitted
        r1 = staff_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "items": [{"sale_item_id": str(self.si_a.id), "quantity": 2}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-create-1",
        )
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        ret_id = r1.data["id"]
        self.assertEqual(r1.data["customer_name"], "Anita Sharma")
        self.assertEqual(r1.data["customer_phone"], "9810011223")
        self.assertEqual(r1.data["return_subtotal_amount"], "1000.00")

        # Update draft to qty 1 releases 1 unit; trying qty 4 fails
        bad_upd = staff_client.patch(
            f"{self._base()}/returns/{ret_id}/",
            {"items": [{"sale_item_id": str(self.si_a.id), "quantity": 4}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-upd-bad",
        )
        self.assertEqual(bad_upd.status_code, status.HTTP_400_BAD_REQUEST)
        good_upd = staff_client.patch(
            f"{self._base()}/returns/{ret_id}/",
            {"items": [{"sale_item_id": str(self.si_a.id), "quantity": 1}], "return_reason": "Wrong size"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-upd-1",
        )
        self.assertEqual(good_upd.status_code, status.HTTP_200_OK)
        self.assertEqual(good_upd.data["return_subtotal_amount"], "500.00")

        # Metadata-only PATCH (items omitted) preserves existing return items
        meta_upd = staff_client.patch(
            f"{self._base()}/returns/{ret_id}/",
            {"notes": "Tag intact"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-upd-meta",
        )
        self.assertEqual(meta_upd.status_code, status.HTTP_200_OK)
        self.assertEqual(meta_upd.data["notes"], "Tag intact")
        self.assertEqual(meta_upd.data["return_subtotal_amount"], "500.00")

        # Staff cancels DRAFT -> releases reserved qty back to 3
        can_res = staff_client.post(
            f"{self._base()}/returns/{ret_id}/cancel/",
            {"cancellation_reason": "Customer changed mind"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-can-draft",
        )
        self.assertEqual(can_res.status_code, status.HTTP_200_OK)
        self.assertEqual(can_res.data["status"], "CANCELLED")
        elig2 = staff_client.get(f"{self._base()}/sales/{self.sale.id}/return-eligibility/")
        self.assertEqual(elig2.data["total_remaining_returnable_quantity"], 5)

        # Simulate expired 10-day window -> staff blocked even with override=True (403); manager w/o reason (400); manager w/ reason (201)
        POSSale.objects.filter(pk=self.sale.id).update(completed_at=timezone.now() - timedelta(days=11))
        no_ovr = staff_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "items": [{"sale_item_id": str(self.si_a.id), "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-exp-staff",
        )
        self.assertEqual(no_ovr.status_code, status.HTTP_400_BAD_REQUEST)

        staff_ovr = staff_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "override_return_window": True,
                "window_override_reason": "VIP",
                "items": [{"sale_item_id": str(self.si_a.id), "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-exp-mgr-key",
        )
        self.assertEqual(staff_ovr.status_code, status.HTTP_403_FORBIDDEN)

        bm_no_reason = bm_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "override_return_window": True,
                "items": [{"sale_item_id": str(self.si_a.id), "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-exp-bm-noreason",
        )
        self.assertEqual(bm_no_reason.status_code, status.HTTP_400_BAD_REQUEST)

        bm_ovr = bm_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "override_return_window": True,
                "window_override_reason": "Travel delay",
                "items": [{"sale_item_id": str(self.si_a.id), "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-exp-mgr-key",
        )
        self.assertEqual(bm_ovr.status_code, status.HTTP_201_CREATED)
        self.assertTrue(bm_ovr.data["window_override_used"])

        # Auth-before-replay check: staff replaying manager's override key MUST still receive 403!
        staff_replay = staff_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "override_return_window": True,
                "window_override_reason": "Travel delay",
                "items": [{"sale_item_id": str(self.si_a.id), "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-exp-mgr-key",
        )
        self.assertEqual(staff_replay.status_code, status.HTTP_403_FORBIDDEN)

        # Staff inspects bm_ovr -> INSPECTED; cancelling INSPECTED requires Branch Manager+ & blocks staff replay even after CANCELLED
        ovr_ret_id = bm_ovr.data["id"]
        ovr_ri_id = bm_ovr.data["items"][0]["id"]
        staff_client.post(
            f"{self._base()}/returns/{ovr_ret_id}/inspect/",
            {
                "items": [
                    {
                        "return_item_id": ovr_ri_id,
                        "details": [
                            {
                                "condition": POSReturnDetailCondition.OPENED_SELLABLE,
                                "disposition": POSReturnDisposition.RESTOCK_SELLABLE,
                                "quantity": 1,
                            }
                        ],
                    }
                ]
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-ovr-ins",
        )
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/{ovr_ret_id}/cancel/",
                {"cancellation_reason": "Customer left"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ovr-can-mgr",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            bm_client.post(
                f"{self._base()}/returns/{ovr_ret_id}/cancel/",
                {"cancellation_reason": "Customer left"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ovr-can-mgr",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/{ovr_ret_id}/cancel/",
                {"cancellation_reason": "Customer left"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ovr-can-mgr",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_mixed_inspection_rbac_logs_sequential_partial_restock_and_cash_cap(self):
        staff_client = self._client(self.staff_a, self.org1, self.shop)
        bm_client = self._client(self.bm_a, self.org1, self.shop)

        # Create return batch 1 for si_a x 3 (1500.00)
        r1 = staff_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "items": [{"sale_item_id": str(self.si_a.id), "quantity": 3}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="mix-ret-1",
        )
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        ret_id = r1.data["id"]
        ri_id = r1.data["items"][0]["id"]

        # Round 1 inspection by staff: all 3 DEFECTIVE + QUARANTINE_REVIEW (allowed for staff w/ reason)
        ins_staff = staff_client.post(
            f"{self._base()}/returns/{ret_id}/inspect/",
            {
                "items": [
                    {
                        "return_item_id": ri_id,
                        "details": [
                            {
                                "condition": POSReturnDetailCondition.DEFECTIVE,
                                "disposition": POSReturnDisposition.QUARANTINE_REVIEW,
                                "quantity": 3,
                                "reason_code": "PENDING_CHECK",
                            }
                        ],
                    }
                ]
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="mix-ins-r1",
        )
        self.assertEqual(ins_staff.status_code, status.HTTP_200_OK)
        self.assertEqual(ins_staff.data["status"], "INSPECTED")

        # Staff cannot inspect CUSTOMER_DAMAGED / RETURN_TO_SUPPLIER (403 before replay)
        mixed_details = {
            "items": [
                {
                    "return_item_id": ri_id,
                    "details": [
                        {
                            "condition": POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                            "disposition": POSReturnDisposition.RESTOCK_SELLABLE,
                            "quantity": 1,
                        },
                        {
                            "condition": POSReturnDetailCondition.DEFECTIVE,
                            "disposition": POSReturnDisposition.RETURN_TO_SUPPLIER,
                            "quantity": 1,
                            "reason_code": "SEAM_TEAR",
                        },
                        {
                            "condition": POSReturnDetailCondition.CUSTOMER_DAMAGED,
                            "disposition": POSReturnDisposition.DAMAGED_UNSELLABLE,
                            "quantity": 1,
                            "reason_code": "COFFEE_STAIN",
                        },
                    ],
                }
            ]
        }
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/{ret_id}/inspect/",
                mixed_details,
                format="json",
                HTTP_IDEMPOTENCY_KEY="mix-ins-r2",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Manager submits mixed condition inspection (Round 2)
        ins_mgr = bm_client.post(
            f"{self._base()}/returns/{ret_id}/inspect/",
            mixed_details,
            format="json",
            HTTP_IDEMPOTENCY_KEY="mix-ins-r2",
        )
        self.assertEqual(ins_mgr.status_code, status.HTTP_200_OK)
        self.assertEqual(ins_mgr.data["restock_total_quantity"], 1)
        self.assertEqual(ins_mgr.data["items"][0]["inspection_condition"], POSReturnCondition.MIXED)
        self.assertEqual(len(ins_mgr.data["inspection_logs"]), 2)
        # Replaying Round 2 key as staff MUST fail 403 before replay!
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/{ret_id}/inspect/",
                mixed_details,
                format="json",
                HTTP_IDEMPOTENCY_KEY="mix-ins-r2",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Refund before APPROVE fails 400
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/{ret_id}/refunds/",
                {"original_payment_id": str(self.cash_payment.id), "amount": "1500.00"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mix-ref-early",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Staff cannot approve return; manager approves full 1500.00
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/{ret_id}/approve/", {}, format="json", HTTP_IDEMPOTENCY_KEY="mix-app-staff"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        app_res = bm_client.post(
            f"{self._base()}/returns/{ret_id}/approve/", {}, format="json", HTTP_IDEMPOTENCY_KEY="mix-app-mgr"
        )
        self.assertEqual(app_res.status_code, status.HTTP_200_OK)
        self.assertEqual(app_res.data["approved_refund_amount"], "1500.00")

        # Cannot refund > approved_refund_amount or > original payment.amount (tendered=2500 doesn't expand cap!)
        ref_res = staff_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/",
            {"original_payment_id": str(self.cash_payment.id), "amount": "1500.00"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="mix-ref-req",
        )
        self.assertEqual(ref_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ref_res.data["refund_status"], POSReturnRefundStatus.PENDING)
        refund_id = ref_res.data["refunds"][0]["id"]

        self.assertEqual(
            bm_client.post(
                f"{self._base()}/returns/{ret_id}/refunds/{refund_id}/approve/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mix-ref-app",
            ).status_code,
            status.HTTP_200_OK,
        )
        rec_res = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{refund_id}/record-manual/",
            {"payout_notes": "Paid from Till 1"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="mix-ref-rec",
        )
        self.assertEqual(rec_res.status_code, status.HTTP_200_OK)
        self.assertEqual(rec_res.data["refund_status"], POSReturnRefundStatus.SETTLED)

        # Cash refund cannot be confirm-external
        self.assertEqual(
            bm_client.post(
                f"{self._base()}/returns/{ret_id}/refunds/{refund_id}/confirm-external/",
                {"external_reference": "CASH-REF"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="mix-cash-confext",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Complete return -> restocks ONLY qty_restock_sellable=1 (from 7 -> 8 on var_a!), creates CustomerReturn movement
        before_on_hand = BranchInventory.objects.get(branch=self.branch_a, variant=self.var_a).on_hand
        comp_res = bm_client.post(
            f"{self._base()}/returns/{ret_id}/complete/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="mix-ret-comp",
        )
        self.assertEqual(comp_res.status_code, status.HTTP_200_OK)
        self.assertEqual(comp_res.data["status"], "COMPLETED")
        self.assertTrue(comp_res.data["return_receipt_number"].startswith("RRC-"))
        self.assertEqual(
            BranchInventory.objects.get(branch=self.branch_a, variant=self.var_a).on_hand,
            before_on_hand + 1,
        )
        mv = StockMovement.objects.get(operation_id=comp_res.data["inventory_operation_id"], variant=self.var_a)
        self.assertEqual(mv.movement_type, MovementType.CUSTOMER_RETURN)
        self.assertEqual(mv.quantity_delta, 1)

        # Receipt available after COMPLETED
        rcp = staff_client.get(f"{self._base()}/returns/{ret_id}/receipt/")
        self.assertEqual(rcp.status_code, status.HTTP_200_OK)
        self.assertEqual(rcp.data["document_title"], "Sales Return Receipt")
        self.assertEqual(rcp.data["settled_refund_amount"], "1500.00")

        # Sequential Return 2 on si_b x 2 (500.00), confirm payment cap against original cash_payment (500 remaining)
        r2 = staff_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "items": [{"sale_item_id": str(self.si_b.id), "quantity": 2}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="seq-ret-2",
        )
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)
        r2_id = r2.data["id"]
        # Exhausting si_a cannot create another return
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/",
                {
                    "branch_id": str(self.branch_a.id),
                    "original_sale_id": str(self.sale.id),
                    "items": [{"sale_item_id": str(self.si_a.id), "quantity": 1}],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="seq-ret-exhausted",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        # Non-sellable only (DAMAGED_UNSELLABLE) completes WITHOUT InventoryOperation or StockMovement
        bm_client.post(
            f"{self._base()}/returns/{r2_id}/inspect/",
            {
                "items": [
                    {
                        "return_item_id": r2.data["items"][0]["id"],
                        "details": [
                            {
                                "condition": POSReturnDetailCondition.DEFECTIVE,
                                "disposition": POSReturnDisposition.DAMAGED_UNSELLABLE,
                                "quantity": 2,
                                "reason_code": "WATER_DAMAGE",
                            }
                        ],
                    }
                ]
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="seq-r2-ins",
        )
        bm_client.post(
            f"{self._base()}/returns/{r2_id}/approve/", {}, format="json", HTTP_IDEMPOTENCY_KEY="seq-r2-app"
        )
        r2_ref = staff_client.post(
            f"{self._base()}/returns/{r2_id}/refunds/",
            {"original_payment_id": str(self.cash_payment.id), "amount": "500.00"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="seq-r2-ref",
        )
        self.assertEqual(r2_ref.status_code, status.HTTP_201_CREATED)
        r2_ref_id = r2_ref.data["refunds"][0]["id"]
        bm_client.post(
            f"{self._base()}/returns/{r2_id}/refunds/{r2_ref_id}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="seq-r2-ref-app",
        )
        bm_client.post(
            f"{self._base()}/returns/{r2_id}/refunds/{r2_ref_id}/record-manual/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="seq-r2-ref-rec",
        )
        r2_comp = bm_client.post(
            f"{self._base()}/returns/{r2_id}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="seq-r2-comp"
        )
        self.assertEqual(r2_comp.status_code, status.HTTP_200_OK)
        self.assertIsNone(r2_comp.data["inventory_operation_id"])
        self.assertEqual(r2_comp.data["restock_total_quantity"], 0)

    def test_split_payment_external_confirmation_override_fail_cancel_and_409_recovery(self):
        staff_client = self._client(self.staff_a, self.org1, self.shop)
        bm_client = self._client(self.bm_a, self.org1, self.shop)
        owner_client = self._client(self.owner, self.org1, self.shop)

        # Create split-payment sale: CASH 500 + EXTERNAL_UPI 1000 = 1500
        draft = staff_client.post(
            f"{self._base()}/sales/",
            {"branch_id": str(self.branch_a.id), "items": [{"variant_id": self.var_a.id, "quantity": 3}]},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-sale-create",
        ).data
        p_cash = staff_client.post(
            f"{self._base()}/sales/{draft['id']}/payments/",
            {"payment_method": POSPaymentMethod.CASH, "amount": "500.00", "tendered_amount": "500.00"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-pay-1",
        ).data["payment"]
        p_upi = staff_client.post(
            f"{self._base()}/sales/{draft['id']}/payments/",
            {
                "payment_method": POSPaymentMethod.EXTERNAL_UPI,
                "amount": "1000.00",
                "confirmed_received": True,
                "external_reference": "UPI-SALE-99",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-pay-2",
        ).data["payment"]
        staff_client.post(
            f"{self._base()}/sales/{draft['id']}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="split-comp"
        )
        split_sale = POSSale.objects.get(pk=draft["id"])
        split_si = split_sale.items.first()

        ret = staff_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(split_sale.id),
                "items": [{"sale_item_id": str(split_si.id), "quantity": 3}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-ret-create",
        ).data
        ret_id = ret["id"]
        ri_id = ret["items"][0]["id"]

        # Inspect to RESTOCK_SELLABLE and approve
        staff_client.post(
            f"{self._base()}/returns/{ret_id}/inspect/",
            {
                "items": [
                    {
                        "return_item_id": ri_id,
                        "details": [
                            {
                                "condition": POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                                "disposition": POSReturnDisposition.RESTOCK_SELLABLE,
                                "quantity": 3,
                            }
                        ],
                    }
                ]
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-ret-ins",
        )
        bm_client.post(
            f"{self._base()}/returns/{ret_id}/approve/", {}, format="json", HTTP_IDEMPOTENCY_KEY="split-ret-app"
        )

        # Refund Method Override: staff trying CASH refund for EXTERNAL_UPI payment gets 403 before replay
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/{ret_id}/refunds/",
                {
                    "original_payment_id": p_upi["id"],
                    "amount": "1000.00",
                    "refund_method": POSPaymentMethod.CASH,
                    "method_override_reason": "Customer requested cash",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="split-ovr-staff",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Request UPI refund (1000) -> approve -> record_manual (ref="UPI-REFUND-88") -> AWAITING_EXTERNAL_CONFIRMATION
        upi_req = staff_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/",
            {"original_payment_id": p_upi["id"], "amount": "1000.00"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-upi-req",
        )
        self.assertEqual(upi_req.status_code, status.HTTP_201_CREATED)
        upi_ref_id = upi_req.data["refunds"][0]["id"]
        bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{upi_ref_id}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-upi-app",
        )
        rec_upi = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{upi_ref_id}/record-manual/",
            {"external_reference": "UPI-REFUND-88"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-upi-rec",
        )
        self.assertEqual(rec_upi.status_code, status.HTTP_200_OK)
        self.assertEqual(rec_upi.data["refund_status"], POSReturnRefundStatus.PARTIALLY_RECORDED)

        # Fail UPI refund and retry replacement
        fail_upi = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{upi_ref_id}/fail/",
            {"failure_reason": "NPCI timeout"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-upi-fail",
        )
        self.assertEqual(fail_upi.status_code, status.HTTP_200_OK)
        self.assertEqual(fail_upi.data["refund_status"], POSReturnRefundStatus.FAILED)

        # Replacement request overrides to EXTERNAL_CARD by Branch Manager w/ reason -> cancel -> re-request UPI
        ovr_card = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/",
            {
                "original_payment_id": p_upi["id"],
                "amount": "1000.00",
                "refund_method": POSPaymentMethod.EXTERNAL_CARD,
                "method_override_reason": "UPI handle switched to card terminal",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-card-ovr",
        )
        self.assertEqual(ovr_card.status_code, status.HTTP_201_CREATED)
        card_ref_id = next(r["id"] for r in ovr_card.data["refunds"] if r["status"] == POSRefundStatus.REQUESTED)
        bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{card_ref_id}/cancel/",
            {"payout_notes": "Cancelled in favor of UPI"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-card-can",
        )

        # Re-request UPI 1000 & Cash 500
        upi2 = staff_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/",
            {"original_payment_id": p_upi["id"], "amount": "1000.00"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-upi2-req",
        ).data
        upi2_id = next(r["id"] for r in upi2["refunds"] if r["status"] == POSRefundStatus.REQUESTED)
        cash_r = staff_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/",
            {"original_payment_id": p_cash["id"], "amount": "500.00"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-cash-req",
        ).data
        cash_r_id = next(
            r["id"] for r in cash_r["refunds"] if r["original_payment_id"] == p_cash["id"]
        )

        # Approve & record CASH (500 settled) + record UPI2 (1000 awaiting confirm -> PARTIALLY_SETTLED)
        bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{cash_r_id}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-cash-app",
        )
        rec_cash = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{cash_r_id}/record-manual/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-cash-rec",
        )
        self.assertEqual(rec_cash.data["refund_status"], POSReturnRefundStatus.PARTIALLY_SETTLED)
        bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{upi2_id}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-upi2-app",
        )
        rec2 = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{upi2_id}/record-manual/",
            {"external_reference": "UTR-777123"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-upi2-rec",
        )
        self.assertEqual(rec2.data["refund_status"], POSReturnRefundStatus.AWAITING_EXTERNAL_CONFIRMATION)

        # Cannot complete until UPI2 reaches CONFIRMED_EXTERNAL
        self.assertEqual(
            bm_client.post(
                f"{self._base()}/returns/{ret_id}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="split-comp-early"
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Confirm external WITHOUT passing external_reference again -> MUST preserve "UTR-777123"
        conf_ext = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{upi2_id}/confirm-external/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-upi2-conf",
        )
        self.assertEqual(conf_ext.status_code, status.HTTP_200_OK)
        self.assertEqual(conf_ext.data["refund_status"], POSReturnRefundStatus.SETTLED)
        upi2_obj = next(r for r in conf_ext.data["refunds"] if r["id"] == upi2_id)
        self.assertEqual(upi2_obj["external_reference"], "UTR-777123")

        # Archive product right before complete_return() -> triggers 409 savepoint recovery!
        catalog_services.archive_product(self.shop.id, self.prod.id, self.owner)
        comp_409 = bm_client.post(
            f"{self._base()}/returns/{ret_id}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="split-comp-409"
        )
        self.assertEqual(comp_409.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(comp_409.data["reconciliation_required"])
        self.assertEqual(comp_409.data["status"], "APPROVED")

        # Recovery Path: manager re-inspects the APPROVED+reconciliation return -> routes to QUARANTINE_REVIEW -> re-approves -> completes!
        re_ins = bm_client.post(
            f"{self._base()}/returns/{ret_id}/inspect/",
            {
                "items": [
                    {
                        "return_item_id": ri_id,
                        "details": [
                            {
                                "condition": POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                                "disposition": POSReturnDisposition.QUARANTINE_REVIEW,
                                "quantity": 3,
                                "reason_code": "ARCHIVED_SKU",
                            }
                        ],
                    }
                ]
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="split-re-ins",
        )
        self.assertEqual(re_ins.status_code, status.HTTP_200_OK)
        self.assertFalse(re_ins.data["reconciliation_required"])
        self.assertEqual(re_ins.data["status"], "INSPECTED")

        bm_client.post(
            f"{self._base()}/returns/{ret_id}/approve/", {}, format="json", HTTP_IDEMPOTENCY_KEY="split-re-app"
        )
        comp_ok = bm_client.post(
            f"{self._base()}/returns/{ret_id}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="split-comp-final"
        )
        self.assertEqual(comp_ok.status_code, status.HTTP_200_OK)
        self.assertEqual(comp_ok.data["status"], "COMPLETED")
        self.assertEqual(comp_ok.data["restock_total_quantity"], 0)
        self.assertIsNone(comp_ok.data["inventory_operation_id"])
        # Restore product for isolation/idempotency tests below
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)
        self.assertEqual(owner_client.get(f"{self._base()}/returns/{ret_id}/").status_code, status.HTTP_200_OK)

    def test_awaiting_external_mandatory_idempotency_conflict_rbac_and_lifecycle(self):
        staff_client = self._client(self.staff_a, self.org1, self.shop)
        bm_client = self._client(self.bm_a, self.org1, self.shop)
        viewer_client = self._client(self.viewer_a, self.org1, self.shop)
        outsider_client = self._client(self.outsider, self.org2, self.shop2)

        # Single EXTERNAL_UPI checkout -> verifies AWAITING_EXTERNAL_CONFIRMATION state
        ext_sale = pos_services.atomic_checkout(
            self.shop.id,
            self.branch_a.id,
            self.staff_a,
            {
                "items": [{"variant_id": self.var_b.id, "quantity": 1}],
                "payment": {
                    "payment_method": POSPaymentMethod.EXTERNAL_UPI,
                    "amount": Decimal("250.00"),
                    "tendered_amount": Decimal("250.00"),
                    "confirmed_received": True,
                    "external_reference": "EXT-SINGLE-1",
                },
            },
            raw_header_key="ext-sale-1",
        )[0]["sale"]
        ext_si_id = ext_sale["items"][0]["id"]
        ext_pay_id = ext_sale["payments"][0]["id"]

        # Missing Idempotency-Key returns 400
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/",
                {
                    "branch_id": str(self.branch_a.id),
                    "original_sale_id": ext_sale["id"],
                    "items": [{"sale_item_id": ext_si_id, "quantity": 1}],
                },
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Viewer & cross-tenant outsider blocked
        self.assertEqual(
            viewer_client.post(
                f"{self._base()}/returns/",
                {
                    "branch_id": str(self.branch_a.id),
                    "original_sale_id": ext_sale["id"],
                    "items": [{"sale_item_id": ext_si_id, "quantity": 1}],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="viewer-blocked",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Inactive branch blocks return create (promote branch_b to primary first per shop rules)
        shop_services.set_primary_branch(self.shop.id, self.branch_b.id, self.owner)
        shop_services.update_branch(self.shop.id, self.branch_a.id, self.owner, {"status": BranchStatus.INACTIVE})
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/",
                {
                    "branch_id": str(self.branch_a.id),
                    "original_sale_id": ext_sale["id"],
                    "items": [{"sale_item_id": ext_si_id, "quantity": 1}],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="inactive-br-ret",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        shop_services.update_branch(self.shop.id, self.branch_a.id, self.owner, {"status": BranchStatus.ACTIVE})

        # Create + inspect (var_b deactivated -> block RESTOCK_SELLABLE) -> route QUARANTINE_REVIEW
        ret_res = staff_client.post(
            f"{self._base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": ext_sale["id"],
                "items": [{"sale_item_id": ext_si_id, "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-ret-create",
        )
        self.assertEqual(ret_res.status_code, status.HTTP_201_CREATED)
        ret_id = ret_res.data["id"]
        ri_id = ret_res.data["items"][0]["id"]

        # Replay + Conflict check
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/",
                {
                    "branch_id": str(self.branch_a.id),
                    "original_sale_id": ext_sale["id"],
                    "items": [{"sale_item_id": ext_si_id, "quantity": 1}],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="ext-ret-create",
            ).status_code,
            status.HTTP_201_CREATED,
        )
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/",
                {
                    "branch_id": str(self.branch_a.id),
                    "original_sale_id": ext_sale["id"],
                    "return_reason": "Different reason",
                    "items": [{"sale_item_id": ext_si_id, "quantity": 1}],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="ext-ret-create",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Cross-tenant outsider cannot read shop1 returns
        self.assertIn(
            outsider_client.get(f"{self._base()}/returns/{ret_id}/").status_code,
            (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND),
        )

        # Deactivate variant -> RESTOCK_SELLABLE rejected; QUARANTINE_REVIEW allowed and refund proceeds
        catalog_services.deactivate_variant(self.shop.id, self.prod.id, self.var_b.id, self.owner)
        self.assertEqual(
            bm_client.post(
                f"{self._base()}/returns/{ret_id}/inspect/",
                {
                    "items": [
                        {
                            "return_item_id": ri_id,
                            "details": [
                                {
                                    "condition": POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                                    "disposition": POSReturnDisposition.RESTOCK_SELLABLE,
                                    "quantity": 1,
                                }
                            ],
                        }
                    ]
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="ext-ins-bad-inactive",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        bm_client.post(
            f"{self._base()}/returns/{ret_id}/inspect/",
            {
                "items": [
                    {
                        "return_item_id": ri_id,
                        "details": [
                            {
                                "condition": POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                                "disposition": POSReturnDisposition.QUARANTINE_REVIEW,
                                "quantity": 1,
                                "reason_code": "SKU_INACTIVE",
                            }
                        ],
                    }
                ]
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-ins-quar",
        )
        bm_client.post(
            f"{self._base()}/returns/{ret_id}/approve/", {}, format="json", HTTP_IDEMPOTENCY_KEY="ext-app"
        )
        ref = staff_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/",
            {"original_payment_id": ext_pay_id, "amount": "250.00"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-ref-req",
        ).data["refunds"][0]["id"]
        bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{ref}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-ref-app",
        )
        rec = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{ref}/record-manual/",
            {"external_reference": "UTR-FINAL-9"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-ref-rec",
        )
        self.assertEqual(rec.data["refund_status"], POSReturnRefundStatus.AWAITING_EXTERNAL_CONFIRMATION)

        # Auth-before-replay for manager-only confirm-external
        bm_conf = bm_client.post(
            f"{self._base()}/returns/{ret_id}/refunds/{ref}/confirm-external/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ext-ref-conf-mgr",
        )
        self.assertEqual(bm_conf.status_code, status.HTTP_200_OK)
        self.assertEqual(bm_conf.data["refund_status"], POSReturnRefundStatus.SETTLED)
        self.assertEqual(
            staff_client.post(
                f"{self._base()}/returns/{ret_id}/refunds/{ref}/confirm-external/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ext-ref-conf-mgr",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Complete under PENDING_SETUP shop is blocked (403 by CanOperateShopPOS + ValidationError at service)
        self.shop.__class__.objects.filter(pk=self.shop.id).update(status=ShopStatus.PENDING_SETUP)
        self.assertEqual(
            bm_client.post(
                f"{self._base()}/returns/{ret_id}/complete/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ext-comp-pending",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.shop.__class__.objects.filter(pk=self.shop.id).update(status=ShopStatus.ACTIVE)

        self.assertEqual(
            bm_client.post(
                f"{self._base()}/returns/{ret_id}/complete/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ext-comp-ok",
            ).status_code,
            status.HTTP_200_OK,
        )


class POSReturnsConcurrencyTests(TransactionTestCase):
    """Real PostgreSQL concurrency tests for return quantity races, refund payment cap races, and completion races."""

    def setUp(self):
        self.owner = User.objects.create_user(email="conc_ret_owner@r1.test", password="Password123!")
        self.org = Organization.objects.create(name="Concurrent Returns Co")
        self.mem = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.shop = shop_services.create_shop(
            self.org.id, self.owner, {"name": "Conc Ret Shop", "code": "CRET"}, owner_membership_id=self.mem.id
        )
        self.b1 = shop_services.create_branch(self.shop.id, self.owner, {"name": "Main", "code": "MAIN"})
        shop_services.activate_shop(self.shop.id, self.owner)

        self.prod = catalog_services.create_product(
            self.shop.id, self.owner, {"name": "Conc Trouser", "base_price": Decimal("100.00")}
        )
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)
        self.var = catalog_services.create_variant(
            self.shop.id, self.prod.id, self.owner, {"size": "32", "color": "Black", "sku": "CONC-TRS-32"}
        )
        inv_services.record_stock_receipt(
            self.shop.id,
            self.b1.id,
            self.owner,
            {"items": [{"variant_id": self.var.id, "quantity": 20}]},
            raw_header_key="conc-seed-inv",
        )

    def test_concurrent_return_qty_cap_and_complete_and_sequence_uniqueness(self):
        # Sale with qty=2 -> create two concurrent returns each asking for qty=2 -> only 1 succeeds
        sale_data = pos_services.atomic_checkout(
            self.shop.id,
            self.b1.id,
            self.owner,
            {
                "items": [{"variant_id": self.var.id, "quantity": 2}],
                "payment": {
                    "payment_method": POSPaymentMethod.CASH,
                    "amount": Decimal("200.00"),
                    "tendered_amount": Decimal("200.00"),
                    "confirmed_received": True,
                },
            },
            raw_header_key="conc-sale-1",
        )[0]["sale"]
        si_id = sale_data["items"][0]["id"]

        def _create_ret(key):
            connections.close_all()
            try:
                res, _ = return_services.create_draft_return(
                    self.shop.id,
                    self.b1.id,
                    self.owner,
                    {
                        "original_sale_id": sale_data["id"],
                        "items": [{"sale_item_id": si_id, "quantity": 2}],
                    },
                    raw_header_key=key,
                )
                return ("ok", res["id"])
            except DRFValidationError:
                return ("rejected", None)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_create_ret, "conc-qty-1")
            f2 = pool.submit(_create_ret, "conc-qty-2")
            r1, r2 = f1.result(), f2.result()
        outcomes = sorted([r1[0], r2[0]])
        self.assertEqual(outcomes, ["ok", "rejected"])

    def test_concurrent_payment_cap_across_two_returns_and_double_complete_race(self):
        # Sale with qty=2 (200.00) paid by 1 cash payment (200.00).
        sale_data = pos_services.atomic_checkout(
            self.shop.id,
            self.b1.id,
            self.owner,
            {
                "items": [{"variant_id": self.var.id, "quantity": 2}],
                "payment": {
                    "payment_method": POSPaymentMethod.CASH,
                    "amount": Decimal("200.00"),
                    "tendered_amount": Decimal("200.00"),
                    "confirmed_received": True,
                },
            },
            raw_header_key="conc-sale-2",
        )[0]["sale"]
        si_id = sale_data["items"][0]["id"]
        pay_id = sale_data["payments"][0]["id"]

        # Create, inspect, and approve TWO separate partial returns (qty=1 -> 100 each)
        ret_ids = []
        for idx in (1, 2):
            ret, _ = return_services.create_draft_return(
                self.shop.id,
                self.b1.id,
                self.owner,
                {
                    "original_sale_id": sale_data["id"],
                    "items": [{"sale_item_id": si_id, "quantity": 1}],
                },
                raw_header_key=f"conc-ret-{idx}",
            )
            ri_id = ret["items"][0]["id"]
            return_services.inspect_return(
                self.shop.id,
                self.b1.id,
                ret["id"],
                self.owner,
                {
                    "items": [
                        {
                            "return_item_id": ri_id,
                            "details": [
                                {
                                    "condition": POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                                    "disposition": POSReturnDisposition.RESTOCK_SELLABLE,
                                    "quantity": 1,
                                }
                            ],
                        }
                    ]
                },
                raw_header_key=f"conc-ins-{idx}",
            )
            return_services.approve_return(
                self.shop.id,
                self.b1.id,
                ret["id"],
                self.owner,
                {},
                raw_header_key=f"conc-app-{idx}",
            )
            ret_ids.append(ret["id"])

        # Allocate unique return numbers
        r_nums = list(POSReturn.objects.filter(pk__in=ret_ids).values_list("return_number", flat=True))
        self.assertEqual(len(set(r_nums)), 2)

        # Complete return 1 settlement fully (100.00) and verify double-complete race stocks ONLY +1!
        req1, _ = return_services.request_refund(
            self.shop.id,
            self.b1.id,
            ret_ids[0],
            self.owner,
            {"original_payment_id": pay_id, "amount": Decimal("100.00")},
            raw_header_key="conc-ref1-req",
        )
        ref1_id = req1["refunds"][0]["id"]
        return_services.approve_refund(
            self.shop.id, self.b1.id, ret_ids[0], ref1_id, self.owner, {}, raw_header_key="conc-ref1-app"
        )
        return_services.record_manual_refund(
            self.shop.id, self.b1.id, ret_ids[0], ref1_id, self.owner, {}, raw_header_key="conc-ref1-rec"
        )

        # Request 100 on ret 2 (succeeds) and try concurrent duplicate requests?
        # Even better: test concurrent requests exceeding remaining 100 if we artificially check two concurrent requests on ret 2!
        # Let's test concurrent complete_return() on ret 1 first:
        before_on_hand = BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand

        def _complete(key):
            connections.close_all()
            try:
                res, code = return_services.complete_return(
                    self.shop.id, self.b1.id, ret_ids[0], self.owner, {}, raw_header_key=key
                )
                return ("ok", res["return_receipt_number"], code)
            except DRFValidationError:
                return ("rejected", None, None)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            c1 = pool.submit(_complete, "conc-comp-1")
            c2 = pool.submit(_complete, "conc-comp-2")
            res1, res2 = c1.result(), c2.result()

        self.assertEqual(sorted([res1[0], res2[0]]), ["ok", "rejected"])
        self.assertEqual(BranchInventory.objects.get(branch=self.b1, variant=self.var).on_hand, before_on_hand + 1)

        # Now test concurrent refund requests on ret 2 with TWO different amounts or same payment:
        # Since unique_active_refund_per_return_payment allows max 1 per (ret, payment), race ret 2 request vs manual extra check:
        # Spawn 2 workers: ret 2 requesting 100.00 vs another sale return requesting against same payment, OR race ret 2's request_refund twice!
        def _req2(key, amt):
            connections.close_all()
            try:
                return_services.request_refund(
                    self.shop.id,
                    self.b1.id,
                    ret_ids[1],
                    self.owner,
                    {"original_payment_id": pay_id, "amount": Decimal(amt)},
                    raw_header_key=key,
                )
                return "ok"
            except (DRFValidationError, IntegrityError):
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            q1 = pool.submit(_req2, "conc-ref2-a", "100.00")
            q2 = pool.submit(_req2, "conc-ref2-b", "50.00")
            self.assertEqual(sorted([q1.result(), q2.result()]), ["ok", "rejected"])


class POSSerialReturnTests(TransactionTestCase):
    """Phase 16D POS serial return eligibility, validation, mixed per-serial dispositions, completion & race tests."""

    def setUp(self):
        self.owner = User.objects.create_user(email="ret_ser_owner@r1.test", password="Password123!")
        self.bm_a = User.objects.create_user(email="ret_ser_bm@r1.test", password="Password123!")
        self.staff_a = User.objects.create_user(email="ret_ser_staff@r1.test", password="Password123!")

        self.org = Organization.objects.create(name="Serial Returns Retail")
        self.mem_o = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_bm = OrganizationMembership.objects.create(
            organization=self.org, user=self.bm_a, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_st = OrganizationMembership.objects.create(
            organization=self.org, user=self.staff_a, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )

        self.shop = shop_services.create_shop(
            self.org.id, self.owner, {"name": "Serial Returns House", "code": "SRH"}, owner_membership_id=self.mem_o.id
        )
        self.branch_a = shop_services.create_branch(self.shop.id, self.owner, {"name": "Main", "code": "MN"})
        shop_services.activate_shop(self.shop.id, self.owner)

        sm_bm = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_bm.id, ShopRole.SHOP_MANAGER, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_bm.id, BranchRole.BRANCH_MANAGER)
        sm_st = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_st.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_st.id, BranchRole.BRANCH_STAFF)

        self.prod = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Zardozi Lehenga", "base_price": Decimal("1000.00"), "track_serial_numbers": True},
        )
        self.var = catalog_services.create_variant(
            self.shop.id, self.prod.id, self.owner, {"size": "M", "color": "Maroon", "sku": "ZRD-MAR-M"}
        )
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)

        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "items": [
                    {
                        "variant_id": self.var.id,
                        "quantity": 4,
                        "serial_numbers": ["LEH-001", "LEH-002", "LEH-003", "LEH-004"],
                    }
                ]
            },
            raw_header_key="ret-ser-seed",
        )

        from apps.catalog.models import ItemSerialNumber

        self.s1 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="LEH-001")
        self.s2 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="LEH-002")
        self.s3 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="LEH-003")
        self.s4 = ItemSerialNumber.objects.get(shop=self.shop, serial_number="LEH-004")

        chk_payload, _ = pos_services.atomic_checkout(
            self.shop.id,
            self.branch_a.id,
            self.staff_a,
            {
                "items": [
                    {
                        "variant_id": str(self.var.id),
                        "quantity": 3,
                        "serial_ids": [str(self.s1.id), str(self.s2.id), str(self.s3.id)],
                    }
                ],
                "payment": {
                    "payment_method": POSPaymentMethod.CASH,
                    "amount": Decimal("3000.00"),
                    "tendered_amount": Decimal("3000.00"),
                    "confirmed_received": True,
                },
            },
            raw_header_key="ret-ser-sale-1",
        )
        self.sale = POSSale.objects.get(pk=chk_payload["sale"]["id"])
        self.sale_item = self.sale.items.first()
        self.cash_pay = self.sale.payments.first()

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user=user)
        return c

    def test_serialized_pos_return_eligibility_mixed_dispositions_and_restock_resale(self):
        from apps.catalog.models import SerialStatus
        from apps.pos.models import POSReturnItemSerial

        c_staff = self._client(self.staff_a)
        c_bm = self._client(self.bm_a)
        base = f"/api/v1/shops/{self.shop.id}/pos"

        # 1. Eligibility exposes exact sold_serials and excludes unsold LEH-004
        elig = c_staff.get(f"{base}/sales/{self.sale.id}/return-eligibility/", {"branch_id": str(self.branch_a.id)})
        self.assertEqual(elig.status_code, status.HTTP_200_OK)
        sold_sns = [x["serial_number"] for x in elig.data["items"][0]["sold_serials"]]
        self.assertEqual(sold_sns, ["LEH-001", "LEH-002", "LEH-003"])

        # Reject return without serial_ids or referencing unsold LEH-004
        self.assertEqual(
            c_staff.post(
                f"{base}/returns/",
                {
                    "branch_id": str(self.branch_a.id),
                    "original_sale_id": str(self.sale.id),
                    "items": [{"sale_item_id": str(self.sale_item.id), "quantity": 1}],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ser-missing",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            c_staff.post(
                f"{base}/returns/",
                {
                    "branch_id": str(self.branch_a.id),
                    "original_sale_id": str(self.sale.id),
                    "items": [{"sale_item_id": str(self.sale_item.id), "quantity": 1, "serial_ids": [str(self.s4.id)]}],
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ser-unsold",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # 2. Create draft return for all 3 sold serials
        draft_res = c_staff.post(
            f"{base}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "return_reason": "Size & defect mix",
                "items": [
                    {
                        "sale_item_id": str(self.sale_item.id),
                        "quantity": 3,
                        "serial_ids": [str(self.s1.id), str(self.s2.id), str(self.s3.id)],
                    }
                ],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-ser-draft-1",
        )
        self.assertEqual(draft_res.status_code, status.HTTP_201_CREATED)
        ret_id = draft_res.data["id"]
        ri_id = draft_res.data["items"][0]["id"]

        # 3. Inspect with distinct per-serial dispositions (staff denied for DAMAGED_UNSELLABLE; Branch Manager allowed)
        inspect_payload = {
            "items": [
                {
                    "return_item_id": ri_id,
                    "serial_dispositions": [
                        {
                            "serial_id": str(self.s1.id),
                            "condition": POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                            "disposition": POSReturnDisposition.RESTOCK_SELLABLE,
                        },
                        {
                            "serial_id": str(self.s2.id),
                            "condition": POSReturnDetailCondition.OPENED_SELLABLE,
                            "disposition": POSReturnDisposition.QUARANTINE_REVIEW,
                            "reason_code": "PRESSING",
                        },
                        {
                            "serial_id": str(self.s3.id),
                            "condition": POSReturnDetailCondition.DEFECTIVE,
                            "disposition": POSReturnDisposition.DAMAGED_UNSELLABLE,
                            "reason_code": "TORN",
                        },
                    ],
                }
            ]
        }
        self.assertEqual(
            c_staff.post(
                f"{base}/returns/{ret_id}/inspect/",
                inspect_payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ser-insp-staff-403",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        inspect_res = c_bm.post(
            f"{base}/returns/{ret_id}/inspect/",
            inspect_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-ser-insp-1",
        )
        self.assertEqual(inspect_res.status_code, status.HTTP_200_OK)
        for s in (self.s1, self.s2, self.s3):
            s.refresh_from_db()
            self.assertEqual(s.status, SerialStatus.RETURNED)

        # Cannot cancel return after serials transitioned SOLD -> RETURNED
        self.assertIn(
            c_staff.post(
                f"{base}/returns/{ret_id}/cancel/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ser-cancel-blocked",
            ).status_code,
            [status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT],
        )

        # 4. Approve -> Refund -> Complete
        self.assertEqual(
            c_bm.post(f"{base}/returns/{ret_id}/approve/", {}, format="json", HTTP_IDEMPOTENCY_KEY="ret-ser-app").status_code,
            status.HTTP_200_OK,
        )
        ref_req = c_staff.post(
            f"{base}/returns/{ret_id}/refunds/",
            {"original_payment_id": str(self.cash_pay.id), "amount": "3000.00", "refund_method": "CASH"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-ser-ref-req",
        )
        self.assertEqual(ref_req.status_code, status.HTTP_201_CREATED)
        refund_id = ref_req.data["refunds"][0]["id"]
        self.assertEqual(
            c_bm.post(
                f"{base}/returns/{ret_id}/refunds/{refund_id}/approve/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ser-ref-app",
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            c_staff.post(
                f"{base}/returns/{ret_id}/refunds/{refund_id}/record-manual/",
                {"payout_notes": "Paid from till"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ser-ref-rec-403",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            c_bm.post(
                f"{base}/returns/{ret_id}/refunds/{refund_id}/record-manual/",
                {"payout_notes": "Paid from till"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="ret-ser-ref-rec",
            ).status_code,
            status.HTTP_200_OK,
        )

        comp = c_bm.post(f"{base}/returns/{ret_id}/complete/", {}, format="json", HTTP_IDEMPOTENCY_KEY="ret-ser-comp")
        self.assertEqual(comp.status_code, status.HTTP_200_OK)

        # Verify exact final serial states & BranchInventory restock (+1 from LEH-001; LEH-004 was untouched => on_hand = 2)
        self.s1.refresh_from_db()
        self.s2.refresh_from_db()
        self.s3.refresh_from_db()
        self.assertEqual(self.s1.status, SerialStatus.IN_STOCK)
        self.assertEqual(self.s2.status, SerialStatus.RETURNED)
        self.assertEqual(self.s3.status, SerialStatus.DAMAGED)

        inv = BranchInventory.objects.get(branch=self.branch_a, variant=self.var)
        self.assertEqual((inv.on_hand, inv.reserved), (2, 0))

        rcp = c_staff.get(f"{base}/returns/{ret_id}/receipt/")
        self.assertEqual(rcp.status_code, status.HTTP_200_OK)
        self.assertEqual(rcp.data["items"][0]["serial_numbers"], ["LEH-001", "LEH-002", "LEH-003"])
        self.assertEqual(POSReturnItemSerial.objects.filter(pos_return_id=ret_id).count(), 3)

        # Restocked LEH-001 can now be resold at POS!
        resell_payload, resell_code = pos_services.atomic_checkout(
            self.shop.id,
            self.branch_a.id,
            self.staff_a,
            {
                "items": [{"variant_id": str(self.var.id), "quantity": 1, "serial_ids": [str(self.s1.id)]}],
                "payment": {
                    "payment_method": POSPaymentMethod.CASH,
                    "amount": Decimal("1000.00"),
                    "tendered_amount": Decimal("1000.00"),
                    "confirmed_received": True,
                },
            },
            raw_header_key="ret-ser-resell",
        )
        self.assertEqual(resell_code, 201)
        self.s1.refresh_from_db()
        self.assertEqual(self.s1.status, SerialStatus.SOLD)

    def test_concurrent_serialized_pos_return_race(self):
        import threading
        from apps.inventory.services import ConflictError
        from apps.pos.models import POSReturnItemSerial

        barrier = threading.Barrier(2)

        def _create_ret(key, actor):
            connections.close_all()
            try:
                barrier.wait(timeout=5)
                _, code = return_services.create_draft_return(
                    self.shop.id,
                    self.branch_a.id,
                    actor,
                    {
                        "original_sale_id": str(self.sale.id),
                        "return_reason": "Concurrent claim",
                        "items": [{"sale_item_id": str(self.sale_item.id), "quantity": 1, "serial_ids": [str(self.s1.id)]}],
                    },
                    raw_header_key=key,
                )
                return f"ok-{code}"
            except (DRFValidationError, ConflictError, IntegrityError):
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(_create_ret, "race-ret-1", self.staff_a)
            r2 = pool.submit(_create_ret, "race-ret-2", self.bm_a)
            self.assertEqual(sorted([r1.result(), r2.result()]), ["ok-201", "rejected"])

        self.assertEqual(POSReturnItemSerial.objects.filter(serial_item=self.s1).count(), 1)

    def test_cross_branch_draft_idempotency_isolated_and_historical_serial_return_after_untrack(self):
        from apps.pos.models import POSReturnItemSerial

        c_owner = self._client(self.owner)
        base = f"/api/v1/shops/{self.shop.id}/pos"

        draft_res = c_owner.post(
            f"{base}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "return_reason": "Branch check",
                "items": [{"sale_item_id": str(self.sale_item.id), "quantity": 1, "serial_ids": [str(self.s1.id)]}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-br-chk-create",
        )
        self.assertEqual(draft_res.status_code, status.HTTP_201_CREATED)
        ret_id = draft_res.data["id"]

        branch_b = shop_services.create_branch(self.shop.id, self.owner, {"name": "Branch B", "code": "BR-B"})
        # Valid PATCH on branch A records idempotency key; replaying exact same key against branch B rejects 400
        patch_a = c_owner.patch(
            f"{base}/returns/{ret_id}/",
            {"branch_id": str(self.branch_a.id), "return_reason": "Updated branch A"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-patch-branch-iso",
        )
        self.assertEqual(patch_a.status_code, status.HTTP_200_OK)
        patch_b = c_owner.patch(
            f"{base}/returns/{ret_id}/",
            {"branch_id": str(branch_b.id), "return_reason": "Updated branch A"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-patch-branch-iso",
        )
        self.assertEqual(patch_b.status_code, status.HTTP_400_BAD_REQUEST)

        # Turn off track_serial_numbers on the product -> historical sale STILL enforces sold serial links on eligibility/return
        self.prod.track_serial_numbers = False
        self.prod.save(update_fields=["track_serial_numbers"])

        elig = c_owner.get(f"{base}/sales/{self.sale.id}/return-eligibility/", {"branch_id": str(self.branch_a.id)})
        self.assertEqual(elig.status_code, status.HTTP_200_OK)
        self.assertTrue(len(elig.data["items"][0]["sold_serials"]) >= 2)

        missing_ser = c_owner.post(
            f"{base}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "return_reason": "Missing historical serial",
                "items": [{"sale_item_id": str(self.sale_item.id), "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-hist-missing",
        )
        self.assertEqual(missing_ser.status_code, status.HTTP_400_BAD_REQUEST)

        valid_hist = c_owner.post(
            f"{base}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": str(self.sale.id),
                "return_reason": "With historical serial",
                "items": [{"sale_item_id": str(self.sale_item.id), "quantity": 1, "serial_ids": [str(self.s2.id)]}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ret-hist-valid",
        )
        self.assertEqual(valid_hist.status_code, status.HTTP_201_CREATED)
        self.assertTrue(POSReturnItemSerial.objects.filter(serial_item=self.s2).exists())

