import logging

from django.contrib.auth import get_user_model
from django.db.models import Q

from apps.malls.models import MallLeaseStatus, MallMembershipStatus, MallRole
from apps.organizations.models import MembershipStatus, OrganizationRole
from apps.shops.models import AssignmentStatus, BranchAccessScope, BranchRole, ShopRole

from .models import (
    NotificationCategory,
    NotificationEntityType,
    NotificationRouteKey,
    NotificationType,
)
from .services import create_notification, create_notifications_for_users

User = get_user_model()
logger = logging.getLogger(__name__)


# =============================================================================
# VERIFIED TENANT RECIPIENT RESOLVERS (STRICT ROLE & BRANCH SCOPING)
# =============================================================================


def resolve_shop_order_recipients(shop, fulfillment_branch) -> list[User]:
    """
    Resolve active users authorized to manage/view orders for `(shop, fulfillment_branch)`
    inside `shop.organization`, respecting ASSIGNED_BRANCHES staff isolation.
    """
    org_id = shop.organization_id
    return list(
        User.objects.filter(
            is_active=True,
            organization_memberships__organization_id=org_id,
            organization_memberships__organization__is_active=True,
            organization_memberships__status=MembershipStatus.ACTIVE,
        )
        .filter(
            Q(organization_memberships__role__in=[OrganizationRole.OWNER, OrganizationRole.ADMIN])
            | Q(
                organization_memberships__shop_memberships__shop_id=shop.id,
                organization_memberships__shop_memberships__status=AssignmentStatus.ACTIVE,
                organization_memberships__shop_memberships__role=ShopRole.SHOP_OWNER,
            )
            | Q(
                organization_memberships__shop_memberships__shop_id=shop.id,
                organization_memberships__shop_memberships__status=AssignmentStatus.ACTIVE,
                organization_memberships__shop_memberships__scope=BranchAccessScope.ALL_BRANCHES,
                organization_memberships__shop_memberships__role__in=[
                    ShopRole.SHOP_MANAGER,
                    ShopRole.SHOP_STAFF,
                ],
            )
            | Q(
                organization_memberships__shop_memberships__shop_id=shop.id,
                organization_memberships__shop_memberships__status=AssignmentStatus.ACTIVE,
                organization_memberships__shop_memberships__scope=BranchAccessScope.ASSIGNED_BRANCHES,
                organization_memberships__shop_memberships__role__in=[
                    ShopRole.SHOP_MANAGER,
                    ShopRole.SHOP_STAFF,
                ],
                organization_memberships__shop_memberships__branch_assignments__branch_id=fulfillment_branch.id,
                organization_memberships__shop_memberships__branch_assignments__status=AssignmentStatus.ACTIVE,
                organization_memberships__shop_memberships__branch_assignments__role__in=[
                    BranchRole.BRANCH_MANAGER,
                    BranchRole.BRANCH_STAFF,
                ],
            )
        )
        .distinct()
        .order_by("id")
    )


def resolve_shop_lease_recipients(shop) -> list[User]:
    """Resolve active shop-wide managers/owners authorized to manage shop mall leases."""
    org_id = shop.organization_id
    return list(
        User.objects.filter(
            is_active=True,
            organization_memberships__organization_id=org_id,
            organization_memberships__organization__is_active=True,
            organization_memberships__status=MembershipStatus.ACTIVE,
        )
        .filter(
            Q(organization_memberships__role__in=[OrganizationRole.OWNER, OrganizationRole.ADMIN])
            | Q(
                organization_memberships__shop_memberships__shop_id=shop.id,
                organization_memberships__shop_memberships__status=AssignmentStatus.ACTIVE,
                organization_memberships__shop_memberships__role=ShopRole.SHOP_OWNER,
            )
            | Q(
                organization_memberships__shop_memberships__shop_id=shop.id,
                organization_memberships__shop_memberships__status=AssignmentStatus.ACTIVE,
                organization_memberships__shop_memberships__role=ShopRole.SHOP_MANAGER,
                organization_memberships__shop_memberships__scope=BranchAccessScope.ALL_BRANCHES,
            )
        )
        .distinct()
        .order_by("id")
    )


