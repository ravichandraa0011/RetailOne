from django.urls import path

from .views import (
    PlatformOrganizationSubscriptionAssignView,
    PlatformOrganizationSubscriptionListView,
    PlatformOrganizationSubscriptionTransitionView,
    PlatformSubscriptionPlanDetailView,
    PlatformSubscriptionPlanListCreateView,
)

urlpatterns = [
    path("plans/", PlatformSubscriptionPlanListCreateView.as_view(), name="platform-subscription-plans"),
    path("plans/<uuid:plan_id>/", PlatformSubscriptionPlanDetailView.as_view(), name="platform-subscription-plan-detail"),
    path(
        "subscriptions/",
        PlatformOrganizationSubscriptionListView.as_view(),
        name="platform-organization-subscriptions",
    ),
    path(
        "organizations/<uuid:org_id>/subscription/assign/",
        PlatformOrganizationSubscriptionAssignView.as_view(),
        name="platform-organization-subscription-assign",
    ),
    path(
        "subscriptions/<uuid:subscription_id>/transition/",
        PlatformOrganizationSubscriptionTransitionView.as_view(),
        name="platform-organization-subscription-transition",
    ),
]
