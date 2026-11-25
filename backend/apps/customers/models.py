import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length, Lower, Trim
from django.db.models.lookups import GreaterThan


class CustomerStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"


class CustomerOperationType(models.TextChoices):
    CUSTOMER_CREATE = "CUSTOMER_CREATE", "Customer Create"
    CUSTOMER_UPDATE = "CUSTOMER_UPDATE", "Customer Update"
    CUSTOMER_DEACTIVATE = "CUSTOMER_DEACTIVATE", "Customer Deactivate"
    CUSTOMER_REACTIVATE = "CUSTOMER_REACTIVATE", "Customer Reactivate"


class ShopCustomerCounter(models.Model):
    """Per-shop locked sequence counter for concurrency-safe customer code allocation (CUS-#####)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.OneToOneField(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="customer_counter",
    )
    next_customer_seq = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "customers_shop_counter"
        verbose_name = "Shop Customer Counter"
        verbose_name_plural = "Shop Customer Counters"
        constraints = [
            models.CheckConstraint(
                condition=Q(next_customer_seq__gte=1),
                name="customers_counter_seq_positive",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code}: next_customer_seq={self.next_customer_seq}"


class Customer(models.Model):
    """Shop-scoped customer directory record (CRM profile without loyalty/wallet/payment data)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="customers",
    )
    home_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="home_customers",
    )
    customer_code = models.CharField(max_length=32)
    full_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=CustomerStatus.choices,
        default=CustomerStatus.ACTIVE,
        db_index=True,
    )
    marketing_opt_in = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_customers",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="updated_customers",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "customers_customer"
        verbose_name = "Customer"
        verbose_name_plural = "Customers"
        ordering = ["full_name", "id"]
        indexes = [
            models.Index(fields=["shop", "status"], name="cust_shop_status_idx"),
            models.Index(fields=["shop", "phone"], name="cust_shop_phone_idx"),
            models.Index(fields=["shop", "created_at"], name="cust_shop_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "customer_code"],
                name="unique_customer_code_per_shop",
            ),
            models.UniqueConstraint(
                fields=["shop", "phone"],
                condition=~Q(phone=""),
                name="unique_customer_phone_per_shop",
            ),
            models.UniqueConstraint(
                "shop",
                Lower("email"),
                condition=~Q(email=""),
                name="unique_customer_email_ci_per_shop",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("full_name")), 0),
                name="customer_full_name_non_blank",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("customer_code")), 0),
                name="customer_code_non_blank",
            ),
        ]

    def clean(self):
        if self.home_branch_id and self.shop_id and self.home_branch.shop_id != self.shop_id:
            raise ValidationError("Customer home branch must belong to the same shop.")

    def __str__(self):
        return f"{self.shop.code} / {self.customer_code} - {self.full_name}"


class CustomerOperation(models.Model):
    """Append-only (ORM-enforced) idempotency envelope for shop customer mutations."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="customer_operations",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="customer_operations",
    )
    operation_type = models.CharField(
        max_length=32,
        choices=CustomerOperationType.choices,
        db_index=True,
    )
    idempotency_key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField(default=201)
    response_payload = models.JSONField(default=dict)
    reference_type = models.CharField(max_length=32, blank=True)
    reference_id = models.UUIDField(null=True, blank=True, db_index=True)
    reference_code = models.CharField(max_length=64, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="customer_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "customers_operation"
        verbose_name = "Customer Operation"
        verbose_name_plural = "Customer Operations"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "idempotency_key"],
                name="unique_customer_op_idempotency_per_shop",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("idempotency_key")), 0),
                name="customer_op_idempotency_key_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("CustomerOperation records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("CustomerOperation records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.shop.code} / {self.operation_type} ({self.idempotency_key})"