def resolve_mall_lease_recipients(mall) -> list[User]:
    """Resolve active mall administrators and leasing managers authorized to manage mall leases."""
    org_id = mall.organization_id
    return list(
        User.objects.filter(
            is_active=True,
            organization_memberships__organization_id=org_id,
            organization_memberships__organization__is_active=True,
            organization_memberships__status=MembershipStatus.ACTIVE,
        )
        .filter(
            Q(organization_memberships__role__in=[OrganizationRole.OWNER, OrganizationRole.ADMIN])
            | Q(
                organization_memberships__mall_memberships__mall_id=mall.id,
                organization_memberships__mall_memberships__status=MallMembershipStatus.ACTIVE,
                organization_memberships__mall_memberships__role__in=[
                    MallRole.MALL_ADMIN,
                    MallRole.LEASING_MANAGER,
                ],
            )
        )
        .distinct()
        .order_by("id")
    )


def resolve_org_subscription_recipients(organization) -> list[User]:
    """Resolve active organization owners and administrators for subscription lifecycle notices."""
    return list(
        User.objects.filter(
            is_active=True,
            organization_memberships__organization_id=organization.id,
            organization_memberships__organization__is_active=True,
            organization_memberships__status=MembershipStatus.ACTIVE,
            organization_memberships__role__in=[OrganizationRole.OWNER, OrganizationRole.ADMIN],
        )
        .distinct()
        .order_by("id")
    )


# =============================================================================
# DOMAIN EVENT NOTIFICATION EMITTERS (POST-TRANSACTION SAFE & IDEMPOTENT)
# =============================================================================


def _safe_dispatch(event_label: str, callback) -> None:
    """
    Execute non-blocking in-app notification creation so a secondary notification error
    never breaks or falsifies an already-committed business transaction.
    """
    try:
        callback()
    except Exception:
        logger.exception("Notification dispatch failed for event '%s'.", event_label)


def notify_shop_orders_placed(order_entries: list[dict]) -> None:
    """Notify shop/branch fulfillment personnel for each newly placed ShopOrder."""
    for entry in order_entries:
        def _send(entry=entry):
            shop = entry["shop"]
            branch = entry["branch"]
            recipients = resolve_shop_order_recipients(shop, branch)
            if not recipients:
                return
            order_number = entry["order_number"]
            fulfillment_label = "Delivery" if entry["fulfillment_type"] == "DELIVERY" else "Store Pickup"
            create_notifications_for_users(
                recipients=recipients,
                organization=shop.organization,
                category=NotificationCategory.ORDER,
                notification_type=NotificationType.ORDER_PLACED,
                title=f"New order {order_number}"[:160],
                message=f"Marketplace order {order_number} ({fulfillment_label}) was placed for {shop.name} ({branch.name}).",
                entity_type=NotificationEntityType.SHOP_ORDER,
                entity_id=entry["shop_order_id"],
                action_route=NotificationRouteKey.SHOP_ORDERS,
                metadata={
                    "shop_id": str(shop.id),
                    "shop_name": shop.name[:120],
                    "branch_id": str(branch.id),
                    "branch_name": branch.name[:120],
                    "shop_order_id": str(entry["shop_order_id"]),
                    "order_number": order_number,
                    "fulfillment_type": entry["fulfillment_type"],
                    "status": entry["status"],
                },
                dedupe_key=f"shop_order_placed:{entry['shop_order_id']}",
            )

        _safe_dispatch(f"shop_order_placed:{entry.get('shop_order_id')}", _send)


def notify_buyer_order_status_changed(
    *,
    buyer,
    mkt_order,
    shop_order,
    history_id,
    from_status: str,
    to_status: str,
) -> None:
    """Notify marketplace buyer when a seller advances or cancels their ShopOrder."""
    if not buyer or not getattr(buyer, "is_active", False):
        return

    def _send():
        status_label = to_status.replace("_", " ").title()
        is_cancelled = "CANCELLED" in to_status
        notif_type = NotificationType.ORDER_CANCELLED if is_cancelled else NotificationType.ORDER_STATUS_CHANGED
        create_notification(
            recipient=buyer,
            organization=None,
            category=NotificationCategory.ORDER,
            notification_type=notif_type,
            title=f"Order {shop_order.order_number}: {status_label}"[:160],
            message=(
                f"Your order {shop_order.order_number} from {shop_order.shop_name_snapshot} "
                f"is now {status_label}."
            ),
            entity_type=NotificationEntityType.SHOP_ORDER,
            entity_id=shop_order.id,
            action_route=NotificationRouteKey.BUYER_ORDER_DETAIL,
            metadata={
                "marketplace_order_id": str(mkt_order.id),
                "marketplace_order_number": mkt_order.order_number,
                "shop_order_id": str(shop_order.id),
                "order_number": shop_order.order_number,
                "shop_name": shop_order.shop_name_snapshot[:120],
                "from_status": from_status,
                "to_status": to_status,
            },
            dedupe_key=f"order_status_history:{history_id}",
        )

    _safe_dispatch(f"order_status_history:{history_id}", _send)


