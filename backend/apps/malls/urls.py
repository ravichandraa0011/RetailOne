from django.urls import path

from .views import (
    MallDetailView,
    MallFloorListCreateView,
    MallLeaseApproveView,
    MallLeaseInviteView,
    MallLeaseListView,
    MallLeaseRejectView,
    MallLeaseTerminateView,
    MallListCreateView,
    MallMemberDetailView,
    MallMemberListCreateView,
    MallSummaryView,
    MallUnitListCreateView,
)

urlpatterns = [
    path("", MallListCreateView.as_view(), name="mall-list-create"),
    path("<uuid:mall_id>/", MallDetailView.as_view(), name="mall-detail"),
    path("<uuid:mall_id>/members/", MallMemberListCreateView.as_view(), name="mall-members"),
    path("<uuid:mall_id>/members/<uuid:member_id>/", MallMemberDetailView.as_view(), name="mall-member-detail"),
    path("<uuid:mall_id>/floors/", MallFloorListCreateView.as_view(), name="mall-floors"),
    path("<uuid:mall_id>/units/", MallUnitListCreateView.as_view(), name="mall-units"),
    path("<uuid:mall_id>/leases/", MallLeaseListView.as_view(), name="mall-leases"),
    path("<uuid:mall_id>/summary/", MallSummaryView.as_view(), name="mall-summary"),
    path("<uuid:mall_id>/leases/invite/", MallLeaseInviteView.as_view(), name="mall-lease-invite"),
    path("<uuid:mall_id>/leases/<uuid:lease_id>/approve/", MallLeaseApproveView.as_view(), name="mall-lease-approve"),
    path("<uuid:mall_id>/leases/<uuid:lease_id>/reject/", MallLeaseRejectView.as_view(), name="mall-lease-reject"),
    path(
        "<uuid:mall_id>/leases/<uuid:lease_id>/terminate/",
        MallLeaseTerminateView.as_view(),
        name="mall-lease-terminate",
    ),
]
