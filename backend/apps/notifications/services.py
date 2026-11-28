import math
import re
import uuid

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.organizations.models import MembershipStatus, Organization, OrganizationMembership

from .models import (
    Notification,
    NotificationCategory,
    NotificationEntityType,
    NotificationRouteKey,
    NotificationType,
)

User = get_user_model()

MAX_TITLE_LENGTH = 160
MAX_MESSAGE_LENGTH = 2000
MAX_DEDUPE_KEY_LENGTH = 160
MAX_METADATA_KEYS = 20
MAX_METADATA_LIST_LEN = 10
MAX_METADATA_STR_LENGTH = 255

_SINGLE_LINE_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_MULTILINE_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UNSAFE_URL_SCHEME_RE = re.compile(r"(https?://|javascript:|data:|vbscript:|//)", re.IGNORECASE)

_FORBIDDEN_METADATA_EXACT_KEYS = frozenset(
    {
        "url",
        "href",
        "link",
        "redirect",
        "redirect_url",
        "target_url",
        "next_url",
        "callback_url",
        "email",
        "buyer_email",
        "phone",
        "phone_number",
        "buyer_phone",
        "address",
        "address_line1",
        "address_line2",
        "pin",
        "otp",
        "ssn",
        "pan",
        "aadhaar",
        "ifsc",
        "access",
        "refresh",
        "authorization",
    }
)
_FORBIDDEN_METADATA_KEY_SUBSTRINGS = (
    "password",
    "passcode",
    "secret",
    "token",
    "api_key",
    "private_key",
    "signature",
    "cvv",
    "card_number",
    "bank_account",
    "_url",
    "url_",
)


def _validate_scalar_metadata_value(key: str, value):
    if isinstance(value, uuid.UUID):
        return str(value)
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValidationError({"metadata": f"Non-finite float value is not permitted for '{key}'."})
        return value
    if isinstance(value, str):
        if _SINGLE_LINE_CONTROL_RE.search(value):
            raise ValidationError({"metadata": f"Control characters are not permitted in metadata '{key}'."})
        if _UNSAFE_URL_SCHEME_RE.search(value):
            raise ValidationError({"metadata": f"Arbitrary URLs are not permitted in metadata '{key}'."})
        cleaned = value.strip()
        if len(cleaned) > MAX_METADATA_STR_LENGTH:
            raise ValidationError(
                {"metadata": f"Metadata string value for '{key}' exceeds {MAX_METADATA_STR_LENGTH} characters."}
            )
        return cleaned
    raise ValidationError(
        {"metadata": f"Unsupported metadata value type for '{key}'. Only scalar primitives are allowed."}
    )


def validate_and_normalize_metadata(raw_metadata) -> dict:
    """Validate structured notification metadata, rejecting URLs, secrets, credentials, and PII."""
    if raw_metadata is None:
        return {}
    if not isinstance(raw_metadata, dict):
        raise ValidationError({"metadata": "metadata must be a JSON object."})
    if len(raw_metadata) > MAX_METADATA_KEYS:
        raise ValidationError({"metadata": f"metadata cannot contain more than {MAX_METADATA_KEYS} keys."})

    normalized = {}
    for raw_key, raw_val in raw_metadata.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise ValidationError({"metadata": "All metadata keys must be non-blank strings."})
        key = raw_key.strip()
        if len(key) > 64 or _SINGLE_LINE_CONTROL_RE.search(key):
            raise ValidationError({"metadata": f"Invalid metadata key '{key[:32]}'."})

        lower_key = key.lower()
        if lower_key in _FORBIDDEN_METADATA_EXACT_KEYS or any(
            bad in lower_key for bad in _FORBIDDEN_METADATA_KEY_SUBSTRINGS
        ):
            raise ValidationError(
                {"metadata": f"Metadata key '{key}' is prohibited (URLs, secrets, and PII are not permitted)."}
            )

        if isinstance(raw_val, list):
            if len(raw_val) > MAX_METADATA_LIST_LEN:
                raise ValidationError(
                    {"metadata": f"Metadata list for '{key}' exceeds {MAX_METADATA_LIST_LEN} items."}
                )
            normalized[key] = [_validate_scalar_metadata_value(key, item) for item in raw_val]
        elif isinstance(raw_val, dict):
            raise ValidationError({"metadata": f"Nested objects are not allowed inside metadata['{key}'] ."})
        else:
            normalized[key] = _validate_scalar_metadata_value(key, raw_val)

    return normalized