def notify_seller_orders_cancelled_by_buyer(cancelled_entries: list[dict]) -> None:
    """Notify shop/branch fulfillment personnel when a buyer cancels ShopOrder(s)."""
    for entry in cancelled_entries:
        def _send(entry=entry):
            shop = entry["shop"]
            branch = entry["branch"]
            recipients = resolve_shop_order_recipients(shop, branch)
            if not recipients:
                return
            order_number = entry["order_number"]
            create_notifications_for_users(
                recipients=recipients,
                organization=shop.organization,
                category=NotificationCategory.ORDER,
                notification_type=NotificationType.ORDER_CANCELLED,
                title=f"Order {order_number} cancelled by buyer"[:160],
                message=(
                    f"Marketplace order {order_number} assigned to {branch.name} ({shop.name}) "
                    f"was cancelled by the buyer."
                ),
                entity_type=NotificationEntityType.SHOP_ORDER,
                entity_id=entry["shop_order_id"],
                action_route=NotificationRouteKey.SHOP_ORDERS,
                metadata={
                    "shop_id": str(shop.id),
                    "shop_name": shop.name[:120],
                    "branch_id": str(branch.id),
                    "branch_name": branch.name[:120],
                    "shop_order_id": str(entry["shop_order_id"]),
                    "order_number": order_number,
                    "from_status": entry["from_status"],
                    "to_status": entry["to_status"],
                },
                dedupe_key=f"order_status_history:{entry['history_id']}",
            )

        _safe_dispatch(f"buyer_cancelled:{entry.get('history_id')}", _send)


def notify_lease_event(*, lease, event: str, target_side: str, operation_id) -> None:
    """
    Notify verified counterparty operators of MallLease lifecycle events without
    cross-exposing private shop SaaS operations to mall tenants (ADR 04).
    """
    def _send():
        mall = lease.mall
        shop = lease.shop
        branch = lease.branch
        unit = lease.unit

        if target_side == "MALL":
            recipients = resolve_mall_lease_recipients(mall)
            organization = mall.organization
            action_route = NotificationRouteKey.MALL_LEASES
        else:
            recipients = resolve_shop_lease_recipients(shop)
            organization = shop.organization
            action_route = NotificationRouteKey.SHOP_MALL_LEASES

        if not recipients:
            return

        unit_ref = f"Unit {unit.unit_number}"
        event_specs = {
            "INVITED": (
                NotificationType.LEASE_INVITED,
                f"Mall lease invitation: {mall.name} ({unit_ref})",
                f"{mall.name} invited {shop.name} ({branch.name}) to lease {unit_ref} ({lease.lease_number}).",
            ),
            "REQUESTED": (
                NotificationType.LEASE_REQUESTED,
                f"New lease request: {shop.name} for {unit_ref}",
                f"{shop.name} ({branch.name}) requested a lease on {unit_ref} at {mall.name} ({lease.lease_number}).",
            ),
            "APPROVED": (
                NotificationType.LEASE_APPROVED,
                f"Lease activated: {lease.lease_number} ({unit_ref})",
                f"Lease {lease.lease_number} for {shop.name} ({branch.name}) at {mall.name} {unit_ref} is now ACTIVE.",
            ),
            "REJECTED": (
                NotificationType.LEASE_REJECTED,
                f"Lease closed: {lease.lease_number} ({lease.status})",
                f"Pending lease {lease.lease_number} for {shop.name} ({branch.name}) at {mall.name} {unit_ref} is now {lease.status}.",
            ),
            "TERMINATED": (
                NotificationType.LEASE_TERMINATED,
                f"Lease terminated: {lease.lease_number} ({unit_ref})",
                f"Lease {lease.lease_number} between {mall.name} ({unit_ref}) and {shop.name} ({branch.name}) was terminated.",
            ),
        }
        notif_type, raw_title, raw_message = event_specs[event]

        create_notifications_for_users(
            recipients=recipients,
            organization=organization,
            category=NotificationCategory.LEASE,
            notification_type=notif_type,
            title=raw_title[:160],
            message=raw_message,
            entity_type=NotificationEntityType.MALL_LEASE,
            entity_id=lease.id,
            action_route=action_route,
            metadata={
                "lease_id": str(lease.id),
                "lease_number": lease.lease_number,
                "mall_id": str(mall.id),
                "mall_name": mall.name[:120],
                "unit_id": str(unit.id),
                "unit_number": unit.unit_number,
                "shop_id": str(shop.id),
                "shop_name": shop.name[:120],
                "branch_id": str(branch.id),
                "status": lease.status,
            },
            dedupe_key=f"mall_op:{operation_id}:{lease.id}",
        )

    _safe_dispatch(f"lease:{event}:{lease.id}", _send)


