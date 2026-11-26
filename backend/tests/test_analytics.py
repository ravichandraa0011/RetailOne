import csv
import io
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.inventory import services as inv_services
from apps.inventory.models import MovementType
from apps.malls import services as mall_services
from apps.malls.models import Mall, MallFloor, MallLease, MallLeaseStatus, MallStatus, MallUnit, MallUnitStatus
from apps.marketplace import services as mkt_services
from apps.orders import services as order_services
from apps.orders.models import (
    MarketplaceOrder,
    OrderPaymentMethod,
    OrderPaymentStatus,
    ShopOrder,
    ShopOrderItem,
    ShopOrderStatus,
)
from apps.organizations.models import MembershipStatus, Organization, OrganizationMembership, OrganizationRole
from apps.payments.models import (
    LedgerAccountCode,
    LedgerDirection,
    LedgerEntry,
    LedgerTransaction,
    MarketplacePayment,
    MarketplacePaymentStatus,
    MarketplaceRefund,
    MarketplaceRefundStatus,
    PaymentProviderType,
    ShopAllocationStatus,
    ShopPaymentAllocation,
)
from apps.platform_admin.models import PlatformOperator, PlatformOperatorRole
from apps.pos import return_services as pos_return_services
from apps.pos import services as pos_services
from apps.pos.models import (
    POSPaymentMethod,
    POSReturnCondition,
    POSReturnDisposition,
    POSSale,
)
from apps.purchasing import services as purchasing_services
from apps.shops import services as shop_services
from apps.shops.models import BranchAccessScope, BranchRole, ShopRole
from apps.subscriptions import services as sub_services
from apps.subscriptions.models import SubscriptionPlan, SubscriptionStatus

User = get_user_model()
IST_TZ = ZoneInfo("Asia/Kolkata")


