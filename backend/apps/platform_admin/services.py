import uuid

from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.inventory import services as inv_services
from apps.malls.models import Mall, MallLease, MallLeaseStatus, MallStatus
from apps.organizations.models import Organization
from apps.payments.models import SellerKYCStatus, SellerMerchantProfile
from apps.shops import services as shop_services
from apps.shops.models import Shop, ShopStatus

from .models import (
    PlatformAuditAction,
    PlatformAuditLog,
    PlatformOperatorRole,
    PlatformSuspensionState,
    PlatformTargetType,
)
from .permissions import resolve_platform_operator


def _extract_request_id(request) -> str:
    if request is None:
        return ""
    raw = request.headers.get("X-Request-ID") or request.headers.get("X-Correlation-ID") or ""
    return str(raw).strip()[:128]


def _normalize_reason(reason: str) -> str:
    cleaned = (reason or "").strip()
    if not cleaned:
        raise ValidationError({"reason": "A non-blank governance reason is required."})
    return cleaned[:500]


def _authorize_platform_actor(actor, *, admin_required: bool = True, request=None):
    allowed, role = resolve_platform_operator(actor, request=request)
    if not allowed:
        raise PermissionDenied("Active platform operator authorization required.")
    if admin_required and role != PlatformOperatorRole.PLATFORM_ADMIN:
        raise PermissionDenied("Platform Administrator role required for this operation.")
    return role


def _record_audit(
    *,
    actor,
    action: str,
    target_type: str,
    target_id,
    organization=None,
    reason: str,
    previous_state: dict,
    new_state: dict,
    request=None,
) -> PlatformAuditLog:
    return PlatformAuditLog.objects.create(
        actor=actor,
        actor_email=getattr(actor, "email", "") or str(actor.pk),
        action=action,
        target_type=target_type,
        target_id=target_id,
        organization=organization,
        reason=_normalize_reason(reason),
        previous_state=previous_state,
        new_state=new_state,
        request_id=_extract_request_id(request),
    )


def _upsert_suspension_state(*, target_type: str, target_id, prior_status: str, actor):
    obj, created = PlatformSuspensionState.objects.select_for_update().get_or_create(
        target_type=target_type,
        target_id=target_id,
        defaults={
            "prior_status": prior_status,
            "is_active": True,
            "suspended_by": actor,
        },
    )
    if not created:
        obj.prior_status = prior_status
        obj.is_active = True
        obj.suspended_by = actor
        obj.suspended_at = timezone.now()
        obj.reinstated_by = None
        obj.reinstated_at = None
        obj.save(
            update_fields=[
                "prior_status",
                "is_active",
                "suspended_by",
                "suspended_at",
                "reinstated_by",
                "reinstated_at",
            ]
        )
    return obj


# =============================================================================
# SERIALIZERS (SAFE OPERATIONAL FIELDS ONLY — ZERO SECRETS OR SHOP PRIVATE DATA)
# =============================================================================


def serialize_platform_organization_dict(org: Organization) -> dict:
    return {
        "id": str(org.id),
        "name": org.name,
        "slug": org.slug,
        "legal_name": org.legal_name,
        "tax_identifier": org.tax_identifier,
        "is_active": org.is_active,
        "shop_count": getattr(org, "shop_count", org.shops.count()),
        "mall_count": getattr(org, "mall_count", org.malls.count()),
        "created_at": org.created_at.isoformat(),
        "updated_at": org.updated_at.isoformat(),
    }


def serialize_platform_shop_dict(shop: Shop) -> dict:
    return {
        "id": str(shop.id),
        "organization_id": str(shop.organization_id),
        "organization_name": shop.organization.name,
        "organization_is_active": shop.organization.is_active,
        "name": shop.name,
        "slug": shop.slug,
        "code": shop.code,
        "shop_type": shop.shop_type,
        "is_marketplace_enabled": shop.is_marketplace_enabled,
        "status": shop.status,
        "branch_count": getattr(shop, "branch_count", shop.branches.count()),
        "created_at": shop.created_at.isoformat(),
        "updated_at": shop.updated_at.isoformat(),
    }