def notify_competing_leases_auto_rejected(*, competing_leases: list, operation_id) -> None:
    """Notify shop managers if their pending request on a unit was closed when another lease activated."""
    for comp in competing_leases:
        if comp.status != MallLeaseStatus.REJECTED:
            continue

        def _send(comp=comp):
            recipients = resolve_shop_lease_recipients(comp.shop)
            if not recipients:
                return
            create_notifications_for_users(
                recipients=recipients,
                organization=comp.shop.organization,
                category=NotificationCategory.LEASE,
                notification_type=NotificationType.LEASE_REJECTED,
                title=f"Lease closed: {comp.lease_number} (Unit {comp.unit.unit_number})"[:160],
                message=(
                    f"Lease request {comp.lease_number} for {comp.shop.name} ({comp.branch.name}) "
                    f"at {comp.mall.name} Unit {comp.unit.unit_number} was closed because the unit was leased."
                ),
                entity_type=NotificationEntityType.MALL_LEASE,
                entity_id=comp.id,
                action_route=NotificationRouteKey.SHOP_MALL_LEASES,
                metadata={
                    "lease_id": str(comp.id),
                    "lease_number": comp.lease_number,
                    "mall_id": str(comp.mall_id),
                    "mall_name": comp.mall.name[:120],
                    "unit_id": str(comp.unit_id),
                    "unit_number": comp.unit.unit_number,
                    "shop_id": str(comp.shop_id),
                    "shop_name": comp.shop.name[:120],
                    "branch_id": str(comp.branch_id),
                    "status": comp.status,
                },
                dedupe_key=f"mall_op:{operation_id}:competing_rejected:{comp.id}",
            )

        _safe_dispatch(f"competing_lease_rejected:{comp.id}", _send)


def notify_subscription_event(
    *,
    subscription,
    audit_log_id,
    is_assignment: bool,
    previous_status: str | None = None,
) -> None:
    """Notify active organization Owners and Admins when a subscription is assigned or transitions status."""
    def _send():
        org = subscription.organization
        plan = subscription.plan
        recipients = resolve_org_subscription_recipients(org)
        if not recipients:
            return

        if is_assignment:
            notif_type = NotificationType.SUBSCRIPTION_ASSIGNED
            title = f"Subscription plan assigned: {plan.name}"
            message = (
                f"{org.name} was assigned the {plan.name} ({plan.code}) subscription plan "
                f"with status {subscription.status}."
            )
        else:
            notif_type = NotificationType.SUBSCRIPTION_STATUS_CHANGED
            title = f"Subscription status updated: {subscription.status}"
            prev_phrase = f" from {previous_status}" if previous_status else ""
            message = (
                f"Subscription for {org.name} ({plan.code}) transitioned{prev_phrase} to {subscription.status}."
            )

        metadata = {
            "organization_id": str(org.id),
            "subscription_id": str(subscription.id),
            "plan_code": plan.code,
            "plan_name": plan.name[:120],
            "status": subscription.status,
        }
        if previous_status:
            metadata["previous_status"] = previous_status

        create_notifications_for_users(
            recipients=recipients,
            organization=org,
            category=NotificationCategory.SUBSCRIPTION,
            notification_type=notif_type,
            title=title[:160],
            message=message,
            entity_type=NotificationEntityType.ORGANIZATION_SUBSCRIPTION,
            entity_id=subscription.id,
            action_route=NotificationRouteKey.ORG_SUBSCRIPTION,
            metadata=metadata,
            dedupe_key=f"platform_audit:{audit_log_id}",
        )

    _safe_dispatch(f"subscription:{audit_log_id}", _send)