def _validate_and_normalize_payload(
    *,
    category: str,
    notification_type: str,
    title: str,
    message: str,
    entity_type: str = "",
    entity_id=None,
    action_route: str = "",
    metadata: dict | None = None,
    dedupe_key: str | None = None,
) -> dict:
    if category not in NotificationCategory.values:
        raise ValidationError({"category": f"Invalid notification category '{category}'."})
    if notification_type not in NotificationType.values:
        raise ValidationError({"notification_type": f"Invalid notification type '{notification_type}'."})

    if not isinstance(title, str) or _SINGLE_LINE_CONTROL_RE.search(title):
        raise ValidationError({"title": "Notification title must be a plain text string without control characters."})
    clean_title = title.strip()
    if not clean_title:
        raise ValidationError({"title": "Notification title cannot be blank."})
    if len(clean_title) > MAX_TITLE_LENGTH:
        raise ValidationError({"title": f"Notification title cannot exceed {MAX_TITLE_LENGTH} characters."})

    if not isinstance(message, str) or _MULTILINE_CONTROL_RE.search(message):
        raise ValidationError({"message": "Notification message must be valid text."})
    clean_message = message.strip()
    if not clean_message:
        raise ValidationError({"message": "Notification message cannot be blank."})
    if len(clean_message) > MAX_MESSAGE_LENGTH:
        raise ValidationError({"message": f"Notification message cannot exceed {MAX_MESSAGE_LENGTH} characters."})

    clean_entity_type = (entity_type or "").strip()
    parsed_entity_id = None
    if entity_id is not None and str(entity_id).strip() != "":
        try:
            parsed_entity_id = uuid.UUID(str(entity_id).strip())
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValidationError({"entity_id": "Invalid entity_id UUID."}) from exc

    if (clean_entity_type == "") != (parsed_entity_id is None):
        raise ValidationError({"entity_type": "entity_type and entity_id must both be provided together or omitted."})
    if clean_entity_type and clean_entity_type not in NotificationEntityType.values:
        raise ValidationError({"entity_type": f"Invalid entity_type '{clean_entity_type}'."})

    clean_action_route = (action_route or "").strip()
    if clean_action_route and clean_action_route not in NotificationRouteKey.values:
        raise ValidationError({"action_route": f"Untrusted or unknown action_route '{clean_action_route}'."})

    clean_metadata = validate_and_normalize_metadata(metadata)

    clean_dedupe = None
    if dedupe_key is not None:
        if not isinstance(dedupe_key, str) or _SINGLE_LINE_CONTROL_RE.search(dedupe_key):
            raise ValidationError({"dedupe_key": "dedupe_key must be a valid string."})
        stripped_dedupe = dedupe_key.strip()
        if not stripped_dedupe:
            raise ValidationError({"dedupe_key": "dedupe_key cannot be blank when provided."})
        if len(stripped_dedupe) > MAX_DEDUPE_KEY_LENGTH:
            raise ValidationError({"dedupe_key": f"dedupe_key cannot exceed {MAX_DEDUPE_KEY_LENGTH} characters."})
        clean_dedupe = stripped_dedupe

    return {
        "category": category,
        "notification_type": notification_type,
        "title": clean_title,
        "message": clean_message,
        "entity_type": clean_entity_type,
        "entity_id": parsed_entity_id,
        "action_route": clean_action_route,
        "metadata": clean_metadata,
        "dedupe_key": clean_dedupe,
    }


def _validate_organization_arg(organization) -> Organization | None:
    if organization is None:
        return None
    if not isinstance(organization, Organization) or organization.pk is None:
        raise ValidationError({"organization": "Invalid organization instance."})
    if not Organization.objects.filter(pk=organization.pk, is_active=True).exists():
        raise ValidationError({"organization": "Target organization does not exist or is inactive."})
    return organization


