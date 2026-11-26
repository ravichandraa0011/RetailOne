from django.urls import path

from .views import (
    SellerLedgerEntryListView,
    SellerMerchantProfileView,
    SellerPaymentAllocationListView,
    SellerRefundApproveView,
    SellerRefundExecuteView,
    SellerRefundListCreateView,
    SellerSettlementListCreateView,
)

urlpatterns = [
    path("<uuid:shop_id>/payments/onboarding/", SellerMerchantProfileView.as_view(), name="shop-payments-onboarding"),
    path("<uuid:shop_id>/payments/allocations/", SellerPaymentAllocationListView.as_view(), name="shop-payments-allocations"),
    path("<uuid:shop_id>/refunds/", SellerRefundListCreateView.as_view(), name="shop-refunds"),
    path("<uuid:shop_id>/refunds/<uuid:refund_id>/approve/", SellerRefundApproveView.as_view(), name="shop-refund-approve"),
    path("<uuid:shop_id>/refunds/<uuid:refund_id>/execute/", SellerRefundExecuteView.as_view(), name="shop-refund-execute"),
    path("<uuid:shop_id>/settlements/", SellerSettlementListCreateView.as_view(), name="shop-settlements"),
    path("<uuid:shop_id>/ledger/", SellerLedgerEntryListView.as_view(), name="shop-ledger"),
]
