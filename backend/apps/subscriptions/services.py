from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError

from apps.inventory import services as inv_services
from apps.malls.models import Mall, MallStatus
from apps.notifications import events as notif_events
from apps.organizations.models import Organization
from apps.platform_admin import services as platform_services
from apps.shops.models import Branch, BranchStatus, Shop, ShopStatus

from .models import (
    ALLOWED_SUBSCRIPTION_TRANSITIONS,
    OPEN_SUBSCRIPTION_STATUSES,
    OrganizationSubscription,
    SubscriptionPlan,
    SubscriptionStatus,
)


class QuotaExceededError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Organization subscription quota exceeded."
    default_code = "quota_exceeded"


UNSUBSCRIBED_ALLOW_GRACE = "ALLOW_GRACE"
UNSUBSCRIBED_BLOCK_ALL = "BLOCK_ALL"
OPERATIONAL_SUBSCRIPTION_STATUSES = (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING)


def _get_unsubscribed_policy() -> str:
    policy = str(getattr(settings, "SUBSCRIPTION_UNSUBSCRIBED_POLICY", UNSUBSCRIBED_ALLOW_GRACE) or "").strip().upper()
    if policy not in (UNSUBSCRIBED_ALLOW_GRACE, UNSUBSCRIBED_BLOCK_ALL):
        raise ValidationError(f"Unsupported SUBSCRIPTION_UNSUBSCRIBED_POLICY: '{policy}'.")
    return policy


# =============================================================================
# USAGE CALCULATION (AUTHORITATIVE DATABASE COUNTS)
# Active/Pending/Suspended consume slots; intentionally INACTIVE records do not.
# =============================================================================


def compute_organization_usage(organization: Organization) -> dict:
    return {
        "shops": Shop.objects.filter(organization=organization).exclude(status=ShopStatus.INACTIVE).count(),
        "branches": Branch.objects.filter(shop__organization=organization)
        .exclude(status=BranchStatus.INACTIVE)
        .count(),
        "malls": Mall.objects.filter(organization=organization).exclude(status=MallStatus.INACTIVE).count(),
    }


def _resolve_subscription_snapshot_for_org(org: Organization, *, lock: bool = False):
    """
    Return `(active_or_latest_subscription, is_grace_mode)` for `org`.
    When `lock=True`, acquires `select_for_update()` on `OrganizationSubscription` rows
    following lock order `Organization -> OrganizationSubscription`.
    """
    qs = OrganizationSubscription.objects.filter(organization=org).select_related("plan").order_by("-created_at", "-id")
    if lock:
        qs = qs.select_for_update()
    rows = list(qs)
    if not rows:
        return None, True

    open_sub = next((s for s in rows if s.status in OPEN_SUBSCRIPTION_STATUSES), None)
    if open_sub is not None:
        return open_sub, False
    return rows[0], False


def _enforce_resource_quota_locked(org: Organization, resource_type: str):
    """
    Authoritative, concurrency-safe quota check called inside `with transaction.atomic():`
    AFTER locking `Organization` (`select_for_update()`).
    Canonical lock order: Organization -> OrganizationSubscription -> resource queries.
    """
    sub, is_unsubscribed = _resolve_subscription_snapshot_for_org(org, lock=True)
    if is_unsubscribed:
        if _get_unsubscribed_policy() == UNSUBSCRIBED_ALLOW_GRACE:
            return
        raise QuotaExceededError(
            "An active organization subscription is required before creating shops, branches, or malls."
        )

    today = timezone.localdate()
    if sub.status not in OPERATIONAL_SUBSCRIPTION_STATUSES:
        raise QuotaExceededError(
            f"Organization subscription status '{sub.status}' does not allow creating new {resource_type}."
        )
    if sub.end_date is not None and sub.end_date < today:
        raise QuotaExceededError(
            f"Organization subscription ended on {sub.end_date.isoformat()} and must be renewed or extended."
        )

    plan = sub.plan
    if resource_type == "shops":
        limit = plan.max_shops
        current = Shop.objects.filter(organization=org).exclude(status=ShopStatus.INACTIVE).count()
        singular = "shop"
    elif resource_type == "branches":
        limit = plan.max_branches
        current = Branch.objects.filter(shop__organization=org).exclude(status=BranchStatus.INACTIVE).count()
        singular = "branch"
    elif resource_type == "malls":
        limit = plan.max_malls
        current = Mall.objects.filter(organization=org).exclude(status=MallStatus.INACTIVE).count()
        singular = "mall"
    else:
        raise ValidationError(f"Unsupported quota resource type '{resource_type}'.")

    if limit is not None and current >= limit:
        raise QuotaExceededError(
            f"Subscription plan '{plan.name}' permits at most {limit} non-inactive {resource_type}; "
            f"currently using {current} (cannot allocate another {singular})."
        )