def _validate_single_recipient(recipient, *, organization: Organization | None = None) -> User:
    if not isinstance(recipient, User) or recipient.pk is None:
        raise ValidationError({"recipient": "Notification recipient must be a valid saved user."})
    if not User.objects.filter(pk=recipient.pk, is_active=True).exists():
        raise ValidationError({"recipient": "Notifications can only be delivered to active user accounts."})
    if organization is not None:
        has_membership = OrganizationMembership.objects.filter(
            organization=organization,
            organization__is_active=True,
            user=recipient,
            status=MembershipStatus.ACTIVE,
        ).exists()
        if not has_membership:
            raise ValidationError(
                {"recipient": "Recipient is not an active member of the target notification organization."}
            )
    return recipient


def _create_single_notification_record(recipient: User, organization: Organization | None, clean_payload: dict) -> Notification:
    dedupe_key = clean_payload["dedupe_key"]
    if dedupe_key is not None:
        existing = Notification.objects.filter(recipient=recipient, dedupe_key=dedupe_key).first()
        if existing is not None:
            return existing

    try:
        with transaction.atomic():
            return Notification.objects.create(
                recipient=recipient,
                organization=organization,
                category=clean_payload["category"],
                notification_type=clean_payload["notification_type"],
                title=clean_payload["title"],
                message=clean_payload["message"],
                is_read=False,
                read_at=None,
                entity_type=clean_payload["entity_type"],
                entity_id=clean_payload["entity_id"],
                action_route=clean_payload["action_route"],
                metadata=clean_payload["metadata"],
                dedupe_key=dedupe_key,
            )
    except IntegrityError:
        if dedupe_key is not None:
            existing = Notification.objects.filter(recipient=recipient, dedupe_key=dedupe_key).first()
            if existing is not None:
                return existing
        raise


def create_notification(
    *,
    recipient,
    category: str,
    notification_type: str,
    title: str,
    message: str,
    organization=None,
    entity_type: str = "",
    entity_id=None,
    action_route: str = "",
    metadata: dict | None = None,
    dedupe_key: str | None = None,
) -> Notification:
    """
    Create one in-app notification for a validated active recipient, enforcing
    same-tenant membership whenever `organization` scope is provided and
    idempotent delivery when `dedupe_key` is provided.
    """
    org_obj = _validate_organization_arg(organization)
    clean_payload = _validate_and_normalize_payload(
        category=category,
        notification_type=notification_type,
        title=title,
        message=message,
        entity_type=entity_type,
        entity_id=entity_id,
        action_route=action_route,
        metadata=metadata,
        dedupe_key=dedupe_key,
    )
    valid_recipient = _validate_single_recipient(recipient, organization=org_obj)
    return _create_single_notification_record(valid_recipient, org_obj, clean_payload)


def create_notifications_for_users(
    *,
    recipients,
    category: str,
    notification_type: str,
    title: str,
    message: str,
    organization=None,
    entity_type: str = "",
    entity_id=None,
    action_route: str = "",
    metadata: dict | None = None,
    dedupe_key: str | None = None,
) -> list[Notification]:
    """
    Atomically create notifications for a deduplicated, verified set of active recipients.
    Rejects cross-tenant or invalid recipients rather than delivering across tenant boundaries.
    """
    org_obj = _validate_organization_arg(organization)
    clean_payload = _validate_and_normalize_payload(
        category=category,
        notification_type=notification_type,
        title=title,
        message=message,
        entity_type=entity_type,
        entity_id=entity_id,
        action_route=action_route,
        metadata=metadata,
        dedupe_key=dedupe_key,
    )

    unique_recipients = []
    seen_ids = set()
    for candidate in recipients or ():
        if not isinstance(candidate, User) or candidate.pk is None:
            raise ValidationError({"recipients": "All recipients must be valid saved users."})
        if candidate.pk not in seen_ids:
            seen_ids.add(candidate.pk)
            unique_recipients.append(candidate)

    if not unique_recipients:
        return []

    active_user_ids = set(
        User.objects.filter(pk__in=seen_ids, is_active=True).values_list("id", flat=True)
    )
    if len(active_user_ids) != len(seen_ids):
        raise ValidationError({"recipients": "All notification recipients must be active user accounts."})

    if org_obj is not None:
        org_member_user_ids = set(
            OrganizationMembership.objects.filter(
                organization=org_obj,
                organization__is_active=True,
                user_id__in=seen_ids,
                status=MembershipStatus.ACTIVE,
            ).values_list("user_id", flat=True)
        )
        if org_member_user_ids != seen_ids:
            raise ValidationError(
                {"recipients": "Cross-tenant delivery rejected: all recipients must be active organization members."}
            )

    created_or_existing = []
    with transaction.atomic():
        for recipient in unique_recipients:
            created_or_existing.append(
                _create_single_notification_record(recipient, org_obj, clean_payload)
            )
    return created_or_existing


