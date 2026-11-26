from django.urls import path

from .views import (
    BuyerOrderPaymentDetailView,
    BuyerOrderRefundListCreateView,
    BuyerPaymentCancelView,
    BuyerPaymentInitiateView,
    BuyerPaymentRetryView,
    BuyerPaymentVerifyView,
    BuyerSandboxSimulateView,
)

urlpatterns = [
    path("orders/<uuid:order_id>/payment/", BuyerOrderPaymentDetailView.as_view(), name="marketplace-buyer-order-payment"),
    path("orders/<uuid:order_id>/payments/initiate/", BuyerPaymentInitiateView.as_view(), name="marketplace-buyer-payment-initiate"),
    path("orders/<uuid:order_id>/payments/retry/", BuyerPaymentRetryView.as_view(), name="marketplace-buyer-payment-retry"),
    path("orders/<uuid:order_id>/payments/verify/", BuyerPaymentVerifyView.as_view(), name="marketplace-buyer-payment-verify"),
    path("orders/<uuid:order_id>/payments/cancel/", BuyerPaymentCancelView.as_view(), name="marketplace-buyer-payment-cancel"),
    path(
        "orders/<uuid:order_id>/payments/sandbox-simulate/",
        BuyerSandboxSimulateView.as_view(),
        name="marketplace-buyer-payment-sandbox-simulate",
    ),
    path("orders/<uuid:order_id>/refunds/", BuyerOrderRefundListCreateView.as_view(), name="marketplace-buyer-order-refunds"),
]