class AnalyticsEngineAndAPITests(APITestCase):
    def setUp(self):
        # Platform users
        self.platform_admin = User.objects.create_user(
            email="p13_plat_admin@retailone.test", password="Password123!"
        )
        PlatformOperator.objects.create(
            user=self.platform_admin,
            role=PlatformOperatorRole.PLATFORM_ADMIN,
            is_active=True,
        )
        self.platform_reviewer = User.objects.create_user(
            email="p13_plat_reviewer@retailone.test", password="Password123!"
        )
        PlatformOperator.objects.create(
            user=self.platform_reviewer,
            role=PlatformOperatorRole.COMPLIANCE_REVIEWER,
            is_active=True,
        )
        self.inactive_platform_op = User.objects.create_user(
            email="p13_plat_inactive@retailone.test", password="Password123!", is_superuser=True
        )
        PlatformOperator.objects.create(
            user=self.inactive_platform_op,
            role=PlatformOperatorRole.PLATFORM_ADMIN,
            is_active=False,
        )

        # Shop org & members
        self.owner = User.objects.create_user(email="p13_owner@r1.test", password="Password123!")
        self.staff_a = User.objects.create_user(email="p13_staff_a@r1.test", password="Password123!")
        self.viewer_all = User.objects.create_user(email="p13_viewer_all@r1.test", password="Password123!")
        self.bm_a = User.objects.create_user(email="p13_bm_a@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="p13_outsider@r2.test", password="Password123!")
        self.buyer = User.objects.create_user(
            email="p13_buyer_secret@buyer.test",
            password="Password123!",
            first_name="Priya",
            last_name="Nair",
            phone_number="+919876543210",
        )

        self.org = Organization.objects.create(name="P13 Fashion Co")
        self.mem_owner = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff_a = OrganizationMembership.objects.create(
            organization=self.org, user=self.staff_a, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_viewer = OrganizationMembership.objects.create(
            organization=self.org, user=self.viewer_all, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )
        self.mem_bm_a = OrganizationMembership.objects.create(
            organization=self.org, user=self.bm_a, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )

        self.org_other = Organization.objects.create(name="P13 Competitor Org")
        self.mem_outsider = OrganizationMembership.objects.create(
            organization=self.org_other,
            user=self.outsider,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )

        # Subscriptions & Plans
        self.plan_growth = SubscriptionPlan.objects.create(
            code="GROWTH", name="Growth Tier", max_shops=5, max_branches=15, max_malls=2
        )
        self.plan_starter = SubscriptionPlan.objects.create(
            code="STARTER", name="Starter Tier", max_shops=1, max_branches=2, max_malls=0
        )
        sub_services.assign_organization_subscription(
            self.org.id,
            self.platform_admin,
            {
                "plan_id": self.plan_growth.id,
                "status": SubscriptionStatus.ACTIVE,
                "start_date": timezone.localdate(),
                "reason": "Initial growth tier assignment",
            },
        )
        # org_other remains unsubscribed

        # Shop & Branches
        self.shop = shop_services.create_shop(
            self.org.id,
            self.owner,
            {"name": "P13 Silk Studio", "code": "P13S", "is_marketplace_enabled": True},
            owner_membership_id=self.mem_owner.id,
        )
        self.branch_a = shop_services.create_branch(
            self.shop.id,
            self.owner,
            {"name": "Indiranagar Flagship", "code": "IND", "is_primary": True},
        )
        self.branch_b = shop_services.create_branch(
            self.shop.id,
            self.owner,
            {"name": "Jayanagar Outlet", "code": "JAY"},
        )
        shop_services.activate_shop(self.shop.id, self.owner)

        self.shop_other = shop_services.create_shop(
            self.org_other.id,
            self.outsider,
            {"name": "Competitor Shop", "code": "CMP"},
            owner_membership_id=self.mem_outsider.id,
        )
        self.branch_other = shop_services.create_branch(
            self.shop_other.id, self.outsider, {"name": "Competitor Main", "code": "CMP1"}
        )
        shop_services.activate_shop(self.shop_other.id, self.outsider)

        sm_staff_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_a.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(
            self.shop.id, self.branch_a.id, self.owner, sm_staff_a.id, BranchRole.BRANCH_STAFF
        )
        sm_bm_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_bm_a.id, ShopRole.SHOP_MANAGER, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(
            self.shop.id, self.branch_a.id, self.owner, sm_bm_a.id, BranchRole.BRANCH_MANAGER
        )
        shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_viewer.id, ShopRole.SHOP_VIEWER, BranchAccessScope.ALL_BRANCHES
        )

        # Catalog products (include formula-like product name on p3 to test CSV sanitization)
        self.p1 = catalog_services.create_product(
            self.shop.id, self.owner, {"name": "Linen Shirt", "product_code": "P13LSH", "base_price": "1000.00"}
        )
        self.v1 = catalog_services.create_variant(
            self.shop.id, self.p1.id, self.owner, {"size": "M", "color": "White", "sku": "P13-LSH-M"}
        )
        self.v2 = catalog_services.create_variant(
            self.shop.id,
            self.p1.id,
            self.owner,
            {"size": "L", "color": "Blue", "sku": "P13-LSH-L", "price_override": "1200.00"},
        )
        catalog_services.activate_product(self.shop.id, self.p1.id, self.owner)

        self.p2 = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "=SUM(1,2) Malicious Hoodie", "product_code": "P13MAL", "base_price": "500.00"},
        )
        self.v_zero = catalog_services.create_variant(
            self.shop.id, self.p2.id, self.owner, {"size": "S", "color": "Black", "sku": "P13-MAL-S"}
        )
        catalog_services.activate_product(self.shop.id, self.p2.id, self.owner)

        # Supplier + Cost Price + Purchasing
        self.supplier, _ = purchasing_services.create_supplier(
            self.shop.id,
            self.owner,
            {"name": "Kaveri Mills", "supplier_code": "KAV1", "idempotency_key": "p13-sup-1"},
        )
        purchasing_services.upsert_supplier_product(
            self.shop.id,
            self.supplier["id"],
            self.owner,
            {
                "variant_id": self.v1.id,
                "last_cost_price": "400.00",
                "is_preferred": True,
                "idempotency_key": "p13-sp-v1",
            },
        )
        purchasing_services.upsert_supplier_product(
            self.shop.id,
            self.supplier["id"],
            self.owner,
            {
                "variant_id": self.v2.id,
                "last_cost_price": "500.00",
                "is_preferred": True,
                "idempotency_key": "p13-sp-v2",
            },
        )

        # Create PO & receive stock into Branch A: 10 x v1 @ 400 = 4000, 3 x v2 @ 500 = 1500 -> PO total 5500
        po_payload, _ = purchasing_services.create_purchase_order(
            self.shop.id,
            self.owner,
            {
                "supplier_id": self.supplier["id"],
                "destination_branch_id": self.branch_a.id,
                "items": [
                    {"variant_id": self.v1.id, "ordered_quantity": 10, "unit_cost": "400.00"},
                    {"variant_id": self.v2.id, "ordered_quantity": 3, "unit_cost": "500.00"},
                ],
                "idempotency_key": "p13-po-create-1",
            },
        )
        po_id = po_payload["id"]
        purchasing_services.submit_purchase_order(
            self.shop.id, po_id, self.owner, raw_header_key="p13-po-sub-1"
        )
        purchasing_services.approve_purchase_order(
            self.shop.id, po_id, self.owner, raw_header_key="p13-po-app-1"
        )
        po_item_by_variant = {item["variant"]: item["id"] for item in po_payload["items"]}
        po_approved, _ = purchasing_services.receive_purchase_order(
            self.shop.id,
            po_id,
            self.owner,
            {
                "supplier_invoice_number": "INV-P13-01",
                "items": [
                    {
                        "purchase_order_item_id": po_item_by_variant[str(self.v1.id)],
                        "accepted_quantity": 10,
                    },
                    {
                        "purchase_order_item_id": po_item_by_variant[str(self.v2.id)],
                        "accepted_quantity": 3,
                    },
                ],
            },
            raw_header_key="p13-po-rec-1",
        )
        # Seed opening stock on Branch B: 6 x v1
        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_b.id,
            self.owner,
            {
                "receipt_type": MovementType.OPENING_STOCK,
                "items": [{"variant_id": str(self.v1.id), "quantity": 6}],
            },
            raw_header_key="p13-open-b",
        )

        # POS sales:
        # 1) Branch A Cash sale: 2 x v1 = 2000.00
        sale_a1_checkout, _ = pos_services.atomic_checkout(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "items": [{"variant_id": self.v1.id, "quantity": 2}],
                "payment": {"payment_method": POSPaymentMethod.CASH, "tendered_amount": "2000.00"},
            },
            raw_header_key="p13-pos-a1",
        )
        sale_a1 = sale_a1_checkout["sale"]
        # 2) Branch A External UPI sale: 1 x v2 = 1200.00
        pos_services.atomic_checkout(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "items": [{"variant_id": self.v2.id, "quantity": 1}],
                "payment": {
                    "payment_method": POSPaymentMethod.EXTERNAL_UPI,
                    "amount": "1200.00",
                    "tendered_amount": "1200.00",
                    "confirmed_received": True,
                    "external_reference": "UPI-REF-991",
                },
            },
            raw_header_key="p13-pos-a2",
        )
        # Cancelled POS draft (must NEVER be counted in completed sales revenue)
        draft_cancel, _ = pos_services.create_draft_sale(
            self.shop.id,
            self.owner,
            {
                "branch_id": self.branch_a.id,
                "items": [{"variant_id": self.v1.id, "quantity": 1}],
            },
            raw_header_key="p13-pos-draft-cancel",
        )
        pos_services.cancel_draft_sale(
            self.shop.id,
            draft_cancel["id"],
            self.owner,
            {"reason": "Customer changed mind"},
            raw_header_key="p13-pos-cancel-exec",
        )
        # Branch B Cash sale: 2 x v1 = 2000.00
        pos_services.atomic_checkout(
            self.shop.id,
            self.branch_b.id,
            self.owner,
            {
                "items": [{"variant_id": self.v1.id, "quantity": 2}],
                "payment": {"payment_method": POSPaymentMethod.CASH, "tendered_amount": "2500.00"},
            },
            raw_header_key="p13-pos-b1",
        )

        # Complete a POS return on sale_a1 (1 x v1 returned -> 1000.00 settled cash refund)
        ret_a1, _ = pos_return_services.create_draft_return(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "original_sale_id": sale_a1["id"],
                "return_reason": "Size fit issue",
                "items": [
                    {"sale_item_id": sale_a1["items"][0]["id"], "quantity": 1}
                ],
            },
            raw_header_key="p13-ret-create",
        )
        pos_return_services.inspect_return(
            self.shop.id,
            self.branch_a.id,
            ret_a1["id"],
            self.owner,
            {
                "items": [
                    {
                        "return_item_id": ret_a1["items"][0]["id"],
                        "details": [
                            {
                                "condition": POSReturnCondition.NEW_UNWORN_TAGGED,
                                "disposition": POSReturnDisposition.RESTOCK_SELLABLE,
                                "quantity": 1,
                            }
                        ],
                    }
                ],
            },
            raw_header_key="p13-ret-inspect",
        )
        pos_return_services.approve_return(
            self.shop.id,
            self.branch_a.id,
            ret_a1["id"],
            self.owner,
            {},
            raw_header_key="p13-ret-approve",
        )
        orig_pay_id = sale_a1["payments"][0]["id"]
        ret_with_ref, _ = pos_return_services.request_refund(
            self.shop.id,
            self.branch_a.id,
            ret_a1["id"],
            self.owner,
            {
                "original_payment_id": orig_pay_id,
                "refund_method": POSPaymentMethod.CASH,
                "amount": "1000.00",
            },
            raw_header_key="p13-ref-req",
        )
        pos_refund_id = ret_with_ref["refunds"][0]["id"]
        pos_return_services.approve_refund(
            self.shop.id,
            self.branch_a.id,
            ret_a1["id"],
            pos_refund_id,
            self.owner,
            {},
            raw_header_key="p13-ref-app",
        )
        pos_return_services.record_manual_refund(
            self.shop.id,
            self.branch_a.id,
            ret_a1["id"],
            pos_refund_id,
            self.owner,
            {},
            raw_header_key="p13-ref-rec",
        )
        pos_return_services.complete_return(
            self.shop.id,
            self.branch_a.id,
            ret_a1["id"],
            self.owner,
            {},
            raw_header_key="p13-ret-comp",
        )

        # Marketplace listing + orders (Branch A is primary fulfillment branch)
        listing = mkt_services.create_marketplace_listing(
            self.shop.id,
            self.owner,
            {
                "product_id": self.p1.id,
                "variant_offers": [{"variant_id": self.v1.id}, {"variant_id": self.v2.id}],
            },
        )
        mkt_services.transition_marketplace_listing_status(
            self.shop.id, listing.id, self.owner, "PUBLISHED"
        )
        offer_v1 = listing.variant_offers.get(variant=self.v1)
        offer_v2 = listing.variant_offers.get(variant=self.v2)

        # Seed Marketplace online prepaid completed order (2 x v1 = 2000.00) + cancelled order (1 x v2 = 1200.00)
        mkt_order_ok = MarketplaceOrder.objects.create(
            order_number="MKT-P13-001",
            buyer=self.buyer,
            payment_method_summary=OrderPaymentMethod.ONLINE_PREPAID,
            payment_status=OrderPaymentStatus.PAID,
            subtotal_amount=Decimal("2000.00"),
            total_amount=Decimal("2000.00"),
            buyer_name="Priya Nair",
            buyer_email="p13_buyer_secret@buyer.test",
            buyer_phone="+919876543210",
            status="COMPLETED",
        )
        so_ok = ShopOrder.objects.create(
            marketplace_order=mkt_order_ok,
            shop=self.shop,
            fulfillment_branch=self.branch_a,
            order_number="SHP-P13-001",
            fulfillment_type="DELIVERY",
            payment_method=OrderPaymentMethod.ONLINE_PREPAID,
            payment_status=OrderPaymentStatus.PAID,
            status=ShopOrderStatus.COMPLETED,
            shop_name_snapshot=self.shop.name,
            branch_name_snapshot=self.branch_a.name,
            branch_code_snapshot=self.branch_a.code,
            subtotal_amount=Decimal("2000.00"),
            total_amount=Decimal("2000.00"),
            completed_at=timezone.now(),
        )
        ShopOrderItem.objects.create(
            shop_order=so_ok,
            listing_variant=offer_v1,
            variant=self.v1,
            allocated_branch=self.branch_a,
            product_name_snapshot=self.p1.name,
            sku_snapshot=self.v1.sku,
            size_snapshot=self.v1.size,
            color_snapshot=self.v1.color,
            unit_price=Decimal("1000.00"),
            quantity=2,
            reserved_quantity=0,
            line_total=Decimal("2000.00"),
        )
        pay_ok = MarketplacePayment.objects.create(
            payment_number="PAY-P13-001",
            marketplace_order=mkt_order_ok,
            buyer=self.buyer,
            provider=PaymentProviderType.SANDBOX_MOCK,
            amount=Decimal("2000.00"),
            captured_amount=Decimal("2000.00"),
            refunded_amount=Decimal("200.00"),
            status=MarketplacePaymentStatus.PARTIALLY_REFUNDED,
        )
        ShopPaymentAllocation.objects.create(
            marketplace_payment=pay_ok,
            shop_order=so_ok,
            shop=self.shop,
            gross_amount=Decimal("2000.00"),
            commission_bps_applied=500,
            platform_fee_amount=Decimal("100.00"),
            net_seller_amount=Decimal("1900.00"),
            refunded_amount=Decimal("200.00"),
            status=ShopAllocationStatus.ALLOCATED,
            allocated_at=timezone.now(),
        )
        MarketplaceRefund.objects.create(
            refund_number="REF-P13-001",
            marketplace_payment=pay_ok,
            marketplace_order=mkt_order_ok,
            shop_order=so_ok,
            shop=self.shop,
            provider=PaymentProviderType.SANDBOX_MOCK,
            amount=Decimal("200.00"),
            status=MarketplaceRefundStatus.PROCESSED,
            reason="Partial goodwill adjustment",
            requested_by=self.buyer,
            approved_by=self.owner,
            approved_at=timezone.now(),
            processed_at=timezone.now(),
        )
        ltx = LedgerTransaction.objects.create(
            idempotency_key="p13-ledger-comm-1",
            reference_type="MARKETPLACE_PAYMENT",
            reference_id=pay_ok.id,
            description="Commission test entry",
        )
        LedgerEntry.objects.create(
            transaction=ltx,
            shop=self.shop,
            account_code=LedgerAccountCode.PLATFORM_COMMISSION,
            direction=LedgerDirection.CREDIT,
            amount=Decimal("100.00"),
        )
        LedgerEntry.objects.create(
            transaction=ltx,
            shop=self.shop,
            account_code=LedgerAccountCode.PA_ESCROW_CONTROL,
            direction=LedgerDirection.DEBIT,
            amount=Decimal("100.00"),
        )

        # Cancelled order (excluded from non_cancelled GMV & shop order revenue)
        mkt_order_cancel = MarketplaceOrder.objects.create(
            order_number="MKT-P13-002",
            buyer=self.buyer,
            payment_method_summary=OrderPaymentMethod.CASH_ON_DELIVERY,
            payment_status=OrderPaymentStatus.UNPAID,
            subtotal_amount=Decimal("1200.00"),
            total_amount=Decimal("1200.00"),
            buyer_name="Priya Nair",
            buyer_email="p13_buyer_secret@buyer.test",
            buyer_phone="+919876543210",
            status="CANCELLED",
        )
        so_cancel = ShopOrder.objects.create(
            marketplace_order=mkt_order_cancel,
            shop=self.shop,
            fulfillment_branch=self.branch_a,
            order_number="SHP-P13-002",
            fulfillment_type="DELIVERY",
            payment_method=OrderPaymentMethod.CASH_ON_DELIVERY,
            payment_status=OrderPaymentStatus.UNPAID,
            status=ShopOrderStatus.CANCELLED_BY_BUYER,
            shop_name_snapshot=self.shop.name,
            branch_name_snapshot=self.branch_a.name,
            branch_code_snapshot=self.branch_a.code,
            subtotal_amount=Decimal("1200.00"),
            total_amount=Decimal("1200.00"),
            cancelled_at=timezone.now(),
        )
        ShopOrderItem.objects.create(
            shop_order=so_cancel,
            listing_variant=offer_v2,
            variant=self.v2,
            allocated_branch=self.branch_a,
            product_name_snapshot=self.p1.name,
            sku_snapshot=self.v2.sku,
            size_snapshot=self.v2.size,
            color_snapshot=self.v2.color,
            unit_price=Decimal("1200.00"),
            quantity=1,
            reserved_quantity=0,
            line_total=Decimal("1200.00"),
        )

        # Mall topology & expiring leases
        self.mall_org = Organization.objects.create(name="P13 Atrium Mall Holdings")
        self.mall_owner = User.objects.create_user(email="p13_mall_owner@r1.test", password="Password123!")
        self.mall_leasing_mgr = User.objects.create_user(
            email="p13_mall_leasing@r1.test", password="Password123!"
        )
        OrganizationMembership.objects.create(
            organization=self.mall_org,
            user=self.mall_owner,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        mem_mlm = OrganizationMembership.objects.create(
            organization=self.mall_org,
            user=self.mall_leasing_mgr,
            role=OrganizationRole.MANAGER,
            status=MembershipStatus.ACTIVE,
        )
        self.mall = mall_services.create_mall(
            self.mall_owner,
            {"organization_id": self.mall_org.id, "name": "Atrium Galleria", "code": "ATG"},
        )
        self.mall.status = MallStatus.ACTIVE
        self.mall.save(update_fields=["status"])
        self.floor_g = MallFloor.objects.create(mall=self.mall, code="G", name="Ground", level_order=0)
        self.floor_1 = MallFloor.objects.create(mall=self.mall, code="F1", name="First", level_order=1)
        self.unit_g1 = MallUnit.objects.create(
            mall=self.mall,
            floor=self.floor_g,
            unit_number="G-101",
            zone_label="Luxury",
            area_sqft=Decimal("1000.00"),
            status=MallUnitStatus.OCCUPIED,
        )
        self.unit_g2 = MallUnit.objects.create(
            mall=self.mall,
            floor=self.floor_g,
            unit_number="G-102",
            zone_label="Luxury",
            area_sqft=Decimal("500.00"),
            status=MallUnitStatus.VACANT,
        )
        self.unit_f1 = MallUnit.objects.create(
            mall=self.mall,
            floor=self.floor_1,
            unit_number="F1-201",
            zone_label="+PromoZone",
            area_sqft=Decimal("500.00"),
            status=MallUnitStatus.MAINTENANCE,
        )
        today_ist = datetime.now(IST_TZ).date()
        self.lease_expiring = MallLease.objects.create(
            lease_number="LSE-P13-001",
            mall=self.mall,
            unit=self.unit_g1,
            shop=self.shop,
            branch=self.branch_a,
            status=MallLeaseStatus.ACTIVE,
            start_date=today_ist - timedelta(days=300),
            end_date=today_ist + timedelta(days=20),
            directory_name_snapshot="=SilkStudioAnchor",
        )
        from apps.malls.models import MallMembership, MallMembershipStatus, MallRole

        MallMembership.objects.create(
            mall=self.mall,
            organization_membership=mem_mlm,
            role=MallRole.LEASING_MANAGER,
            status=MallMembershipStatus.ACTIVE,
        )

    def _client(self, user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user=user)
        return client

    def test_shop_analytics_end_to_end_accuracy_and_role_redaction(self):
        # Owner gets complete omnichannel analytics including purchasing and cost valuation
        owner_client = self._client(self.owner)
        url = f"/api/v1/shops/{self.shop.id}/analytics/"
        res = owner_client.get(url)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.data

        # POS completed sales: 2000 (Branch A cash) + 1200 (Branch A UPI) + 2000 (Branch B cash) = 5200.00
        # Returned cash refund: 1000.00; Cancelled draft excluded
        self.assertEqual(data["pos"]["completed_sales_count"], 3)
        self.assertEqual(data["pos"]["units_sold"], 5)
        self.assertEqual(data["pos"]["completed_sales_amount"], "5200.00")
        self.assertEqual(data["pos"]["cancelled_sales_count"], 1)
        self.assertEqual(data["pos"]["returns"]["completed_returns_count"], 1)
        self.assertEqual(data["pos"]["returns"]["returned_units"], 1)
        self.assertEqual(data["pos"]["returns"]["settled_refund_amount"], "1000.00")

        # POS payment method breakdown sums to 5200.00 (CASH=4000, EXTERNAL_UPI=1200)
        pay_map = {p["payment_method"]: p["total_amount"] for p in data["pos"]["payment_methods"]}
        self.assertEqual(pay_map, {"CASH": "4000.00", "EXTERNAL_UPI": "1200.00"})

        # Marketplace orders: 1 completed (2000.00), 1 cancelled (1200.00 excluded from gross/realized), 200.00 refund
        self.assertEqual(data["marketplace"]["total_orders_count"], 2)
        self.assertEqual(data["marketplace"]["non_cancelled_orders_count"], 1)
        self.assertEqual(data["marketplace"]["non_cancelled_orders_amount"], "2000.00")
        self.assertEqual(data["marketplace"]["cancelled_orders_count"], 1)
        self.assertEqual(data["marketplace"]["refunds"]["processed_refund_amount"], "200.00")
        self.assertEqual(data["marketplace"]["allocations"]["platform_fee_amount"], "100.00")

        # Combined overview: gross = 5200 + 2000 = 7200.00; refunds = 1000 + 200 = 1200.00; net = 6000.00
        self.assertEqual(data["overview"]["gross_sales_amount"], "7200.00")
        self.assertEqual(data["overview"]["total_refunds_amount"], "1200.00")
        self.assertEqual(data["overview"]["net_sales_amount"], "6000.00")
        self.assertEqual(data["overview"]["total_transactions_count"], 4)

        # Top products: v1 has 4 POS units (4000) + 2 Mkt units (2000) = 6 units / 6000.00; v2 = 1 / 1200.00
        top = data["top_products"]
        self.assertEqual(top[0]["sku"], "P13-LSH-M")
        self.assertEqual(top[0]["total_units_sold"], 6)
        self.assertEqual(top[0]["total_revenue_amount"], "6000.00")
        self.assertEqual(top[1]["sku"], "P13-LSH-L")
        self.assertEqual(top[1]["total_units_sold"], 1)

        # Inventory across both branches:
        # v1 received 10 + 6 = 16, sold POS (2+2=4), returned +1 -> 13 on_hand
        # v2 received 3, sold POS 1 -> 2 on_hand
        # v_zero = 0 on_hand (out of stock!)
        inv = data["inventory"]
        self.assertEqual(inv["total_tracked_variants"], 3)
        self.assertEqual(inv["total_on_hand_units"], 15)
        self.assertEqual(inv["out_of_stock_variants_count"], 1)  # v_zero (0)
        self.assertEqual(inv["low_stock_variants_count"], 1)  # v2 (2 <= 5)
        self.assertEqual(inv["in_stock_variants_count"], 1)  # v1 (13 > 5)
        # Retail valuation: 13*1000 + 2*1200 = 15400.00
        self.assertEqual(inv["retail_valuation_amount"], "15400.00")
        # Cost valuation visible to owner: 13*400 + 2*500 = 6200.00
        self.assertEqual(inv["cost_valuation_amount"], "6200.00")

        # Purchasing spend visible to owner: PO=5500.00, GRN accepted=5500.00
        self.assertTrue(data["scope"]["can_view_cost_data"])
        self.assertEqual(data["purchasing"]["committed_spend_amount"], "5500.00")
        self.assertEqual(data["purchasing"]["receipts_accepted_value_amount"], "5500.00")

        # Shop Viewer has cost_valuation, item unit costs, allocations, and purchasing strictly redacted!
        viewer_res = self._client(self.viewer_all).get(url)
        self.assertEqual(viewer_res.status_code, status.HTTP_200_OK)
        v_data = viewer_res.data
        self.assertFalse(v_data["scope"]["can_view_cost_data"])
        self.assertIsNone(v_data["inventory"]["cost_valuation_amount"])
        self.assertIsNone(v_data["inventory"]["costed_variants_count"])
        self.assertIsNone(v_data["purchasing"])
        self.assertIsNone(v_data["marketplace"]["allocations"])
        for row in v_data["inventory"]["low_stock_items"]:
            self.assertNotIn("estimated_unit_cost", row)
            self.assertNotIn("cost_valuation_amount", row)

    def test_shop_branch_isolation_and_cross_tenant_denial(self):
        # Assigned branch staff (branch_a only) sees only Branch A numbers (not Branch B 2000 POS / 6 v1 stock)
        staff_client = self._client(self.staff_a)
        res = staff_client.get(f"/api/v1/shops/{self.shop.id}/analytics/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["pos"]["completed_sales_amount"], "3200.00")
        self.assertEqual(res.data["pos"]["completed_sales_count"], 2)
        self.assertFalse(res.data["scope"]["can_view_cost_data"])
        self.assertIsNone(res.data["purchasing"])

        # Querying forbidden branch_b returns 403
        res_forbidden_br = staff_client.get(
            f"/api/v1/shops/{self.shop.id}/analytics/", {"branch": str(self.branch_b.id)}
        )
        self.assertEqual(res_forbidden_br.status_code, status.HTTP_403_FORBIDDEN)

        # Assigned Branch Manager on Branch A filtering branch_a sees Branch A costs & purchasing
        bm_client = self._client(self.bm_a)
        res_bm = bm_client.get(
            f"/api/v1/shops/{self.shop.id}/analytics/", {"branch": str(self.branch_a.id)}
        )
        self.assertEqual(res_bm.status_code, status.HTTP_200_OK)
        self.assertTrue(res_bm.data["scope"]["can_view_cost_data"])
        self.assertEqual(res_bm.data["purchasing"]["committed_spend_amount"], "5500.00")

        # Cross-tenant outsider and unauthenticated rejected
        self.assertEqual(
            self._client(self.outsider).get(f"/api/v1/shops/{self.shop.id}/analytics/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._client().get(f"/api/v1/shops/{self.shop.id}/analytics/").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_asia_kolkata_timezone_and_date_validation(self):
        # Backdate one completed POS sale to yesterday 23:55 IST (18:25 UTC)
        # Note: UTC date is still yesterday for 18:25 UTC, wait: 18:40 UTC = 00:10 IST NEXT day!
        # Let's test 2026-06-10 18:45 UTC == 2026-06-11 00:15 IST!
        sale = POSSale.objects.filter(shop=self.shop, branch=self.branch_b).first()
        ts_utc = datetime(2026, 6, 10, 18, 45, tzinfo=ZoneInfo("UTC"))
        POSSale.objects.filter(pk=sale.pk).update(completed_at=ts_utc)

        client = self._client(self.owner)
        # Querying IST date 2026-06-11 MUST include this sale; 2026-06-10 must NOT!
        res_june10 = client.get(
            f"/api/v1/shops/{self.shop.id}/analytics/",
            {"date_from": "2026-06-10", "date_to": "2026-06-10"},
        )
        res_june11 = client.get(
            f"/api/v1/shops/{self.shop.id}/analytics/",
            {"date_from": "2026-06-11", "date_to": "2026-06-11"},
        )
        self.assertEqual(res_june10.status_code, status.HTTP_200_OK)
        self.assertEqual(res_june10.data["pos"]["completed_sales_count"], 0)
        self.assertEqual(res_june11.status_code, status.HTTP_200_OK)
        self.assertEqual(res_june11.data["pos"]["completed_sales_count"], 1)

        # Invalid date format, inverted range, > 366 days range, bad branch UUID -> 400
        self.assertEqual(
            client.get(
                f"/api/v1/shops/{self.shop.id}/analytics/", {"date_from": "11-06-2026"}
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.get(
                f"/api/v1/shops/{self.shop.id}/analytics/",
                {"date_from": "2026-06-15", "date_to": "2026-06-10"},
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.get(
                f"/api/v1/shops/{self.shop.id}/analytics/",
                {"date_from": "2025-01-01", "date_to": "2026-06-01"},
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.get(
                f"/api/v1/shops/{self.shop.id}/analytics/", {"branch": "not-a-uuid"}
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_mall_analytics_and_strict_adr04_privacy(self):
        # Shop owner (not a Mall member) is denied Mall analytics
        self.assertEqual(
            self._client(self.owner).get(f"/api/v1/malls/{self.mall.id}/analytics/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        client = self._client(self.mall_leasing_mgr)
        res = client.get(f"/api/v1/malls/{self.mall.id}/analytics/", {"expiring_days": "30"})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.data

        occ = data["occupancy_overview"]
        self.assertEqual(occ["total_units"], 3)
        self.assertEqual(occ["occupied_units"], 1)
        self.assertEqual(occ["vacant_units"], 1)
        self.assertEqual(occ["maintenance_units"], 1)
        self.assertEqual(occ["total_area_sqft"], "2000.00")
        self.assertEqual(occ["occupied_area_sqft"], "1000.00")
        self.assertEqual(occ["area_occupancy_rate_pct"], 50.0)
        self.assertEqual(data["lease_pipeline"]["participating_shops_count"], 1)
        self.assertEqual(data["expiring_leases"]["count"], 1)
        self.assertEqual(data["expiring_leases"]["items"][0]["lease_number"], "LSE-P13-001")

        # Floor & zone breakdowns match totals
        floors_by_code = {f["floor_code"]: f for f in data["floor_breakdown"]}
        self.assertEqual(floors_by_code["G"]["total_units"], 2)
        self.assertEqual(floors_by_code["F1"]["maintenance_units"], 1)
        zones = {z["zone_label"]: z for z in data["zone_breakdown"]}
        self.assertEqual(zones["Luxury"]["occupied_units"], 1)
        self.assertEqual(zones["+PromoZone"]["total_units"], 1)

        # ADR-04 strict isolation: zero shop sales, cost prices, inventory, or customer info anywhere in payload
        raw_json = json.dumps(data).lower()
        for forbidden_term in (
            "cost_valuation",
            "estimated_unit_cost",
            "completed_sales_amount",
            "on_hand",
            "buyer",
            "p13_buyer_secret",
            "5200.00",
            "last_cost_price",
        ):
            self.assertNotIn(forbidden_term, raw_json)

    def test_platform_analytics_rbac_metrics_and_no_pii_leak(self):
        # Non-operators and inactive operators rejected
        self.assertEqual(
            self._client(self.owner).get("/api/v1/platform/analytics/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._client(self.inactive_platform_op).get("/api/v1/platform/analytics/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Compliance reviewer can read aggregate analytics
        res = self._client(self.platform_reviewer).get("/api/v1/platform/analytics/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.data

        self.assertGreaterEqual(data["tenant_growth"]["organizations"]["total"], 3)
        self.assertGreaterEqual(data["tenant_growth"]["shops"]["total"], 2)
        self.assertGreaterEqual(data["tenant_growth"]["malls"]["total"], 1)

        subs = data["subscriptions"]
        self.assertEqual(subs["status_distribution"]["ACTIVE"], 1)
        self.assertGreaterEqual(subs["unsubscribed_organizations_count"], 2)
        plan_codes = {p["plan_code"]: p for p in subs["plan_distribution"]}
        self.assertEqual(plan_codes["GROWTH"]["active_count"], 1)

        tx = data["marketplace_transactions"]
        self.assertEqual(tx["orders"]["non_cancelled_orders_count"], 1)
        self.assertEqual(tx["orders"]["non_cancelled_gmv"], "2000.00")
        self.assertEqual(tx["orders"]["cancelled_orders_count"], 1)
        self.assertEqual(tx["payments"]["captured_amount"], "2000.00")
        self.assertEqual(tx["refunds"]["processed_refund_amount"], "200.00")
        self.assertEqual(tx["commission_and_allocations"]["platform_commission_amount"], "100.00")
        self.assertEqual(tx["commission_and_allocations"]["ledger_net_commission_amount"], "100.00")

        # Strict PII & secret redaction check
        raw_json = json.dumps(data)
        for forbidden_value in (
            "p13_buyer_secret@buyer.test",
            "+919876543210",
            "Priya Nair",
            "estimated_unit_cost",
            "last_cost_price",
        ):
            self.assertNotIn(forbidden_value, raw_json)

    def test_csv_exports_formula_injection_neutralization_and_permissions(self):
        # Viewer cannot export purchasing CSV (403)
        viewer_client = self._client(self.viewer_all)
        res_denied = viewer_client.get(
            f"/api/v1/shops/{self.shop.id}/analytics/export/", {"report_type": "purchasing"}
        )
        self.assertEqual(res_denied.status_code, status.HTTP_403_FORBIDDEN)

        # Viewer inventory CSV omits cost columns AND neutralizes formula injection (=SUM(1,2) -> '=SUM(1,2))
        res_inv_viewer = viewer_client.get(
            f"/api/v1/shops/{self.shop.id}/analytics/export/", {"report_type": "inventory"}
        )
        self.assertEqual(res_inv_viewer.status_code, status.HTTP_200_OK)
        self.assertTrue(res_inv_viewer["Content-Type"].startswith("text/csv"))
        rows_v = list(csv.reader(io.StringIO(res_inv_viewer.content.decode("utf-8"))))
        headers_v = rows_v[0]
        self.assertNotIn("estimated_unit_cost", headers_v)
        self.assertNotIn("cost_valuation_amount", headers_v)
        product_names_v = [r[headers_v.index("product_name")] for r in rows_v[1:]]
        self.assertIn("'=SUM(1,2) Malicious Hoodie", product_names_v)

        # Owner inventory CSV includes cost columns
        res_inv_owner = self._client(self.owner).get(
            f"/api/v1/shops/{self.shop.id}/analytics/export/", {"report_type": "inventory"}
        )
        self.assertEqual(res_inv_owner.status_code, status.HTTP_200_OK)
        rows_o = list(csv.reader(io.StringIO(res_inv_owner.content.decode("utf-8"))))
        self.assertIn("estimated_unit_cost", rows_o[0])
        self.assertIn("cost_valuation_amount", rows_o[0])

        # Mall zones & expiring leases CSV neutralizes +PromoZone and =SilkStudioAnchor
        mall_client = self._client(self.mall_leasing_mgr)
        res_mall_csv = mall_client.get(
            f"/api/v1/malls/{self.mall.id}/analytics/export/",
            {"report_type": "expiring_leases", "expiring_days": "30"},
        )
        self.assertEqual(res_mall_csv.status_code, status.HTTP_200_OK)
        mall_rows = list(csv.reader(io.StringIO(res_mall_csv.content.decode("utf-8"))))
        zone_idx = mall_rows[0].index("zone_label")
        shop_idx = mall_rows[0].index("shop_name")
        # Expiring lease is on unit_g1 (=SilkStudioAnchor / Luxury); zones CSV tests +PromoZone
        self.assertEqual(mall_rows[1][shop_idx], "'=SilkStudioAnchor")
        res_zones_csv = mall_client.get(
            f"/api/v1/malls/{self.mall.id}/analytics/export/", {"report_type": "zones"}
        )
        zone_rows = list(csv.reader(io.StringIO(res_zones_csv.content.decode("utf-8"))))
        zone_labels = [r[0] for r in zone_rows[1:]]
        self.assertIn("'+PromoZone", zone_labels)

        # Platform CSV export works & excludes invalid report_type (400)
        plat_client = self._client(self.platform_admin)
        self.assertEqual(
            plat_client.get(
                "/api/v1/platform/analytics/export/", {"report_type": "subscriptions_by_plan"}
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            plat_client.get(
                "/api/v1/platform/analytics/export/", {"report_type": "daily_growth"}
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            plat_client.get(
                "/api/v1/platform/analytics/export/", {"report_type": "unknown_report"}
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Remaining shop & mall CSV export report types execute cleanly
        owner_client = self._client(self.owner)
        for rep in ("sales_daily", "top_products", "stock_movements", "purchasing"):
            self.assertEqual(
                owner_client.get(
                    f"/api/v1/shops/{self.shop.id}/analytics/export/", {"report_type": rep}
                ).status_code,
                status.HTTP_200_OK,
            )
        self.assertEqual(
            mall_client.get(
                f"/api/v1/malls/{self.mall.id}/analytics/export/", {"report_type": "floors"}
            ).status_code,
            status.HTTP_200_OK,
        )

    def test_analytics_endpoints_constant_query_bounds_no_n_plus_1(self):
        owner_client = self._client(self.owner)
        with CaptureQueriesContext(connection) as shop_ctx:
            res = owner_client.get(f"/api/v1/shops/{self.shop.id}/analytics/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertLessEqual(len(shop_ctx), 35)

        mall_client = self._client(self.mall_owner)
        with CaptureQueriesContext(connection) as mall_ctx:
            res_m = mall_client.get(f"/api/v1/malls/{self.mall.id}/analytics/")
        self.assertEqual(res_m.status_code, status.HTTP_200_OK)
        self.assertLessEqual(len(mall_ctx), 12)

        plat_client = self._client(self.platform_admin)
        with CaptureQueriesContext(connection) as plat_ctx:
            res_p = plat_client.get("/api/v1/platform/analytics/")
        self.assertEqual(res_p.status_code, status.HTTP_200_OK)
        self.assertLessEqual(len(plat_ctx), 20)

    def test_cancelled_prepaid_refund_not_double_deducted_and_empty_branch_scope_contract(self):
        # Simulate Phase 10 online prepaid cancellation + processed refund (order cancelled before fulfillment)
        listing = self.shop.marketplace_listings.first()
        offer_v1 = listing.variant_offers.get(variant=self.v1)
        mkt_order_prepaid_cancel = MarketplaceOrder.objects.create(
            order_number="MKT-P13-999",
            buyer=self.buyer,
            payment_method_summary=OrderPaymentMethod.ONLINE_PREPAID,
            payment_status=OrderPaymentStatus.REFUNDED,
            subtotal_amount=Decimal("1000.00"),
            total_amount=Decimal("1000.00"),
            buyer_name="Priya Nair",
            buyer_email="p13_buyer_secret@buyer.test",
            buyer_phone="+919876543210",
            status="CANCELLED",
        )
        so_prepaid_cancel = ShopOrder.objects.create(
            marketplace_order=mkt_order_prepaid_cancel,
            shop=self.shop,
            fulfillment_branch=self.branch_a,
            order_number="SHP-P13-999",
            fulfillment_type="DELIVERY",
            payment_method=OrderPaymentMethod.ONLINE_PREPAID,
            payment_status=OrderPaymentStatus.REFUNDED,
            status=ShopOrderStatus.CANCELLED_BY_BUYER,
            shop_name_snapshot=self.shop.name,
            branch_name_snapshot=self.branch_a.name,
            branch_code_snapshot=self.branch_a.code,
            subtotal_amount=Decimal("1000.00"),
            total_amount=Decimal("1000.00"),
            cancelled_at=timezone.now(),
        )
        ShopOrderItem.objects.create(
            shop_order=so_prepaid_cancel,
            listing_variant=offer_v1,
            variant=self.v1,
            allocated_branch=self.branch_a,
            product_name_snapshot=self.p1.name,
            sku_snapshot=self.v1.sku,
            size_snapshot=self.v1.size,
            color_snapshot=self.v1.color,
            unit_price=Decimal("1000.00"),
            quantity=1,
            reserved_quantity=0,
            line_total=Decimal("1000.00"),
        )
        pay_cancel = MarketplacePayment.objects.create(
            payment_number="PAY-P13-999",
            marketplace_order=mkt_order_prepaid_cancel,
            buyer=self.buyer,
            provider=PaymentProviderType.SANDBOX_MOCK,
            amount=Decimal("1000.00"),
            captured_amount=Decimal("1000.00"),
            refunded_amount=Decimal("1000.00"),
            status=MarketplacePaymentStatus.REFUNDED,
        )
        MarketplaceRefund.objects.create(
            refund_number="REF-P13-999",
            marketplace_payment=pay_cancel,
            marketplace_order=mkt_order_prepaid_cancel,
            shop_order=so_prepaid_cancel,
            shop=self.shop,
            provider=PaymentProviderType.SANDBOX_MOCK,
            amount=Decimal("1000.00"),
            status=MarketplaceRefundStatus.PROCESSED,
            reason="Buyer cancelled prepaid order before fulfillment",
            requested_by=self.buyer,
            approved_by=self.owner,
            approved_at=timezone.now(),
            processed_at=timezone.now(),
        )

        res = self._client(self.owner).get(f"/api/v1/shops/{self.shop.id}/analytics/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        # Marketplace refunds reports total processed refunds (200 + 1000 = 1200.00),
        # while net_sales_amount stays 6000.00 (not 5000.00!) because cancelled SHP-P13-999 was not in gross sales.
        self.assertEqual(res.data["marketplace"]["refunds"]["processed_refund_amount"], "1200.00")
        self.assertEqual(res.data["overview"]["gross_sales_amount"], "7200.00")
        self.assertEqual(res.data["overview"]["net_sales_amount"], "6000.00")

        # Assigned-branches staff with 0 active BranchAssignments gets valid response with allocations=None key present
        unassigned_staff = User.objects.create_user(
            email="p13_unassigned@r1.test", password="Password123!"
        )
        mem_un = OrganizationMembership.objects.create(
            organization=self.org,
            user=unassigned_staff,
            role=OrganizationRole.STAFF,
            status=MembershipStatus.ACTIVE,
        )
        shop_services.assign_shop_member(
            self.shop.id,
            self.owner,
            mem_un.id,
            ShopRole.SHOP_STAFF,
            BranchAccessScope.ASSIGNED_BRANCHES,
        )
        res_empty = self._client(unassigned_staff).get(f"/api/v1/shops/{self.shop.id}/analytics/")
        self.assertEqual(res_empty.status_code, status.HTTP_200_OK)
        self.assertIn("allocations", res_empty.data["marketplace"])
        self.assertIsNone(res_empty.data["marketplace"]["allocations"])