# =============================================================================
# SERIALIZATION & USER-SCOPED READ/MARK SERVICES
# =============================================================================


def serialize_notification_dict(notif: Notification) -> dict:
    return {
        "id": str(notif.id),
        "category": notif.category,
        "notification_type": notif.notification_type,
        "title": notif.title,
        "message": notif.message,
        "is_read": notif.is_read,
        "read_at": notif.read_at.isoformat() if notif.read_at else None,
        "organization_id": str(notif.organization_id) if notif.organization_id else None,
        "entity_type": notif.entity_type or None,
        "entity_id": str(notif.entity_id) if notif.entity_id else None,
        "action_route": notif.action_route or None,
        "metadata": notif.metadata or {},
        "created_at": notif.created_at.isoformat(),
    }


def _validate_authenticated_actor(user) -> User:
    if not user or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("Authentication credentials were not provided.")
    if not getattr(user, "is_active", False):
        raise PermissionDenied("Active user account required.")
    return user


def _accessible_notifications_qs(user: User, *, organization_id=None):
    _validate_authenticated_actor(user)
    active_org_ids = OrganizationMembership.objects.filter(
        user=user,
        status=MembershipStatus.ACTIVE,
        organization__is_active=True,
    ).values_list("organization_id", flat=True)

    qs = Notification.objects.filter(recipient=user).filter(
        Q(organization__isnull=True) | Q(organization_id__in=active_org_ids)
    )

    if organization_id is not None:
        has_org_access = OrganizationMembership.objects.filter(
            user=user,
            organization_id=organization_id,
            status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        ).exists()
        if not has_org_access:
            raise PermissionDenied("You do not have active access to this organization's notifications.")
        qs = qs.filter(organization_id=organization_id)

    return qs.order_by("-created_at", "-id")


def list_user_notifications(
    user: User,
    *,
    is_read: bool | None = None,
    category: str | None = None,
    organization_id=None,
):
    qs = _accessible_notifications_qs(user, organization_id=organization_id)
    if is_read is not None:
        qs = qs.filter(is_read=is_read)
    if category is not None:
        if category not in NotificationCategory.values:
            raise ValidationError({"category": f"Invalid notification category '{category}'."})
        qs = qs.filter(category=category)
    return qs


def get_user_notification(user: User, notification_id) -> Notification:
    notif = _accessible_notifications_qs(user).filter(pk=notification_id).first()
    if notif is None:
        raise Http404("Notification not found.")
    return notif


def get_unread_notification_count(user: User, *, organization_id=None) -> int:
    return _accessible_notifications_qs(user, organization_id=organization_id).filter(is_read=False).count()


def mark_notification_as_read(user: User, notification_id) -> Notification:
    _validate_authenticated_actor(user)
    with transaction.atomic():
        notif = (
            _accessible_notifications_qs(user)
            .select_for_update()
            .filter(pk=notification_id)
            .first()
        )
        if notif is None:
            raise Http404("Notification not found.")
        if not notif.is_read:
            notif.is_read = True
            notif.read_at = timezone.now()
            notif.save(update_fields=["is_read", "read_at"])
        return notif


def mark_all_notifications_as_read(user: User, *, organization_id=None) -> dict:
    _validate_authenticated_actor(user)
    with transaction.atomic():
        qs = _accessible_notifications_qs(user, organization_id=organization_id).filter(is_read=False)
        now = timezone.now()
        updated_count = qs.update(is_read=True, read_at=now)
    remaining_unread = get_unread_notification_count(user, organization_id=organization_id)
    return {
        "updated_count": updated_count,
        "unread_count": remaining_unread,
    }