def enforce_shop_quota_locked(org: Organization):
    _enforce_resource_quota_locked(org, "shops")


def enforce_branch_quota_locked(org: Organization):
    _enforce_resource_quota_locked(org, "branches")


def enforce_mall_quota_locked(org: Organization):
    _enforce_resource_quota_locked(org, "malls")


# =============================================================================
# SERIALIZERS (CLEAN PAYLOADS)
# =============================================================================


def serialize_plan_dict(plan: SubscriptionPlan) -> dict:
    return {
        "id": str(plan.id),
        "code": plan.code,
        "name": plan.name,
        "description": plan.description,
        "max_shops": plan.max_shops,
        "max_branches": plan.max_branches,
        "max_malls": plan.max_malls,
        "is_active": plan.is_active,
        "created_at": plan.created_at.isoformat(),
        "updated_at": plan.updated_at.isoformat(),
    }


def serialize_org_subscription_dict(sub: OrganizationSubscription) -> dict:
    return {
        "id": str(sub.id),
        "organization_id": str(sub.organization_id),
        "organization_name": sub.organization.name,
        "plan": serialize_plan_dict(sub.plan),
        "status": sub.status,
        "start_date": sub.start_date.isoformat(),
        "end_date": sub.end_date.isoformat() if sub.end_date else None,
        "notes": sub.notes,
        "assigned_by_id": str(sub.assigned_by_id) if sub.assigned_by_id else None,
        "created_at": sub.created_at.isoformat(),
        "updated_at": sub.updated_at.isoformat(),
    }


def get_organization_subscription_summary(org: Organization) -> dict:
    sub, is_unsubscribed = _resolve_subscription_snapshot_for_org(org, lock=False)
    usage = compute_organization_usage(org)
    today = timezone.localdate()

    if is_unsubscribed:
        policy = _get_unsubscribed_policy()
        can_create_flag = policy == UNSUBSCRIBED_ALLOW_GRACE
        return {
            "organization_id": str(org.id),
            "organization_name": org.name,
            "has_subscription": False,
            "enforcement_policy": "UNSUBSCRIBED_GRACE" if can_create_flag else "UNSUBSCRIBED_BLOCKED",
            "subscription": None,
            "limits": {"max_shops": None, "max_branches": None, "max_malls": None},
            "usage": usage,
            "remaining": {"shops": None, "branches": None, "malls": None},
            "can_create": {"shop": can_create_flag, "branch": can_create_flag, "mall": can_create_flag},
        }

    plan = sub.plan
    limits = {
        "max_shops": plan.max_shops,
        "max_branches": plan.max_branches,
        "max_malls": plan.max_malls,
    }
    remaining = {
        "shops": max(0, plan.max_shops - usage["shops"]) if plan.max_shops is not None else None,
        "branches": max(0, plan.max_branches - usage["branches"]) if plan.max_branches is not None else None,
        "malls": max(0, plan.max_malls - usage["malls"]) if plan.max_malls is not None else None,
    }
    date_ok = sub.end_date is None or sub.end_date >= today
    status_ok = sub.status in OPERATIONAL_SUBSCRIPTION_STATUSES and date_ok
    can_create = {
        "shop": status_ok and (plan.max_shops is None or usage["shops"] < plan.max_shops),
        "branch": status_ok and (plan.max_branches is None or usage["branches"] < plan.max_branches),
        "mall": status_ok and (plan.max_malls is None or usage["malls"] < plan.max_malls),
    }
    return {
        "organization_id": str(org.id),
        "organization_name": org.name,
        "has_subscription": True,
        "enforcement_policy": "SUBSCRIPTION_PLAN",
        "subscription": serialize_org_subscription_dict(sub),
        "limits": limits,
        "usage": usage,
        "remaining": remaining,
        "can_create": can_create,
    }


# =============================================================================
# PLATFORM SUBSCRIPTION GOVERNANCE SERVICES (LOCKED + AUDITED)
# =============================================================================