def serialize_platform_mall_dict(mall: Mall) -> dict:
    return {
        "id": str(mall.id),
        "organization_id": str(mall.organization_id),
        "organization_name": mall.organization.name,
        "organization_is_active": mall.organization.is_active,
        "name": mall.name,
        "slug": mall.slug,
        "code": mall.code,
        "city": mall.city,
        "state": mall.state,
        "is_public_directory_enabled": mall.is_public_directory_enabled,
        "status": mall.status,
        "unit_count": getattr(mall, "unit_count", mall.units.count()),
        "active_lease_count": getattr(
            mall,
            "active_lease_count",
            mall.leases.filter(status=MallLeaseStatus.ACTIVE).count(),
        ),
        "created_at": mall.created_at.isoformat(),
        "updated_at": mall.updated_at.isoformat(),
    }


def serialize_platform_kyc_dict(profile: SellerMerchantProfile) -> dict:
    return {
        "id": str(profile.id),
        "shop_id": str(profile.shop_id),
        "shop_name": profile.shop.name,
        "shop_status": profile.shop.status,
        "organization_id": str(profile.shop.organization_id),
        "organization_name": profile.shop.organization.name,
        "provider": profile.provider,
        "provider_account_id": profile.provider_account_id,
        "kyc_status": profile.kyc_status,
        "bank_account_last4": profile.bank_account_last4,
        "settlements_enabled": profile.settlements_enabled,
        "created_at": profile.created_at.isoformat(),
        "updated_at": profile.updated_at.isoformat(),
    }


def serialize_platform_audit_dict(log: PlatformAuditLog) -> dict:
    return {
        "id": str(log.id),
        "actor_id": str(log.actor_id),
        "actor_email": log.actor_email,
        "action": log.action,
        "target_type": log.target_type,
        "target_id": str(log.target_id),
        "organization_id": str(log.organization_id) if log.organization_id else None,
        "reason": log.reason,
        "previous_state": log.previous_state,
        "new_state": log.new_state,
        "request_id": log.request_id,
        "created_at": log.created_at.isoformat(),
    }


# =============================================================================
# AGGREGATE PLATFORM HEALTH SUMMARY
# =============================================================================


def get_platform_health_summary(actor, *, request=None) -> dict:
    _authorize_platform_actor(actor, admin_required=False, request=request)

    org_agg = Organization.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(is_active=True)),
        inactive=Count("id", filter=Q(is_active=False)),
    )
    shop_agg = Shop.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(status=ShopStatus.ACTIVE)),
        pending_setup=Count("id", filter=Q(status=ShopStatus.PENDING_SETUP)),
        inactive=Count("id", filter=Q(status=ShopStatus.INACTIVE)),
        suspended=Count("id", filter=Q(status=ShopStatus.SUSPENDED)),
        marketplace_enabled=Count("id", filter=Q(status=ShopStatus.ACTIVE, is_marketplace_enabled=True)),
    )
    mall_agg = Mall.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(status=MallStatus.ACTIVE)),
        pending_setup=Count("id", filter=Q(status=MallStatus.PENDING_SETUP)),
        inactive=Count("id", filter=Q(status=MallStatus.INACTIVE)),
        suspended=Count("id", filter=Q(status=MallStatus.SUSPENDED)),
        active_leases=Count("leases__id", filter=Q(leases__status=MallLeaseStatus.ACTIVE), distinct=True),
    )
    kyc_agg = SellerMerchantProfile.objects.aggregate(
        total=Count("id"),
        not_started=Count("id", filter=Q(kyc_status=SellerKYCStatus.NOT_STARTED)),
        pending_kyc=Count("id", filter=Q(kyc_status=SellerKYCStatus.PENDING_KYC)),
        active=Count("id", filter=Q(kyc_status=SellerKYCStatus.ACTIVE)),
        needs_clarification=Count("id", filter=Q(kyc_status=SellerKYCStatus.NEEDS_CLARIFICATION)),
        suspended=Count("id", filter=Q(kyc_status=SellerKYCStatus.SUSPENDED)),
    )
    audit_count = PlatformAuditLog.objects.count()

    return {
        "organizations": org_agg,
        "shops": shop_agg,
        "malls": {
            "total": mall_agg["total"],
            "active": mall_agg["active"],
            "pending_setup": mall_agg["pending_setup"],
            "inactive": mall_agg["inactive"],
            "suspended": mall_agg["suspended"],
            "active_leases": mall_agg["active_leases"],
        },
        "merchant_kyc": kyc_agg,
        "audit_logs_total": audit_count,
    }


# =============================================================================
# LIST QUERIES (NO N+1 QUERIES)
# =============================================================================


