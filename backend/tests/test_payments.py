from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import threading
import uuid

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import connections
from django.test import TransactionTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.inventory.models import BranchInventory
from apps.marketplace import services as mkt_services
from apps.orders import services as order_services
from apps.orders.models import (
    MarketplaceOrder,
    MarketplaceOrderStatus,
    OrderPaymentMethod,
    OrderPaymentStatus,
    ShopOrder,
    ShopOrderStatus,
)
from apps.payments import services as pay_services
from apps.payments.models import (
    LedgerDirection,
    LedgerEntry,
    LedgerTransaction,
    MarketplacePayment,
    MarketplacePaymentStatus,
    MarketplaceRefund,
    MarketplaceRefundStatus,
    PaymentAttempt,
    PaymentOperation,
    PaymentProviderType,
    PlatformCommissionConfig,
    SellerKYCStatus,
    SellerSettlement,
    ShopAllocationStatus,
    ShopPaymentAllocation,
    WebhookEvent,
    WebhookProcessingStatus,
)
from apps.payments.providers.sandbox import SandboxMockProvider
from tests.test_marketplace_orders import _seed_two_shop_marketplace

User = get_user_model()


def _checkout_online_two_shop(data, *, key="chk-online-1"):
    buyer = data["buyer"]
    order_services.add_or_increment_cart_item(buyer, data["offer_a"].id, 2)
    order_services.add_or_increment_cart_item(buyer, data["offer_b"].id, 1)
    payload = {
        "buyer_name": "Asha Rao",
        "buyer_phone": "+919900112233",
        "shop_fulfillments": [
            {
                "shop_id": str(data["shop_a"].id),
                "fulfillment_type": "DELIVERY",
                "payment_method": OrderPaymentMethod.ONLINE_PREPAID,
            },
            {
                "shop_id": str(data["shop_b"].id),
                "fulfillment_type": "PICKUP",
                "payment_method": OrderPaymentMethod.ONLINE_PREPAID,
            },
        ],
        "shipping_address": {
            "recipient_name": "Asha Rao",
            "phone": "+919900112233",
            "address_line1": "10 Indiranagar",
            "city": "Bengaluru",
            "state": "KA",
            "postal_code": "560038",
            "country": "India",
        },
        "items": [
            {"listing_variant_id": str(data["offer_a"].id), "quantity": 2},
            {"listing_variant_id": str(data["offer_b"].id), "quantity": 1},
        ],
        "expected_total": "2200.00",
    }
    res, code = order_services.checkout_marketplace_order(buyer, payload, raw_header_key=key)
    assert code == status.HTTP_201_CREATED
    return res


def _assert_all_ledger_transactions_balanced():
    txs = list(LedgerTransaction.objects.prefetch_related("entries").all())
    assert len(txs) > 0
    for tx in txs:
        entries = list(tx.entries.all())
        assert len(entries) >= 2
        debits = sum((e.amount for e in entries if e.direction == LedgerDirection.DEBIT), Decimal("0.00"))
        credits = sum((e.amount for e in entries if e.direction == LedgerDirection.CREDIT), Decimal("0.00"))
        assert debits == credits and debits > Decimal("0.00"), f"Unbalanced tx {tx.id}: D={debits} C={credits}"


