from django.urls import path
from apps.shops.views import OrganizationShopListCreateView
from apps.subscriptions.views import OrganizationSubscriptionReadView
from .views import (
    OrganizationListCreateView,
    OrganizationDetailView,
    OrganizationMemberListCreateView,
    OrganizationMemberDetailView,
)

urlpatterns = [
    path('', OrganizationListCreateView.as_view(), name='organization-list-create'),
    path('<uuid:pk>/', OrganizationDetailView.as_view(), name='organization-detail'),
    path('<uuid:pk>/members/', OrganizationMemberListCreateView.as_view(), name='organization-members'),
    path('<uuid:pk>/members/<uuid:member_id>/', OrganizationMemberDetailView.as_view(), name='organization-member-detail'),
    path('<uuid:pk>/shops/', OrganizationShopListCreateView.as_view(), name='organization-shops'),
    path('<uuid:pk>/subscription/', OrganizationSubscriptionReadView.as_view(), name='organization-subscription'),
]