def list_platform_organizations(actor):
    _authorize_platform_actor(actor, admin_required=False)
    return Organization.objects.annotate(
        shop_count=Count("shops", distinct=True),
        mall_count=Count("malls", distinct=True),
    ).order_by("name", "id")


def list_platform_shops(actor):
    _authorize_platform_actor(actor, admin_required=False)
    return (
        Shop.objects.select_related("organization")
        .annotate(branch_count=Count("branches", distinct=True))
        .order_by("name", "id")
    )


def list_platform_malls(actor):
    _authorize_platform_actor(actor, admin_required=False)
    return (
        Mall.objects.select_related("organization")
        .annotate(
            unit_count=Count("units", distinct=True),
            active_lease_count=Count("leases", filter=Q(leases__status=MallLeaseStatus.ACTIVE), distinct=True),
        )
        .order_by("name", "id")
    )


def list_platform_merchant_kyc(actor):
    _authorize_platform_actor(actor, admin_required=False)
    return SellerMerchantProfile.objects.select_related("shop", "shop__organization").order_by("-updated_at", "id")


def list_platform_audit_logs(actor):
    _authorize_platform_actor(actor, admin_required=False)
    return PlatformAuditLog.objects.select_related("actor", "organization").order_by("-created_at", "-id")


# =============================================================================
# GOVERNANCE MUTATIONS (ATOMIC + LOCKED + IMMUTABLE AUDIT LOG)
# =============================================================================


def suspend_organization(org_id, actor, *, reason: str, request=None) -> Organization:
    _authorize_platform_actor(actor, admin_required=True)
    clean_reason = _normalize_reason(reason)

    with transaction.atomic():
        org = Organization.objects.select_for_update().filter(pk=org_id).first()
        if org is None:
            raise Http404("Organization not found.")
        if not org.is_active:
            raise inv_services.ConflictError("Organization is already suspended/inactive.")

        prev_state = {"is_active": org.is_active}
        _upsert_suspension_state(
            target_type=PlatformTargetType.ORGANIZATION,
            target_id=org.id,
            prior_status="ACTIVE",
            actor=actor,
        )
        org.is_active = False
        org.save(update_fields=["is_active", "updated_at"])

        _record_audit(
            actor=actor,
            action=PlatformAuditAction.ORG_SUSPENDED,
            target_type=PlatformTargetType.ORGANIZATION,
            target_id=org.id,
            organization=org,
            reason=clean_reason,
            previous_state=prev_state,
            new_state={"is_active": org.is_active},
            request=request,
        )
        return org


def reinstate_organization(org_id, actor, *, reason: str, request=None) -> Organization:
    _authorize_platform_actor(actor, admin_required=True)
    clean_reason = _normalize_reason(reason)

    with transaction.atomic():
        org = Organization.objects.select_for_update().filter(pk=org_id).first()
        if org is None:
            raise Http404("Organization not found.")
        if org.is_active:
            raise inv_services.ConflictError("Organization is already active.")

        prev_state = {"is_active": org.is_active}
        org.is_active = True
        org.save(update_fields=["is_active", "updated_at"])

        susp_state = (
            PlatformSuspensionState.objects.select_for_update()
            .filter(target_type=PlatformTargetType.ORGANIZATION, target_id=org.id, is_active=True)
            .first()
        )
        if susp_state is not None:
            susp_state.is_active = False
            susp_state.reinstated_by = actor
            susp_state.reinstated_at = timezone.now()
            susp_state.save(update_fields=["is_active", "reinstated_by", "reinstated_at"])

        _record_audit(
            actor=actor,
            action=PlatformAuditAction.ORG_REINSTATED,
            target_type=PlatformTargetType.ORGANIZATION,
            target_id=org.id,
            organization=org,
            reason=clean_reason,
            previous_state=prev_state,
            new_state={"is_active": org.is_active},
            request=request,
        )
        return org


def suspend_shop(shop_id, actor, *, reason: str, request=None) -> Shop:
    _authorize_platform_actor(actor, admin_required=True)
    clean_reason = _normalize_reason(reason)

    with transaction.atomic():
        org_row = Shop.objects.filter(pk=shop_id).values("organization_id").first()
        if org_row is None:
            raise Http404("Shop not found.")
        Organization.objects.select_for_update().get(pk=org_row["organization_id"])
        shop = Shop.objects.select_for_update().select_related("organization").get(pk=shop_id)
        if shop.status == ShopStatus.SUSPENDED:
            raise inv_services.ConflictError("Shop is already suspended.")

        prior_status = shop.status
        _upsert_suspension_state(
            target_type=PlatformTargetType.SHOP,
            target_id=shop.id,
            prior_status=prior_status,
            actor=actor,
        )
        shop = shop_services.platform_suspend_shop(shop.id, actor)
        shop.organization = Organization.objects.get(pk=shop.organization_id)

        _record_audit(
            actor=actor,
            action=PlatformAuditAction.SHOP_SUSPENDED,
            target_type=PlatformTargetType.SHOP,
            target_id=shop.id,
            organization=shop.organization,
            reason=clean_reason,
            previous_state={"status": prior_status},
            new_state={"status": shop.status},
            request=request,
        )
        return shop