class PaymentsFunctionalSecurityAndLedgerTests(APITestCase):
    def setUp(self):
        self.data = _seed_two_shop_marketplace()
        self.buyer_client = APIClient()
        self.buyer_client.force_authenticate(user=self.data["buyer"])
        self.other_buyer_client = APIClient()
        self.other_buyer_client.force_authenticate(user=self.data["buyer_other"])
        self.seller_a_client = APIClient()
        self.seller_a_client.force_authenticate(user=self.data["owner_a"])
        self.staff_a_client = APIClient()
        self.staff_a_client.force_authenticate(user=self.data["staff_a_b1"])
        self.viewer_a_client = APIClient()
        self.viewer_a_client.force_authenticate(user=self.data["viewer_a"])
        self.seller_b_client = APIClient()
        self.seller_b_client.force_authenticate(user=self.data["owner_b"])
        self.anon_client = APIClient()

    def test_online_prepaid_checkout_fulfillment_gate_and_signature_verify(self):
        # Mixing ONLINE_PREPAID and COD in one checkout is rejected
        order_services.add_or_increment_cart_item(self.data["buyer"], self.data["offer_a"].id, 1)
        order_services.add_or_increment_cart_item(self.data["buyer"], self.data["offer_b"].id, 1)
        mix_resp = self.buyer_client.post(
            "/api/v1/marketplace/checkout/",
            {
                "buyer_name": "Asha Rao",
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(self.data["shop_a"].id), "fulfillment_type": "DELIVERY", "payment_method": "ONLINE_PREPAID"},
                    {"shop_id": str(self.data["shop_b"].id), "fulfillment_type": "PICKUP", "payment_method": "PAY_AT_PICKUP"},
                ],
                "shipping_address": {
                    "recipient_name": "Asha Rao",
                    "phone": "+919900112233",
                    "address_line1": "10 Main St",
                    "city": "Bengaluru",
                    "state": "KA",
                    "postal_code": "560001",
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="mix-chk-1",
        )
        self.assertEqual(mix_resp.status_code, status.HTTP_400_BAD_REQUEST)
        order_services.clear_buyer_cart(self.data["buyer"])

        # Uniform ONLINE_PREPAID checkout creates PAYMENT_PENDING orders + reserves inventory
        ord_res = _checkout_online_two_shop(self.data, key="chk-pay-gate")
        self.assertEqual(ord_res["payment_method_summary"], "ONLINE_PREPAID")
        self.assertEqual(ord_res["payment_status"], "PAYMENT_PENDING")
        so_a_id = next(s["id"] for s in ord_res["shop_orders"] if s["shop_id"] == str(self.data["shop_a"].id))

        # Seller cannot confirm an unpaid ONLINE_PREPAID order
        confirm_unpaid = self.seller_a_client.post(
            f"/api/v1/shops/{self.data['shop_a'].id}/orders/{so_a_id}/confirm/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="conf-unpaid",
        )
        self.assertEqual(confirm_unpaid.status_code, status.HTTP_409_CONFLICT)

        # Other buyer cannot initiate payment for someone else's order
        forbidden_init = self.other_buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/initiate/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="other-init-1",
        )
        self.assertEqual(forbidden_init.status_code, status.HTTP_403_FORBIDDEN)

        # Buyer initiates SANDBOX_MOCK payment
        init_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/initiate/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="init-1",
        )
        self.assertEqual(init_res.status_code, status.HTTP_201_CREATED)
        prov_order_id = init_res.data["provider_order_id"]
        self.assertTrue(prov_order_id.startswith("sbx_ord_"))

        # Replay with same idempotency key returns identical payload
        replay_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/initiate/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="init-1",
        )
        self.assertEqual(replay_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(replay_res.data["provider_order_id"], prov_order_id)

        # Tampered callback signature MUST fail and keep order PAYMENT_PENDING
        bad_verify = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/verify/",
            {
                "provider_order_id": prov_order_id,
                "provider_payment_id": "sbx_pay_ok_1",
                "provider_signature": "deadbeef_invalid_signature",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ver-bad-1",
        )
        self.assertEqual(bad_verify.status_code, status.HTTP_400_BAD_REQUEST)
        mkt_obj = MarketplaceOrder.objects.get(pk=ord_res["id"])
        self.assertEqual(mkt_obj.payment_status, OrderPaymentStatus.PAYMENT_PENDING)

        # Valid HMAC callback signature marks payment CAPTURED and order PAID
        sig = SandboxMockProvider.build_callback_signature(prov_order_id, "sbx_pay_ok_1")
        ok_verify = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/verify/",
            {
                "provider_order_id": prov_order_id,
                "provider_payment_id": "sbx_pay_ok_1",
                "provider_signature": sig,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ver-ok-1",
        )
        self.assertEqual(ok_verify.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_verify.data["status"], "CAPTURED")
        self.assertEqual(len(ok_verify.data["allocations"]), 2)
        for al in ok_verify.data["allocations"]:
            self.assertEqual(al["tcs_amount"], "0.00")
            self.assertFalse(al["tax_configured"])
            self.assertEqual(al["platform_fee_amount"], "0.00")

        _assert_all_ledger_transactions_balanced()

        # Now Seller CAN confirm the PAID shop order
        confirm_paid = self.seller_a_client.post(
            f"/api/v1/shops/{self.data['shop_a'].id}/orders/{so_a_id}/confirm/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="conf-paid",
        )
        self.assertEqual(confirm_paid.status_code, status.HTTP_200_OK)
        self.assertEqual(confirm_paid.data["status"], ShopOrderStatus.CONFIRMED)

    def test_payment_failure_retry_and_cancel_releases_reserved_stock(self):
        ord_res = _checkout_online_two_shop(self.data, key="chk-fail-retry")
        inv_a = BranchInventory.objects.get(branch=self.data["br_a1"], variant=self.data["var_a"])
        self.assertEqual(inv_a.reserved, 2)

        init_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/initiate/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="init-fail-1",
        )
        prov_order_id = init_res.data["provider_order_id"]

        # Simulate FAILED payment via signed callback (`sbx_fail_*`)
        fail_sig = SandboxMockProvider.build_callback_signature(prov_order_id, "sbx_fail_decline")
        fail_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/verify/",
            {
                "provider_order_id": prov_order_id,
                "provider_payment_id": "sbx_fail_decline",
                "provider_signature": fail_sig,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="ver-fail-1",
        )
        self.assertEqual(fail_res.status_code, status.HTTP_402_PAYMENT_REQUIRED)
        self.assertEqual(fail_res.data["status"], "FAILED")

        # Stock remains safely reserved until buyer retries or explicitly cancels
        inv_a.refresh_from_db()
        self.assertEqual(inv_a.reserved, 2)

        # Retry creates attempt #2 with new provider_order_id
        retry_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/retry/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="retry-1",
        )
        self.assertEqual(retry_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(retry_res.data["attempts"]), 2)
        self.assertNotEqual(retry_res.data["provider_order_id"], prov_order_id)

        # Explicit payment cancel cancels order & releases reserved inventory back to 0 (D2)
        cancel_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/cancel/",
            {"reason": "Changed mind"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pay-cancel-1",
        )
        self.assertEqual(cancel_res.status_code, status.HTTP_200_OK)
        self.assertEqual(cancel_res.data["status"], "CANCELLED")

        inv_a.refresh_from_db()
        inv_b = BranchInventory.objects.get(branch=self.data["br_b1"], variant=self.data["var_b"])
        self.assertEqual(inv_a.reserved, 0)
        self.assertEqual(inv_b.reserved, 0)
        mkt_obj = MarketplaceOrder.objects.get(pk=ord_res["id"])
        self.assertEqual(mkt_obj.status, MarketplaceOrderStatus.CANCELLED)

    def test_signed_webhook_capture_duplicate_and_out_of_order_rejection(self):
        ord_res = _checkout_online_two_shop(self.data, key="chk-wh-1")
        init_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/initiate/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="wh-init-1",
        )
        prov_order_id = init_res.data["provider_order_id"]

        # Tampered webhook signature rejected with 400
        body_bytes = json.dumps(
            {
                "event_id": "evt_capture_1",
                "event": "payment.captured",
                "payload": {
                    "provider_order_id": prov_order_id,
                    "provider_payment_id": "sbx_pay_wh_1",
                    "amount_paise": 220000,
                    "currency": "INR",
                },
            }
        ).encode("utf-8")
        bad_wh = self.anon_client.post(
            "/api/v1/payments/webhooks/SANDBOX_MOCK/",
            data=body_bytes,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE="invalid_sig",
        )
        self.assertEqual(bad_wh.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(WebhookEvent.objects.count(), 0)

        # Valid signed webhook captures order + posts balanced ledger
        valid_sig = SandboxMockProvider.build_webhook_signature(body_bytes)
        ok_wh = self.anon_client.post(
            "/api/v1/payments/webhooks/SANDBOX_MOCK/",
            data=body_bytes,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE=valid_sig,
        )
        self.assertEqual(ok_wh.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_wh.data["status"], "processed")
        self.assertEqual(MarketplacePayment.objects.get(provider_order_id=prov_order_id).status, MarketplacePaymentStatus.CAPTURED)
        _assert_all_ledger_transactions_balanced()

        # Duplicate webhook returns duplicate_ignored without extra ledger entries
        ledger_count_before = LedgerEntry.objects.count()
        dup_wh = self.anon_client.post(
            "/api/v1/payments/webhooks/SANDBOX_MOCK/",
            data=body_bytes,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE=valid_sig,
        )
        self.assertEqual(dup_wh.status_code, status.HTTP_200_OK)
        self.assertEqual(dup_wh.data["status"], "duplicate_ignored")
        self.assertEqual(LedgerEntry.objects.count(), ledger_count_before)

        # Out-of-order payment.failed after CAPTURED is ignored safely
        fail_bytes = json.dumps(
            {
                "event_id": "evt_late_fail_1",
                "event": "payment.failed",
                "payload": {
                    "provider_order_id": prov_order_id,
                    "provider_payment_id": "sbx_pay_wh_1",
                    "reason": "Delayed gateway event",
                },
            }
        ).encode("utf-8")
        fail_wh_sig = SandboxMockProvider.build_webhook_signature(fail_bytes)
        late_wh = self.anon_client.post(
            "/api/v1/payments/webhooks/SANDBOX_MOCK/",
            data=fail_bytes,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE=fail_wh_sig,
        )
        self.assertEqual(late_wh.status_code, status.HTTP_200_OK)
        self.assertEqual(late_wh.data["status"], "ignored_out_of_order")
        self.assertEqual(MarketplacePayment.objects.get(provider_order_id=prov_order_id).status, MarketplacePaymentStatus.CAPTURED)

    def test_refund_approval_gating_commission_settlement_and_shop_isolation(self):
        # D3: Configure 250 bps (2.5%) commission specifically for Shop A (Shop B stays 0 bps)
        PlatformCommissionConfig.objects.create(
            shop=self.data["shop_a"], rate_bps=250, is_active=True, created_by=self.data["owner_a"]
        )

        # D6: Non-sandbox provider requires ACTIVE KYC + settlements_enabled
        non_sbx_fail = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{_checkout_online_two_shop(self.data, key='chk-kyc-gate')['id']}/payments/initiate/",
            {"provider": "RAZORPAY_ROUTE"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="init-rzp-fail",
        )
        self.assertEqual(non_sbx_fail.status_code, status.HTTP_400_BAD_REQUEST)

        # Complete SANDBOX_MOCK checkout & payment for refund & settlement verification
        ord_res = _checkout_online_two_shop(self.data, key="chk-rfd-stl")
        init_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/initiate/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="init-rfd-1",
        )
        prov_order_id = init_res.data["provider_order_id"]
        sig = SandboxMockProvider.build_callback_signature(prov_order_id, "sbx_pay_rfd_1")
        ver_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/verify/",
            {"provider_order_id": prov_order_id, "provider_payment_id": "sbx_pay_rfd_1", "provider_signature": sig},
            format="json",
            HTTP_IDEMPOTENCY_KEY="ver-rfd-1",
        )
        self.assertEqual(ver_res.status_code, status.HTTP_200_OK)

        alloc_a = next(a for a in ver_res.data["allocations"] if a["shop_id"] == str(self.data["shop_a"].id))
        alloc_b = next(a for a in ver_res.data["allocations"] if a["shop_id"] == str(self.data["shop_b"].id))
        # Shop A gross = 1800.00, 2.5% = 45.00 fee, net = 1755.00; Shop B gross = 400.00, 0% = 0.00
        self.assertEqual(alloc_a["platform_fee_amount"], "45.00")
        self.assertEqual(alloc_a["net_seller_amount"], "1755.00")
        self.assertEqual(alloc_b["platform_fee_amount"], "0.00")

        # Cancel ONLY Shop A's child order so Shop A becomes eligible for refund while Shop B remains active
        so_a_id = next(s["id"] for s in ord_res["shop_orders"] if s["shop_id"] == str(self.data["shop_a"].id))
        cancel_so_a = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/shop-orders/{so_a_id}/cancel/",
            {"reason": "Wrong color ordered"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="cancel-so-a-1",
        )
        self.assertEqual(cancel_so_a.status_code, status.HTTP_200_OK)

        # Over-limit refund request (>1800.00) must fail
        over_rfd = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/refunds/",
            {"shop_order_id": so_a_id, "amount": "1900.00", "reason": "Too much"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rfd-over",
        )
        self.assertEqual(over_rfd.status_code, status.HTTP_400_BAD_REQUEST)

        # Buyer requests partial refund of 900.00 for Shop A order -> REQUESTED
        rfd_req = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/refunds/",
            {"shop_order_id": so_a_id, "amount": "900.00", "reason": "Partial refund test"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rfd-req-1",
        )
        self.assertEqual(rfd_req.status_code, status.HTTP_201_CREATED)
        refund_id = rfd_req.data["id"]
        self.assertEqual(rfd_req.data["status"], MarketplaceRefundStatus.REQUESTED)

        # Duplicate active refund request for same shop order fails (409)
        dup_rfd = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/refunds/",
            {"shop_order_id": so_a_id, "amount": "100.00", "reason": "Dup"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rfd-req-dup",
        )
        self.assertEqual(dup_rfd.status_code, status.HTTP_409_CONFLICT)

        # D5: Execute BEFORE manager approval fails (409)
        early_exec = self.seller_a_client.post(
            f"/api/v1/shops/{self.data['shop_a'].id}/refunds/{refund_id}/execute/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rfd-exec-early",
        )
        self.assertEqual(early_exec.status_code, status.HTTP_409_CONFLICT)

        # Unauthorized branch staff / cross-shop owner CANNOT approve
        unauth_staff = self.staff_a_client.post(
            f"/api/v1/shops/{self.data['shop_a'].id}/refunds/{refund_id}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rfd-app-staff",
        )
        self.assertEqual(unauth_staff.status_code, status.HTTP_403_FORBIDDEN)
        cross_shop = self.seller_b_client.post(
            f"/api/v1/shops/{self.data['shop_b'].id}/refunds/{refund_id}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rfd-app-cross",
        )
        self.assertEqual(cross_shop.status_code, status.HTTP_404_NOT_FOUND)

        # Owner A approves then executes refund
        app_res = self.seller_a_client.post(
            f"/api/v1/shops/{self.data['shop_a'].id}/refunds/{refund_id}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rfd-app-ok",
        )
        self.assertEqual(app_res.status_code, status.HTTP_200_OK)
        self.assertEqual(app_res.data["status"], MarketplaceRefundStatus.APPROVED)

        exec_res = self.seller_a_client.post(
            f"/api/v1/shops/{self.data['shop_a'].id}/refunds/{refund_id}/execute/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="rfd-exec-ok",
        )
        self.assertEqual(exec_res.status_code, status.HTTP_200_OK)
        self.assertEqual(exec_res.data["status"], MarketplaceRefundStatus.PROCESSED)

        # Verify payment & allocation refunded amounts + PARTIALLY_REFUNDED statuses
        mkt_obj = MarketplaceOrder.objects.get(pk=ord_res["id"])
        so_a_obj = ShopOrder.objects.get(pk=so_a_id)
        self.assertEqual(mkt_obj.payment_status, OrderPaymentStatus.PARTIALLY_REFUNDED)
        self.assertEqual(so_a_obj.payment_status, OrderPaymentStatus.PARTIALLY_REFUNDED)

        # Settle Shop A: gross 1800.00 - fee 45.00 - refund 900.00 = 855.00 net payout
        stl_res = self.seller_a_client.post(
            f"/api/v1/shops/{self.data['shop_a'].id}/settlements/",
            {"utr_reference": "UTR-SHOP-A-1", "mark_settled": True},
            format="json",
            HTTP_IDEMPOTENCY_KEY="stl-a-1",
        )
        self.assertEqual(stl_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(stl_res.data["gross_amount"], "1800.00")
        self.assertEqual(stl_res.data["commission_deducted"], "45.00")
        self.assertEqual(stl_res.data["refund_clawback_deducted"], "900.00")
        self.assertEqual(stl_res.data["net_payout_amount"], "855.00")

        # Second settlement batch fails (no unsettled ALLOCATED rows left -> no duplicate payout!)
        stl_dup = self.seller_a_client.post(
            f"/api/v1/shops/{self.data['shop_a'].id}/settlements/",
            {"utr_reference": "UTR-SHOP-A-2", "mark_settled": True},
            format="json",
            HTTP_IDEMPOTENCY_KEY="stl-a-2",
        )
        self.assertEqual(stl_dup.status_code, status.HTTP_409_CONFLICT)

        # Ledger strict shop isolation check: Shop A's ledger API only returns Shop A rows, never Shop B or global escrow
        led_a = self.seller_a_client.get(f"/api/v1/shops/{self.data['shop_a'].id}/ledger/")
        self.assertEqual(led_a.status_code, status.HTTP_200_OK)
        self.assertGreater(len(led_a.data["results"]), 0)
        for row in led_a.data["results"]:
            self.assertEqual(row["shop_id"], str(self.data["shop_a"].id))

        _assert_all_ledger_transactions_balanced()

        # Ledger append-only immutability check
        ent = LedgerEntry.objects.first()
        ent.amount = Decimal("999.99")
        with self.assertRaises(DjangoValidationError):
            ent.save()
        with self.assertRaises(DjangoValidationError):
            ent.delete()

        tx = LedgerTransaction.objects.first()
        tx.description = "tampered"
        with self.assertRaises(DjangoValidationError):
            tx.save()
        with self.assertRaises(DjangoValidationError):
            tx.delete()

    def test_seller_onboarding_validation_no_sensitive_fields_and_deferred_live_adapter(self):
        # Settlement enabled requires ACTIVE KYC + provider_account_id (D6)
        bad_prof = self.seller_a_client.patch(
            f"/api/v1/shops/{self.data['shop_a'].id}/payments/onboarding/",
            {
                "provider": "RAZORPAY_ROUTE",
                "kyc_status": SellerKYCStatus.PENDING_KYC,
                "settlements_enabled": True,
                "bank_account_last4": "4321",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="onb-bad-1",
        )
        self.assertEqual(bad_prof.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid ACTIVE KYC update stores only last4 metadata
        ok_prof = self.seller_a_client.patch(
            f"/api/v1/shops/{self.data['shop_a'].id}/payments/onboarding/",
            {
                "provider": "RAZORPAY_ROUTE",
                "provider_account_id": "acc_sbx_shop_a_01",
                "kyc_status": SellerKYCStatus.ACTIVE,
                "bank_account_last4": "4321",
                "settlements_enabled": True,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="onb-ok-1",
        )
        self.assertEqual(ok_prof.status_code, status.HTTP_200_OK)
        self.assertTrue(ok_prof.data["live_payments_eligible"])

        # Invoking deferred RAZORPAY_ROUTE adapter cleanly raises NotImplementedError (D1)
        from apps.payments.providers import get_payment_provider
        with self.assertRaises(NotImplementedError):
            get_payment_provider(PaymentProviderType.RAZORPAY_ROUTE).create_order(
                amount_paise=10000, currency="INR", receipt="R1", idempotency_key="k1"
            )

    def test_sandbox_simulation_fail_safe_configuration_and_provider_restriction(self):
        ord_res = _checkout_online_two_shop(self.data, key="chk-sbx-cfg")
        init_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/initiate/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="init-sbx-cfg",
        )
        self.assertEqual(init_res.status_code, status.HTTP_201_CREATED)
        url = f"/api/v1/marketplace/orders/{ord_res['id']}/payments/sandbox-simulate/"

        # 1. Production mode (DEBUG=False) with setting absent MUST reject simulation (404)
        with override_settings(DEBUG=False):
            had_attr = hasattr(django_settings, "ALLOW_SANDBOX_PAYMENT_SIMULATION")
            orig_val = getattr(django_settings, "ALLOW_SANDBOX_PAYMENT_SIMULATION", False)
            if had_attr:
                delattr(django_settings._wrapped, "ALLOW_SANDBOX_PAYMENT_SIMULATION")
            try:
                absent_res = self.buyer_client.post(
                    url, {"outcome": "SUCCESS"}, format="json", HTTP_IDEMPOTENCY_KEY="sbx-absent"
                )
            finally:
                if had_attr:
                    setattr(django_settings._wrapped, "ALLOW_SANDBOX_PAYMENT_SIMULATION", orig_val)
            self.assertEqual(absent_res.status_code, status.HTTP_404_NOT_FOUND)

        # 2. Production mode with explicit False MUST reject simulation (404)
        with override_settings(DEBUG=False, ALLOW_SANDBOX_PAYMENT_SIMULATION=False):
            disabled_res = self.buyer_client.post(
                url, {"outcome": "SUCCESS"}, format="json", HTTP_IDEMPOTENCY_KEY="sbx-disabled"
            )
            self.assertEqual(disabled_res.status_code, status.HTTP_404_NOT_FOUND)

        # 3. Non-sandbox provider MUST be rejected even when simulation is enabled
        payment = MarketplacePayment.objects.get(marketplace_order_id=ord_res["id"])
        MarketplacePayment.objects.filter(pk=payment.pk).update(provider=PaymentProviderType.RAZORPAY_ROUTE)
        with override_settings(DEBUG=True, ALLOW_SANDBOX_PAYMENT_SIMULATION=True):
            non_sbx_res = self.buyer_client.post(
                url, {"outcome": "SUCCESS"}, format="json", HTTP_IDEMPOTENCY_KEY="sbx-non-sbx"
            )
            self.assertEqual(non_sbx_res.status_code, status.HTTP_400_BAD_REQUEST)
        MarketplacePayment.objects.filter(pk=payment.pk).update(provider=PaymentProviderType.SANDBOX_MOCK)

        # 4. DEBUG=True permits SANDBOX_MOCK simulation (fail outcome keeps order payable for next check)
        with override_settings(DEBUG=True, ALLOW_SANDBOX_PAYMENT_SIMULATION=False):
            dbg_res = self.buyer_client.post(
                url, {"outcome": "FAILED"}, format="json", HTTP_IDEMPOTENCY_KEY="sbx-dbg-fail"
            )
            self.assertEqual(dbg_res.status_code, status.HTTP_402_PAYMENT_REQUIRED)
            self.assertEqual(dbg_res.data["status"], MarketplacePaymentStatus.FAILED)

        # Retry to reset pending session, then verify DEBUG=False + explicit ALLOW_SANDBOX_PAYMENT_SIMULATION=True
        retry_res = self.buyer_client.post(
            f"/api/v1/marketplace/orders/{ord_res['id']}/payments/retry/",
            {"provider": "SANDBOX_MOCK"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="sbx-retry-explicit",
        )
        self.assertEqual(retry_res.status_code, status.HTTP_201_CREATED)

        # 5. Production mode with ALLOW_SANDBOX_PAYMENT_SIMULATION=True explicitly allows SANDBOX_MOCK simulation
        with override_settings(DEBUG=False, ALLOW_SANDBOX_PAYMENT_SIMULATION=True):
            prod_ok = self.buyer_client.post(
                url, {"outcome": "SUCCESS"}, format="json", HTTP_IDEMPOTENCY_KEY="sbx-prod-explicit"
            )
            self.assertEqual(prod_ok.status_code, status.HTTP_200_OK)
            self.assertEqual(prod_ok.data["status"], MarketplacePaymentStatus.CAPTURED)


class PaymentsPostgresConcurrencyTests(TransactionTestCase):
    """Real PostgreSQL row-lock & idempotency race tests across payment, webhook, cancel & refund flows."""

    def test_concurrent_initiate_creates_single_payment_and_attempt(self):
        data = _seed_two_shop_marketplace()
        ord_res = _checkout_online_two_shop(data, key="conc-chk-1")
        buyer = data["buyer"]
        barrier = threading.Barrier(4)

        def worker(idx):
            connections.close_all()
            barrier.wait()
            try:
                res, code = pay_services.initiate_or_retry_payment(
                    buyer,
                    ord_res["id"],
                    provider_name=PaymentProviderType.SANDBOX_MOCK,
                    retry=False,
                    raw_header_key=f"conc-init-{idx}",
                )
                return ("ok", code, res["provider_order_id"])
            except Exception as exc:
                return ("err", type(exc).__name__, str(exc))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(worker, range(4)))

        ok_results = [r for r in results if r[0] == "ok"]
        self.assertGreaterEqual(len(ok_results), 1)
        self.assertEqual(MarketplacePayment.objects.filter(marketplace_order_id=ord_res["id"]).count(), 1)
        self.assertEqual(PaymentAttempt.objects.filter(marketplace_payment__marketplace_order_id=ord_res["id"]).count(), 1)
        self.assertEqual(PaymentOperation.objects.filter(is_finalized=False).count(), 0)

    def test_concurrent_verify_vs_webhook_capture_single_allocation_and_ledger(self):
        data = _seed_two_shop_marketplace()
        ord_res = _checkout_online_two_shop(data, key="conc-cap-1")
        init_p, _ = pay_services.initiate_or_retry_payment(
            data["buyer"], ord_res["id"], raw_header_key="conc-cap-init"
        )
        prov_order_id = init_p["provider_order_id"]
        cb_sig = SandboxMockProvider.build_callback_signature(prov_order_id, "sbx_pay_race_1")
        wh_body = json.dumps(
            {
                "event_id": f"evt_race_{uuid.uuid4()}",
                "event": "payment.captured",
                "payload": {
                    "provider_order_id": prov_order_id,
                    "provider_payment_id": "sbx_pay_race_1",
                    "amount_paise": 220000,
                    "currency": "INR",
                },
            }
        ).encode("utf-8")
        wh_sig = SandboxMockProvider.build_webhook_signature(wh_body)

        barrier = threading.Barrier(2)

        def run_verify():
            connections.close_all()
            barrier.wait()
            try:
                return pay_services.verify_online_payment(
                    data["buyer"],
                    ord_res["id"],
                    {
                        "provider_order_id": prov_order_id,
                        "provider_payment_id": "sbx_pay_race_1",
                        "provider_signature": cb_sig,
                    },
                    raw_header_key="race-ver-1",
                )
            finally:
                connections.close_all()

        def run_webhook():
            connections.close_all()
            barrier.wait()
            try:
                return pay_services.process_provider_webhook(
                    PaymentProviderType.SANDBOX_MOCK,
                    raw_body=wh_body,
                    headers={"X-Webhook-Signature": wh_sig},
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_verify)
            f2 = pool.submit(run_webhook)
            res1 = f1.result()
            res2 = f2.result()

        self.assertEqual(res1[1], status.HTTP_200_OK)
        self.assertEqual(res2[1], status.HTTP_200_OK)
        self.assertEqual(ShopPaymentAllocation.objects.filter(marketplace_payment__marketplace_order_id=ord_res["id"]).count(), 2)
        self.assertEqual(LedgerTransaction.objects.filter(reference_type="MARKETPLACE_PAYMENT").count(), 1)
        self.assertEqual(PaymentOperation.objects.filter(is_finalized=False).count(), 0)
        _assert_all_ledger_transactions_balanced()

    def test_concurrent_refund_execute_executes_once(self):
        data = _seed_two_shop_marketplace()
        ord_res = _checkout_online_two_shop(data, key="conc-rfd-1")
        init_p, _ = pay_services.initiate_or_retry_payment(
            data["buyer"], ord_res["id"], raw_header_key="conc-rfd-init"
        )
        prov_order_id = init_p["provider_order_id"]
        sig = SandboxMockProvider.build_callback_signature(prov_order_id, "sbx_pay_conc_rfd")
        pay_services.verify_online_payment(
            data["buyer"],
            ord_res["id"],
            {"provider_order_id": prov_order_id, "provider_payment_id": "sbx_pay_conc_rfd", "provider_signature": sig},
            raw_header_key="conc-rfd-ver",
        )
        so_a_id = next(s["id"] for s in ord_res["shop_orders"] if s["shop_id"] == str(data["shop_a"].id))
        order_services.cancel_buyer_marketplace_order(data["buyer"], ord_res["id"], shop_order_id=so_a_id, reason="Race test", raw_header_key="conc-cxl-1")
        rfd, _ = pay_services.request_online_refund(
            data["buyer"], marketplace_order_id=ord_res["id"], shop_order_id=so_a_id, reason="Full refund", raw_header_key="conc-rfd-req"
        )
        pay_services.approve_online_refund(data["shop_a"].id, rfd["id"], data["owner_a"], raw_header_key="conc-rfd-app")

        barrier = threading.Barrier(3)

        def exec_worker(idx):
            connections.close_all()
            barrier.wait()
            try:
                pay_services.execute_approved_refund(
                    data["shop_a"].id,
                    rfd["id"],
                    data["owner_a"],
                    raw_header_key=f"conc-rfd-exec-{idx}",
                )
                return "ok"
            except Exception as exc:
                return type(exc).__name__
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes = list(pool.map(exec_worker, range(3)))

        self.assertEqual(outcomes.count("ok"), 1)
        self.assertEqual(MarketplaceRefund.objects.get(pk=rfd["id"]).status, MarketplaceRefundStatus.PROCESSED)
        self.assertEqual(LedgerTransaction.objects.filter(reference_type="MARKETPLACE_REFUND").count(), 1)
        self.assertEqual(PaymentOperation.objects.filter(is_finalized=False).count(), 0)
        _assert_all_ledger_transactions_balanced()

    def test_concurrent_cancel_unpaid_vs_capture_webhook_leaves_consistent_state(self):
        data = _seed_two_shop_marketplace()
        ord_res = _checkout_online_two_shop(data, key="conc-cxl-cap")
        init_p, _ = pay_services.initiate_or_retry_payment(
            data["buyer"], ord_res["id"], raw_header_key="conc-cc-init"
        )
        prov_order_id = init_p["provider_order_id"]
        wh_body = json.dumps(
            {
                "event_id": f"evt_cc_{uuid.uuid4()}",
                "event": "payment.captured",
                "payload": {
                    "provider_order_id": prov_order_id,
                    "provider_payment_id": "sbx_pay_cc_1",
                    "amount_paise": 220000,
                    "currency": "INR",
                },
            }
        ).encode("utf-8")
        wh_sig = SandboxMockProvider.build_webhook_signature(wh_body)
        barrier = threading.Barrier(2)

        def do_cancel():
            connections.close_all()
            barrier.wait()
            try:
                pay_services.cancel_unpaid_online_payment(
                    data["buyer"], ord_res["id"], reason="Race cancel", raw_header_key="conc-cc-cancel"
                )
                return "cancelled"
            except Exception as exc:
                return type(exc).__name__
            finally:
                connections.close_all()

        def do_capture():
            connections.close_all()
            barrier.wait()
            try:
                pay_services.process_provider_webhook(
                    PaymentProviderType.SANDBOX_MOCK, raw_body=wh_body, headers={"X-Webhook-Signature": wh_sig}
                )
                return "captured"
            except Exception as exc:
                return type(exc).__name__
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(do_cancel)
            f2 = pool.submit(do_capture)
            out_cancel = f1.result()
            out_capture = f2.result()

        # Exactly one winner: either cancelled (reserved=0) OR captured (PAID, allocations=2)
        mkt = MarketplaceOrder.objects.get(pk=ord_res["id"])
        inv_a = BranchInventory.objects.get(branch=data["br_a1"], variant=data["var_a"])
        if mkt.status == MarketplaceOrderStatus.CANCELLED:
            self.assertEqual(out_cancel, "cancelled")
            self.assertEqual(inv_a.reserved, 0)
            self.assertEqual(ShopPaymentAllocation.objects.filter(marketplace_payment__marketplace_order_id=ord_res["id"]).count(), 0)
        else:
            self.assertEqual(out_capture, "captured")
            self.assertEqual(mkt.payment_status, OrderPaymentStatus.PAID)
            self.assertEqual(inv_a.reserved, 2)
            self.assertEqual(ShopPaymentAllocation.objects.filter(marketplace_payment__marketplace_order_id=ord_res["id"]).count(), 2)
            _assert_all_ledger_transactions_balanced()
        self.assertEqual(PaymentOperation.objects.filter(is_finalized=False).count(), 0)


class PhaseAPaymentsHardeningTests(APITestCase):
    def test_suspended_kyc_deferred_razorpay_webhook_amount_and_return_refund(self):
        from apps.orders.models import FulfillmentType, OrderReturnDisposition
        from apps.payments.models import SellerMerchantProfile
        from rest_framework.exceptions import ValidationError as DRFValidationError

        data = _seed_two_shop_marketplace()
        profile, _ = SellerMerchantProfile.objects.get_or_create(shop=data["shop_a"])
        profile.kyc_status = SellerKYCStatus.SUSPENDED
        profile.settlements_enabled = False
        profile.save(update_fields=["kyc_status", "settlements_enabled"])

        c_owner_a = APIClient()
        c_owner_a.force_authenticate(user=data["owner_a"])
        r_reinstate = c_owner_a.patch(
            f"/api/v1/shops/{data['shop_a'].id}/payments/onboarding/",
            {"provider_account_id": "acc_test_1", "kyc_status": SellerKYCStatus.ACTIVE, "settlements_enabled": True},
            format="json",
            HTTP_IDEMPOTENCY_KEY="susp-kyc-patch",
        )
        self.assertEqual(r_reinstate.status_code, status.HTTP_409_CONFLICT)

        # Unsuspend KYC -> run online order -> deliver -> complete return -> online refund works & is capped
        profile.kyc_status = SellerKYCStatus.ACTIVE
        profile.settlements_enabled = True
        profile.save(update_fields=["kyc_status", "settlements_enabled"])

        order_services.add_or_increment_cart_item(data["buyer"], data["offer_a"].id, 2)
        ord_res, _ = order_services.checkout_marketplace_order(
            data["buyer"],
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(data["shop_a"].id), "fulfillment_type": FulfillmentType.PICKUP, "payment_method": OrderPaymentMethod.ONLINE_PREPAID}
                ],
            },
            raw_header_key="rfd-ret-chk",
        )
        init_p, _ = pay_services.initiate_or_retry_payment(data["buyer"], ord_res["id"], raw_header_key="rfd-ret-init")
        prov_order_id = init_p["provider_order_id"]

        # Mismatched webhook amount rejected cleanly
        bad_wh = json.dumps(
            {
                "event_id": f"evt_bad_{uuid.uuid4()}",
                "event": "payment.captured",
                "payload": {
                    "provider_order_id": prov_order_id,
                    "provider_payment_id": "sbx_pay_mismatch",
                    "amount_paise": 100,
                    "currency": "INR",
                },
            }
        ).encode("utf-8")
        bad_sig = SandboxMockProvider.build_webhook_signature(bad_wh)
        with self.assertRaises(pay_services.PaymentIntegrityError):
            pay_services.process_provider_webhook(
                PaymentProviderType.SANDBOX_MOCK, raw_body=bad_wh, headers={"X-Webhook-Signature": bad_sig}
            )

        sig = SandboxMockProvider.build_callback_signature(prov_order_id, "sbx_pay_ok_1")
        pay_services.verify_online_payment(
            data["buyer"],
            ord_res["id"],
            {"provider_order_id": prov_order_id, "provider_payment_id": "sbx_pay_ok_1", "provider_signature": sig},
            raw_header_key="rfd-ret-ver",
        )
        so = ord_res["shop_orders"][0]
        for act, key in [("confirm", "r1"), ("pack", "r2"), ("ready_for_pickup", "r3"), ("complete", "r4")]:
            order_services.transition_seller_shop_order(data["shop_a"].id, so["id"], data["owner_a"], act, {}, raw_header_key=key)

        # Partial return (1 of 2 items = 500.00)
        ret_res, _ = order_services.create_buyer_order_return(
            data["buyer"],
            ord_res["id"],
            so["id"],
            {"reason": "Too tight", "items": [{"shop_order_item_id": so["items"][0]["id"], "quantity": 1}]},
            raw_header_key="rfd-ret-create",
        )
        order_services.inspect_seller_order_return(
            data["shop_a"].id,
            ret_res["id"],
            data["owner_a"],
            {"items": [{"order_return_item_id": ret_res["items"][0]["id"], "qty_restock": 1}]},
            raw_header_key="rfd-ret-insp",
        )
        order_services.complete_seller_order_return(data["shop_a"].id, ret_res["id"], data["owner_a"], {}, raw_header_key="rfd-ret-comp")

        # Over-cap refund rejected; exact returned amount (1 unit = 900.00) succeeds!
        with self.assertRaises(DRFValidationError):
            pay_services.request_online_refund(
                data["buyer"],
                marketplace_order_id=ord_res["id"],
                shop_order_id=so["id"],
                amount=Decimal("1000.00"),
                reason="Over cap",
                raw_header_key="rfd-over-cap",
            )
        rfd, rfd_code = pay_services.request_online_refund(
            data["buyer"],
            marketplace_order_id=ord_res["id"],
            shop_order_id=so["id"],
            reason="Returned 1 item",
            raw_header_key="rfd-ret-req",
        )
        self.assertEqual(rfd_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(rfd["amount"]), Decimal("900.00"))
        pay_services.approve_online_refund(data["shop_a"].id, rfd["id"], data["owner_a"], raw_header_key="rfd-ret-app")

        # Deferred Razorpay provider cleanly raises DRFValidationError (400) & preserves APPROVED state
        profile.provider = PaymentProviderType.RAZORPAY_ROUTE
        profile.provider_account_id = "acc_test_1"
        profile.save(update_fields=["provider", "provider_account_id"])
        mp = MarketplacePayment.objects.filter(marketplace_order_id=ord_res["id"]).first()
        mp.provider = PaymentProviderType.RAZORPAY_ROUTE
        mp.save(update_fields=["provider"])
        MarketplaceRefund.objects.filter(pk=rfd["id"]).update(provider=PaymentProviderType.RAZORPAY_ROUTE)
        with self.assertRaises(DRFValidationError):
            pay_services.execute_approved_refund(data["shop_a"].id, rfd["id"], data["owner_a"], raw_header_key="rfd-rzp-exec")
        self.assertEqual(MarketplaceRefund.objects.get(pk=rfd["id"]).status, MarketplaceRefundStatus.APPROVED)

        # Initiating payment with deferred Razorpay Route also cleanly raises DRFValidationError (400)
        order_services.add_or_increment_cart_item(data["buyer"], data["offer_a"].id, 1)
        rzp_ord, _ = order_services.checkout_marketplace_order(
            data["buyer"],
            {
                "buyer_phone": "+919900112233",
                "shop_fulfillments": [
                    {"shop_id": str(data["shop_a"].id), "fulfillment_type": FulfillmentType.PICKUP, "payment_method": OrderPaymentMethod.ONLINE_PREPAID}
                ],
            },
            raw_header_key="rfd-rzp-chk",
        )
        with self.assertRaises(DRFValidationError):
            pay_services.initiate_or_retry_payment(
                data["buyer"],
                rzp_ord["id"],
                provider_name=PaymentProviderType.RAZORPAY_ROUTE,
                raw_header_key="rfd-rzp-init",
            )