def list_subscription_plans(actor):
    platform_services._authorize_platform_actor(actor, admin_required=False)
    return SubscriptionPlan.objects.order_by("name", "code", "id")


def create_subscription_plan(actor, validated_data: dict, *, request=None) -> SubscriptionPlan:
    platform_services._authorize_platform_actor(actor, admin_required=True)
    clean_reason = platform_services._normalize_reason(validated_data["reason"])
    code = validated_data["code"].strip().upper()
    name = validated_data["name"].strip()

    with transaction.atomic():
        try:
            with transaction.atomic():
                plan = SubscriptionPlan.objects.create(
                    code=code,
                    name=name,
                    description=(validated_data.get("description") or "").strip(),
                    max_shops=validated_data.get("max_shops"),
                    max_branches=validated_data.get("max_branches"),
                    max_malls=validated_data.get("max_malls"),
                    is_active=bool(validated_data.get("is_active", True)),
                )
        except IntegrityError as exc:
            err = str(exc).lower()
            if "code" in err:
                raise inv_services.ConflictError("A subscription plan with this code already exists.")
            if "name" in err:
                raise inv_services.ConflictError("A subscription plan with this name already exists.")
            raise inv_services.ConflictError("Subscription plan violates uniqueness constraints.")

        platform_services._record_audit(
            actor=actor,
            action="SUBSCRIPTION_PLAN_CREATED",
            target_type="SUBSCRIPTION_PLAN",
            target_id=plan.id,
            organization=None,
            reason=clean_reason,
            previous_state={},
            new_state=serialize_plan_dict(plan),
            request=request,
        )
        return plan


def update_subscription_plan(plan_id, actor, validated_data: dict, *, request=None) -> SubscriptionPlan:
    platform_services._authorize_platform_actor(actor, admin_required=True)
    clean_reason = platform_services._normalize_reason(validated_data["reason"])

    with transaction.atomic():
        plan = SubscriptionPlan.objects.select_for_update().filter(pk=plan_id).first()
        if plan is None:
            raise Http404("Subscription plan not found.")

        prev_state = serialize_plan_dict(plan)
        changed = False
        for field in ("name", "description", "max_shops", "max_branches", "max_malls", "is_active"):
            if field in validated_data:
                val = validated_data[field]
                if field in ("name", "description") and isinstance(val, str):
                    val = val.strip()
                if getattr(plan, field) != val:
                    setattr(plan, field, val)
                    changed = True

        if not changed:
            raise inv_services.ConflictError("No changes supplied for subscription plan.")

        try:
            with transaction.atomic():
                plan.save()
        except IntegrityError as exc:
            if "name" in str(exc).lower():
                raise inv_services.ConflictError("A subscription plan with this name already exists.")
            raise inv_services.ConflictError("Subscription plan update violates constraints.")

        platform_services._record_audit(
            actor=actor,
            action="SUBSCRIPTION_PLAN_UPDATED",
            target_type="SUBSCRIPTION_PLAN",
            target_id=plan.id,
            organization=None,
            reason=clean_reason,
            previous_state=prev_state,
            new_state=serialize_plan_dict(plan),
            request=request,
        )
        return plan


def list_organization_subscriptions(actor):
    platform_services._authorize_platform_actor(actor, admin_required=False)
    return OrganizationSubscription.objects.select_related("organization", "plan").order_by("-created_at", "-id")