def reinstate_shop(shop_id, actor, *, reason: str, request=None) -> Shop:
    _authorize_platform_actor(actor, admin_required=True)
    clean_reason = _normalize_reason(reason)

    with transaction.atomic():
        org_row = Shop.objects.filter(pk=shop_id).values("organization_id").first()
        if org_row is None:
            raise Http404("Shop not found.")
        org = Organization.objects.select_for_update().get(pk=org_row["organization_id"])
        shop = Shop.objects.select_for_update().select_related("organization").get(pk=shop_id)
        if shop.status != ShopStatus.SUSPENDED:
            raise inv_services.ConflictError(f"Only SUSPENDED shops can be reinstated (currently '{shop.status}').")
        if not org.is_active:
            raise inv_services.ConflictError("Cannot reinstate a shop while its organization is suspended/inactive.")

        susp_state = (
            PlatformSuspensionState.objects.select_for_update()
            .filter(target_type=PlatformTargetType.SHOP, target_id=shop.id)
            .first()
        )
        # Preserve intentional prior INACTIVE state; otherwise restore to PENDING_SETUP
        # so owner verifies and reopens branches intentionally without bypassing branch invariants.
        target_status = (
            ShopStatus.INACTIVE
            if (susp_state and susp_state.prior_status == ShopStatus.INACTIVE)
            else ShopStatus.PENDING_SETUP
        )
        prior_recorded = susp_state.prior_status if susp_state else None
        prev_state = {"status": shop.status, "prior_status": prior_recorded}

        shop = shop_services.platform_unsuspend_shop(shop.id, actor, target_status=target_status)
        shop.organization = org

        if susp_state is not None:
            susp_state.is_active = False
            susp_state.reinstated_by = actor
            susp_state.reinstated_at = timezone.now()
            susp_state.save(update_fields=["is_active", "reinstated_by", "reinstated_at"])

        _record_audit(
            actor=actor,
            action=PlatformAuditAction.SHOP_REINSTATED,
            target_type=PlatformTargetType.SHOP,
            target_id=shop.id,
            organization=org,
            reason=clean_reason,
            previous_state=prev_state,
            new_state={"status": shop.status},
            request=request,
        )
        return shop


def suspend_mall(mall_id, actor, *, reason: str, request=None) -> Mall:
    _authorize_platform_actor(actor, admin_required=True)
    clean_reason = _normalize_reason(reason)

    with transaction.atomic():
        mall_row = Mall.objects.filter(pk=mall_id).values("organization_id").first()
        if mall_row is None:
            raise Http404("Mall not found.")
        org = Organization.objects.select_for_update().get(pk=mall_row["organization_id"])
        mall = Mall.objects.select_for_update().select_related("organization").get(pk=mall_id)
        if mall.status == MallStatus.SUSPENDED:
            raise inv_services.ConflictError("Mall is already suspended.")

        prior_status = mall.status
        _upsert_suspension_state(
            target_type=PlatformTargetType.MALL,
            target_id=mall.id,
            prior_status=prior_status,
            actor=actor,
        )
        mall.status = MallStatus.SUSPENDED
        mall.save(update_fields=["status", "updated_at"])
        mall.organization = org

        _record_audit(
            actor=actor,
            action=PlatformAuditAction.MALL_SUSPENDED,
            target_type=PlatformTargetType.MALL,
            target_id=mall.id,
            organization=org,
            reason=clean_reason,
            previous_state={"status": prior_status},
            new_state={"status": mall.status},
            request=request,
        )
        return mall


def reinstate_mall(mall_id, actor, *, reason: str, request=None) -> Mall:
    _authorize_platform_actor(actor, admin_required=True)
    clean_reason = _normalize_reason(reason)

    with transaction.atomic():
        mall_row = Mall.objects.filter(pk=mall_id).values("organization_id").first()
        if mall_row is None:
            raise Http404("Mall not found.")
        org = Organization.objects.select_for_update().get(pk=mall_row["organization_id"])
        mall = Mall.objects.select_for_update().select_related("organization").get(pk=mall_id)
        if mall.status != MallStatus.SUSPENDED:
            raise inv_services.ConflictError(f"Only SUSPENDED malls can be reinstated (currently '{mall.status}').")
        if not org.is_active:
            raise inv_services.ConflictError("Cannot reinstate a mall while its organization is suspended/inactive.")

        susp_state = (
            PlatformSuspensionState.objects.select_for_update()
            .filter(target_type=PlatformTargetType.MALL, target_id=mall.id)
            .first()
        )
        allowed_restore = {MallStatus.ACTIVE, MallStatus.INACTIVE, MallStatus.PENDING_SETUP}
        target_status = (
            susp_state.prior_status
            if (susp_state and susp_state.prior_status in allowed_restore)
            else MallStatus.PENDING_SETUP
        )
        prev_state = {"status": mall.status, "prior_status": susp_state.prior_status if susp_state else None}

        mall.status = target_status
        mall.save(update_fields=["status", "updated_at"])
        mall.organization = org

        if susp_state is not None:
            susp_state.is_active = False
            susp_state.reinstated_by = actor
            susp_state.reinstated_at = timezone.now()
            susp_state.save(update_fields=["is_active", "reinstated_by", "reinstated_at"])

        _record_audit(
            actor=actor,
            action=PlatformAuditAction.MALL_REINSTATED,
            target_type=PlatformTargetType.MALL,
            target_id=mall.id,
            organization=org,
            reason=clean_reason,
            previous_state=prev_state,
            new_state={"status": mall.status},
            request=request,
        )
        return mall


def review_merchant_kyc(profile_id, actor, validated_data: dict, *, request=None) -> SellerMerchantProfile:
    _authorize_platform_actor(actor, admin_required=False)
    clean_reason = _normalize_reason(validated_data.get("reason", ""))
    target_kyc = validated_data["kyc_status"]

    with transaction.atomic():
        profile_row = (
            SellerMerchantProfile.objects.filter(pk=profile_id)
            .select_related("shop")
            .values("id", "shop_id", "shop__organization_id")
            .first()
        )
        if profile_row is None:
            raise Http404("Seller merchant KYC profile not found.")

        org = Organization.objects.select_for_update().get(pk=profile_row["shop__organization_id"])
        shop = Shop.objects.select_for_update().get(pk=profile_row["shop_id"])
        profile = SellerMerchantProfile.objects.select_for_update().get(pk=profile_row["id"])

        if profile.kyc_status == target_kyc and "settlements_enabled" not in validated_data:
            raise inv_services.ConflictError(f"Merchant KYC status is already '{target_kyc}'.")

        prev_state = {
            "kyc_status": profile.kyc_status,
            "settlements_enabled": profile.settlements_enabled,
        }

        if target_kyc == SellerKYCStatus.ACTIVE:
            if not org.is_active or shop.status == ShopStatus.SUSPENDED:
                raise inv_services.ConflictError(
                    "Cannot approve merchant KYC to ACTIVE while the shop or organization is suspended/inactive."
                )
            if not (profile.provider_account_id or "").strip():
                raise ValidationError(
                    {"kyc_status": "Provider linked-account ID must be set before approving KYC to ACTIVE."}
                )
            new_settlements = validated_data.get("settlements_enabled", profile.settlements_enabled)
        else:
            if validated_data.get("settlements_enabled") is True:
                raise ValidationError(
                    {"settlements_enabled": "Settlements cannot remain enabled unless KYC status is ACTIVE."}
                )
            new_settlements = False

        profile.kyc_status = target_kyc
        profile.settlements_enabled = new_settlements
        profile.updated_by = actor
        profile.save(update_fields=["kyc_status", "settlements_enabled", "updated_by", "updated_at"])
        profile.shop = shop
        profile.shop.organization = org

        _record_audit(
            actor=actor,
            action=PlatformAuditAction.KYC_REVIEWED,
            target_type=PlatformTargetType.MERCHANT_KYC,
            target_id=profile.id,
            organization=org,
            reason=clean_reason,
            previous_state=prev_state,
            new_state={
                "kyc_status": profile.kyc_status,
                "settlements_enabled": profile.settlements_enabled,
            },
            request=request,
        )
        return profile