def assign_organization_subscription(org_id, actor, validated_data: dict, *, request=None) -> OrganizationSubscription:
    platform_services._authorize_platform_actor(actor, admin_required=True)
    clean_reason = platform_services._normalize_reason(validated_data["reason"])
    plan_id = validated_data["plan_id"]
    target_status = validated_data.get("status", SubscriptionStatus.ACTIVE)
    start_date = validated_data.get("start_date") or timezone.localdate()
    end_date = validated_data.get("end_date")
    notes = (validated_data.get("notes") or "").strip()

    with transaction.atomic():
        org = Organization.objects.select_for_update().filter(pk=org_id).first()
        if org is None:
            raise Http404("Organization not found.")
        plan = SubscriptionPlan.objects.select_for_update().filter(pk=plan_id).first()
        if plan is None:
            raise ValidationError({"plan_id": "Subscription plan not found."})
        if not plan.is_active:
            raise inv_services.ConflictError("Cannot assign an inactive subscription plan.")

        open_subs = list(
            OrganizationSubscription.objects.select_for_update()
            .filter(organization=org, status__in=list(OPEN_SUBSCRIPTION_STATUSES))
            .select_related("plan")
            .order_by("created_at", "id")
        )
        prev_state = {}
        today = timezone.localdate()
        for existing in open_subs:
            if existing.plan_id == plan.id and existing.status == target_status:
                raise inv_services.ConflictError(
                    f"Organization already holds '{plan.code}' in status '{target_status}'."
                )
            prev_state = {
                "subscription_id": str(existing.id),
                "plan_code": existing.plan.code,
                "status": existing.status,
            }
            existing.status = SubscriptionStatus.CANCELLED
            if existing.end_date is None:
                existing.end_date = today if today >= existing.start_date else existing.start_date
            existing.save(update_fields=["status", "end_date", "updated_at"])

        new_sub = OrganizationSubscription.objects.create(
            organization=org,
            plan=plan,
            status=target_status,
            start_date=start_date,
            end_date=end_date,
            notes=notes,
            assigned_by=actor,
        )
        new_sub.organization = org
        new_sub.plan = plan

        audit_log = platform_services._record_audit(
            actor=actor,
            action="SUBSCRIPTION_ASSIGNED",
            target_type="ORGANIZATION_SUBSCRIPTION",
            target_id=new_sub.id,
            organization=org,
            reason=clean_reason,
            previous_state=prev_state,
            new_state={
                "subscription_id": str(new_sub.id),
                "plan_code": plan.code,
                "status": new_sub.status,
                "start_date": new_sub.start_date.isoformat(),
                "end_date": new_sub.end_date.isoformat() if new_sub.end_date else None,
            },
            request=request,
        )

    notif_events.notify_subscription_event(
        subscription=new_sub,
        audit_log_id=audit_log.id,
        is_assignment=True,
    )
    return new_sub


def transition_organization_subscription_status(
    subscription_id, actor, validated_data: dict, *, request=None
) -> OrganizationSubscription:
    platform_services._authorize_platform_actor(actor, admin_required=True)
    clean_reason = platform_services._normalize_reason(validated_data["reason"])
    target_status = validated_data["status"]

    with transaction.atomic():
        sub_row = (
            OrganizationSubscription.objects.filter(pk=subscription_id)
            .values("id", "organization_id")
            .first()
        )
        if sub_row is None:
            raise Http404("Organization subscription not found.")

        org = Organization.objects.select_for_update().get(pk=sub_row["organization_id"])
        sub = (
            OrganizationSubscription.objects.select_for_update()
            .select_related("plan")
            .get(pk=sub_row["id"])
        )

        allowed_targets = ALLOWED_SUBSCRIPTION_TRANSITIONS.get(sub.status, set())
        if target_status not in allowed_targets:
            raise inv_services.ConflictError(
                f"Cannot transition subscription from '{sub.status}' to '{target_status}'."
            )

        prev_state = {
            "status": sub.status,
            "end_date": sub.end_date.isoformat() if sub.end_date else None,
        }

        sub.status = target_status
        if "end_date" in validated_data:
            new_end = validated_data["end_date"]
            if new_end is not None and new_end < sub.start_date:
                raise ValidationError({"end_date": "End date cannot precede start date."})
            sub.end_date = new_end
        elif target_status in (SubscriptionStatus.EXPIRED, SubscriptionStatus.CANCELLED) and sub.end_date is None:
            today = timezone.localdate()
            sub.end_date = today if today >= sub.start_date else sub.start_date

        if "notes" in validated_data:
            sub.notes = (validated_data["notes"] or "").strip()

        sub.save(update_fields=["status", "end_date", "notes", "updated_at"])
        sub.organization = org

        audit_log = platform_services._record_audit(
            actor=actor,
            action="SUBSCRIPTION_STATUS_CHANGED",
            target_type="ORGANIZATION_SUBSCRIPTION",
            target_id=sub.id,
            organization=org,
            reason=clean_reason,
            previous_state=prev_state,
            new_state={
                "status": sub.status,
                "end_date": sub.end_date.isoformat() if sub.end_date else None,
            },
            request=request,
        )

    notif_events.notify_subscription_event(
        subscription=sub,
        audit_log_id=audit_log.id,
        is_assignment=False,
        previous_status=prev_state["status"],
    )
    return sub
