import io
import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest.mock import patch
from PIL import Image
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connections
from django.test import TransactionTestCase, override_settings
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.catalog.codes import build_catalog_qr_payload
from apps.catalog.models import (
    BarcodeType,
    GenderAudience,
    ItemSerialEvent,
    ItemSerialNumber,
    Product,
    ProductCategory,
    ProductImage,
    ProductPhotoType,
    ProductStatus,
    ProductVariant,
    SerialStatus,
    ShopCatalogCounter,
)
from apps.inventory import services as inv_services
from apps.inventory.models import BranchInventory, ReasonCode, StockMovement
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.shops import services as shop_services
from apps.shops.models import (
    AssignmentStatus,
    BranchAccessScope,
    ShopRole,
    ShopStatus,
)

User = get_user_model()


def _make_image_file(name="shirt.png", fmt="PNG", size=(64, 64), color=(30, 80, 160), content_type="image/png"):
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format=fmt)
    buf.seek(0)
    return SimpleUploadedFile(name, buf.read(), content_type=content_type)


class CatalogAndVariantTests(APITestCase):
    """Comprehensive Phase 5 verification across catalog models, RBAC, images, pricing, and isolation."""

    def setUp(self):
        self.media_dir = tempfile.mkdtemp(prefix="retailone_catalog_test_")
        self.addCleanup(lambda: shutil.rmtree(self.media_dir, ignore_errors=True))

        self.owner1 = User.objects.create_user(email="cat_owner1@r1.test", password="Password123!")
        self.admin1 = User.objects.create_user(email="cat_admin1@r1.test", password="Password123!")
        self.shop_mgr_all = User.objects.create_user(email="cat_mgr_all@r1.test", password="Password123!")
        self.branch_mgr = User.objects.create_user(email="cat_branch_mgr@r1.test", password="Password123!")
        self.shop_staff = User.objects.create_user(email="cat_staff@r1.test", password="Password123!")
        self.shop_viewer = User.objects.create_user(email="cat_viewer@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="cat_outsider@r2.test", password="Password123!")

        self.org1 = Organization.objects.create(name="Knitwear Collective")
        self.org2 = Organization.objects.create(name="Other Merchant Co")

        self.mem_owner1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner1, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_admin1 = OrganizationMembership.objects.create(
            organization=self.org1, user=self.admin1, role=OrganizationRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.mem_mgr_all = OrganizationMembership.objects.create(
            organization=self.org1, user=self.shop_mgr_all, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_branch_mgr = OrganizationMembership.objects.create(
            organization=self.org1, user=self.branch_mgr, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff = OrganizationMembership.objects.create(
            organization=self.org1, user=self.shop_staff, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_viewer = OrganizationMembership.objects.create(
            organization=self.org1, user=self.shop_viewer, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )
        self.mem_outsider = OrganizationMembership.objects.create(
            organization=self.org2, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

        # Shop 1: ACTIVE
        self.shop1 = shop_services.create_shop(
            self.org1.id, self.owner1, {"name": "Downtown Flagship", "code": "DTWN"}, owner_membership_id=self.mem_owner1.id
        )
        self.branch1 = shop_services.create_branch(
            self.shop1.id, self.owner1, {"name": "Main Floor", "code": "MAIN"}
        )
        shop_services.activate_shop(self.shop1.id, self.owner1)
        self.shop1.refresh_from_db()

        shop_services.assign_shop_member(
            self.shop1.id,
            self.owner1,
            self.mem_mgr_all.id,
            ShopRole.SHOP_MANAGER,
            scope=BranchAccessScope.ALL_BRANCHES,
        )
        shop_services.assign_shop_member(
            self.shop1.id,
            self.owner1,
            self.mem_branch_mgr.id,
            ShopRole.SHOP_MANAGER,
            scope=BranchAccessScope.ASSIGNED_BRANCHES,
        )
        shop_services.assign_shop_member(
            self.shop1.id,
            self.owner1,
            self.mem_staff.id,
            ShopRole.SHOP_STAFF,
            scope=BranchAccessScope.ALL_BRANCHES,
        )
        shop_services.assign_shop_member(
            self.shop1.id,
            self.owner1,
            self.mem_viewer.id,
            ShopRole.SHOP_VIEWER,
            scope=BranchAccessScope.ALL_BRANCHES,
        )

        # Shop 2: Other tenant shop (for isolation and SKU scoping tests)
        self.shop2 = shop_services.create_shop(
            self.org2.id, self.outsider, {"name": "External Boutique", "code": "EXTB"}, owner_membership_id=self.mem_outsider.id
        )
        shop_services.create_branch(self.shop2.id, self.outsider, {"name": "Ext Main", "code": "EXTM"})
        shop_services.activate_shop(self.shop2.id, self.outsider)

    def _client(self, user, org=None, shop=None):
        client = APIClient()
        client.force_authenticate(user=user)
        if org:
            client.credentials(
                **({"HTTP_X_ORGANIZATION_ID": str(org.id)} | ({"HTTP_X_SHOP_ID": str(shop.id)} if shop else {}))
            )
        return client

    def test_product_defaults_to_draft_and_requires_explicit_activation(self):
        client = self._client(self.shop_mgr_all, self.org1, self.shop1)

        # Attempting to force ACTIVE on create is rejected
        bad_res = client.post(
            f"/api/v1/shops/{self.shop1.id}/products/",
            {"name": "Sneaky Shirt", "status": "ACTIVE"},
            format="json",
        )
        self.assertEqual(bad_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Normal creation produces DRAFT product
        res = client.post(
            f"/api/v1/shops/{self.shop1.id}/products/",
            {
                "name": "Oxford Button Down",
                "brand": "RetailOne",
                "gender_audience": GenderAudience.MEN,
                "fabric": "100% Cotton",
                "fit": "Slim",
                "season": "SS26",
                "base_price": "49.99",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["status"], ProductStatus.DRAFT)
        self.assertEqual(res.data["base_price"], "49.99")
        product_id = res.data["id"]

        # STAFF / VIEWER / BRANCH_MANAGER cannot see DRAFT products in list or detail
        for restricted_user in (self.shop_staff, self.shop_viewer, self.branch_mgr):
            rc = self._client(restricted_user, self.org1, self.shop1)
            list_res = rc.get(f"/api/v1/shops/{self.shop1.id}/products/?status=DRAFT")
            self.assertEqual(list_res.status_code, status.HTTP_200_OK)
            self.assertEqual(len(list_res.data), 0)
            det_res = rc.get(f"/api/v1/shops/{self.shop1.id}/products/{product_id}/")
            self.assertEqual(det_res.status_code, status.HTTP_404_NOT_FOUND)

        # Explicit activation makes product ACTIVE and visible to staff/viewer/branch_mgr
        act_res = client.post(f"/api/v1/shops/{self.shop1.id}/products/{product_id}/activate/", {}, format="json")
        self.assertEqual(act_res.status_code, status.HTTP_200_OK)
        self.assertEqual(act_res.data["status"], ProductStatus.ACTIVE)

        staff_client = self._client(self.shop_staff, self.org1, self.shop1)
        staff_list = staff_client.get(f"/api/v1/shops/{self.shop1.id}/products/")
        self.assertEqual(len(staff_list.data), 1)

    def test_categories_variants_skus_barcodes_and_immutability(self):
        client = self._client(self.admin1, self.org1, self.shop1)
        cat_res = client.post(
            f"/api/v1/shops/{self.shop1.id}/categories/",
            {"name": "Mens Shirts"},
            format="json",
        )
        self.assertEqual(cat_res.status_code, status.HTTP_201_CREATED)
        cat_id = cat_res.data["id"]

        prod_res = client.post(
            f"/api/v1/shops/{self.shop1.id}/products/",
            {"name": "Linen Resort Shirt", "category_id": cat_id, "product_code": "LIN-001", "base_price": "60.00"},
            format="json",
        )
        self.assertEqual(prod_res.status_code, status.HTTP_201_CREATED)
        prod_id = prod_res.data["id"]

        # Product code, slug, and status cannot be edited via PATCH
        self.assertEqual(
            client.patch(f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/", {"product_code": "OTHER"}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.patch(f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/", {"status": "ACTIVE"}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Reject non-approved external barcode types
        bad_bc = client.post(
            f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/",
            {"size": "M", "color": "White", "barcode_type": "EAN13"},
            format="json",
        )
        self.assertEqual(bad_bc.status_code, status.HTTP_400_BAD_REQUEST)

        # Reject negative prices
        self.assertEqual(
            client.post(
                f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/",
                {"size": "M", "color": "White", "price_override": "-5.00"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Valid variant with internal Code-128 barcode + custom SKU
        var_res = client.post(
            f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/",
            {"size": "M", "color": "White", "sku": "LIN001-WHT-M", "price_override": "65.00"},
            format="json",
        )
        self.assertEqual(var_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(var_res.data["barcode_type"], BarcodeType.INTERNAL_CODE128)
        self.assertTrue(var_res.data["internal_barcode"].startswith("INT-DTWN-"))
        var_id = var_res.data["id"]

        # Case-insensitive duplicate size+color rejected on same product
        dup_combo = client.post(
            f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/",
            {"size": "m", "color": "white", "sku": "LIN001-WHT-M2"},
            format="json",
        )
        self.assertEqual(dup_combo.status_code, status.HTTP_400_BAD_REQUEST)

        # Duplicate SKU within same shop rejected
        dup_sku = client.post(
            f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/",
            {"size": "L", "color": "White", "sku": "lin001-wht-m"},
            format="json",
        )
        self.assertEqual(dup_sku.status_code, status.HTTP_400_BAD_REQUEST)

        # Different shop CAN reuse the same SKU (shop-scoped uniqueness)
        ext_prod = catalog_services.create_product(self.shop2.id, self.outsider, {"name": "Other Shirt"})
        ext_var = catalog_services.create_variant(
            self.shop2.id, ext_prod.id, self.outsider, {"size": "M", "color": "White", "sku": "LIN001-WHT-M"}
        )
        self.assertEqual(ext_var.sku, "LIN001-WHT-M")

        # Variant SKU and barcode immutable on PATCH
        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/{var_id}/",
                {"sku": "NEW-SKU"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/{var_id}/",
                {"internal_barcode": "INT-HACK"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Update price_override succeeds and deactivate variant works
        upd_var = client.patch(
            f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/{var_id}/",
            {"price_override": "58.50"},
            format="json",
        )
        self.assertEqual(upd_var.status_code, status.HTTP_200_OK)
        self.assertEqual(upd_var.data["price_override"], "58.50")

        del_var = client.delete(f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/variants/{var_id}/")
        self.assertEqual(del_var.status_code, status.HTTP_200_OK)
        self.assertFalse(del_var.data["is_active"])

        # Archiving product blocks further product, variant, and image writes
        arch = client.post(f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/archive/", {}, format="json")
        self.assertEqual(arch.status_code, status.HTTP_200_OK)
        self.assertEqual(arch.data["status"], ProductStatus.ARCHIVED)
        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/products/{prod_id}/",
                {"name": "Edited After Archive"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_shop_staff_branch_manager_and_viewer_rbac_boundaries(self):
        draft_prod = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Draft Coat"})
        active_prod = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Active Jacket", "base_price": "120.00"})
        catalog_services.activate_product(self.shop1.id, active_prod.id, self.owner1)

        with override_settings(MEDIA_ROOT=self.media_dir):
            # SHOP_STAFF cannot create/edit/activate/archive products, categories, or variants
            staff_c = self._client(self.shop_staff, self.org1, self.shop1)
            self.assertEqual(
                staff_c.post(f"/api/v1/shops/{self.shop1.id}/categories/", {"name": "StaffCat"}, format="json").status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                staff_c.post(f"/api/v1/shops/{self.shop1.id}/products/", {"name": "StaffProd"}, format="json").status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                staff_c.patch(f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/", {"base_price": "1.00"}, format="json").status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                staff_c.post(
                    f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/variants/",
                    {"size": "S", "color": "Black"},
                    format="json",
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                staff_c.post(f"/api/v1/shops/{self.shop1.id}/products/{draft_prod.id}/activate/", {}, format="json").status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                staff_c.post(f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/archive/", {}, format="json").status_code,
                status.HTTP_403_FORBIDDEN,
            )

            # SHOP_STAFF cannot upload images to DRAFT product
            staff_draft_upload = staff_c.post(
                f"/api/v1/shops/{self.shop1.id}/products/{draft_prod.id}/images/",
                {"image": _make_image_file()},
                format="multipart",
            )
            self.assertEqual(staff_draft_upload.status_code, status.HTTP_403_FORBIDDEN)

            # SHOP_STAFF CAN upload, reorder, set primary, and delete images on ACTIVE product in ACTIVE shop
            up1 = staff_c.post(
                f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/images/",
                {"image": _make_image_file("front.jpg", "JPEG", content_type="image/jpeg"), "alt_text": "Front view"},
                format="multipart",
            )
            self.assertEqual(up1.status_code, status.HTTP_201_CREATED)
            self.assertTrue(up1.data["is_primary"])
            img1_id = up1.data["id"]

            up2 = staff_c.post(
                f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/images/",
                {"image": _make_image_file("back.webp", "WEBP", content_type="image/webp"), "alt_text": "Back view"},
                format="multipart",
            )
            self.assertEqual(up2.status_code, status.HTTP_201_CREATED)
            img2_id = up2.data["id"]

            reord = staff_c.post(
                f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/images/reorder/",
                {"image_ids": [img2_id, img1_id]},
                format="json",
            )
            self.assertEqual(reord.status_code, status.HTTP_200_OK)

            prim = staff_c.post(
                f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/images/{img2_id}/set-primary/",
                {},
                format="json",
            )
            self.assertEqual(prim.status_code, status.HTTP_200_OK)
            self.assertTrue(prim.data["is_primary"])

            # BRANCH_MANAGER (ASSIGNED_BRANCHES) and SHOP_VIEWER cannot edit catalog OR upload images
            for denied_user in (self.branch_mgr, self.shop_viewer):
                dc = self._client(denied_user, self.org1, self.shop1)
                self.assertEqual(
                    dc.post(
                        f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/images/",
                        {"image": _make_image_file()},
                        format="multipart",
                    ).status_code,
                    status.HTTP_403_FORBIDDEN,
                )
                self.assertEqual(
                    dc.delete(
                        f"/api/v1/shops/{self.shop1.id}/products/{active_prod.id}/images/{img2_id}/"
                    ).status_code,
                    status.HTTP_403_FORBIDDEN,
                )
                self.assertEqual(
                    dc.post(f"/api/v1/shops/{self.shop1.id}/products/", {"name": "Blocked"}, format="json").status_code,
                    status.HTTP_403_FORBIDDEN,
                )

    def test_image_validation_limits_storage_cleanup_and_no_path_leak(self):
        client = self._client(self.owner1, self.org1, self.shop1)
        prod = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Silk Scarf"})

        with override_settings(MEDIA_ROOT=self.media_dir):
            # Spoofed extension with invalid bytes rejected
            fake = SimpleUploadedFile("fake.jpg", b"not-a-real-image", content_type="image/jpeg")
            self.assertEqual(
                client.post(f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/", {"image": fake}, format="multipart").status_code,
                status.HTTP_400_BAD_REQUEST,
            )

            # Unsupported format (GIF) rejected
            gif = _make_image_file("anim.gif", "GIF", content_type="image/gif")
            self.assertEqual(
                client.post(f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/", {"image": gif}, format="multipart").status_code,
                status.HTTP_400_BAD_REQUEST,
            )

            # Exceeding 5 MB rejected
            oversized = SimpleUploadedFile("huge.jpg", b"\xff\xd8\xff" + (b"0" * (5 * 1024 * 1024 + 10)), content_type="image/jpeg")
            self.assertEqual(
                client.post(f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/", {"image": oversized}, format="multipart").status_code,
                status.HTTP_400_BAD_REQUEST,
            )

            # Upload 10 valid images and enforce limit of 10
            uploaded_ids = []
            for idx in range(10):
                res = client.post(
                    f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/",
                    {"image": _make_image_file(f"img{idx}.png")},
                    format="multipart",
                )
                self.assertEqual(res.status_code, status.HTTP_201_CREATED)
                # Ensure no OS filesystem path is exposed
                self.assertNotIn("path", res.data)
                self.assertTrue(res.data["image_url"].startswith("/media/"))
                self.assertNotIn(self.media_dir, str(res.data))
                uploaded_ids.append(res.data["id"])

            res11 = client.post(
                f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/",
                {"image": _make_image_file("img10.png")},
                format="multipart",
            )
            self.assertEqual(res11.status_code, status.HTTP_400_BAD_REQUEST)

            # Deleting primary promotes next image and cleans up file on commit
            first_img = ProductImage.objects.get(pk=uploaded_ids[0])
            stored_rel_path = first_img.image.name
            stored_abs_path = os.path.join(self.media_dir, stored_rel_path)
            self.assertTrue(os.path.exists(stored_abs_path))

            with self.captureOnCommitCallbacks(execute=True):
                del_res = client.delete(f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/{uploaded_ids[0]}/")
            self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
            self.assertFalse(os.path.exists(stored_abs_path))
            self.assertTrue(ProductImage.objects.get(pk=uploaded_ids[1]).is_primary)

    def test_cross_tenant_header_tampering_and_shop_status_blocks(self):
        prod = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Wool Coat"})
        catalog_services.activate_product(self.shop1.id, prod.id, self.owner1)

        # Cross-org access rejected
        outsider_client = self._client(self.outsider, self.org2, self.shop2)
        self.assertEqual(
            outsider_client.get(f"/api/v1/shops/{self.shop1.id}/products/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Header tampering (org1 owner sending X-Shop-ID of shop2 while querying shop1) rejected
        tampered = self._client(self.owner1, self.org1, self.shop2)
        self.assertEqual(
            tampered.get(f"/api/v1/shops/{self.shop1.id}/products/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # INACTIVE shop blocks writes even for Owner, and blocks reads for staff
        shop_services.deactivate_shop(self.shop1.id, self.owner1)
        owner_c = self._client(self.owner1, self.org1, self.shop1)
        self.assertEqual(
            owner_c.post(f"/api/v1/shops/{self.shop1.id}/products/", {"name": "Blocked Inactive"}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        staff_c = self._client(self.shop_staff, self.org1, self.shop1)
        self.assertEqual(
            staff_c.get(f"/api/v1/shops/{self.shop1.id}/products/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # SUSPENDED shop blocks all reads and writes
        self.shop1.status = ShopStatus.SUSPENDED
        self.shop1.save(update_fields=["status"])
        self.assertEqual(
            owner_c.get(f"/api/v1/shops/{self.shop1.id}/products/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_category_filters_hierarchy_cycles_and_inactive_reassignment(self):
        client = self._client(self.owner1, self.org1, self.shop1)

        # Create 3 categories: A -> B -> C in shop1, and an external category in shop2
        cat_a = client.post(
            f"/api/v1/shops/{self.shop1.id}/categories/",
            {"name": "Apparel"},
            format="json",
        ).data
        cat_b = client.post(
            f"/api/v1/shops/{self.shop1.id}/categories/",
            {"name": "Topwear", "parent_id": cat_a["id"]},
            format="json",
        ).data
        cat_c = client.post(
            f"/api/v1/shops/{self.shop1.id}/categories/",
            {"name": "Shirts", "parent_id": cat_b["id"]},
            format="json",
        ).data
        cat_active2 = client.post(
            f"/api/v1/shops/{self.shop1.id}/categories/",
            {"name": "Outerwear"},
            format="json",
        ).data
        ext_cat = catalog_services.create_category(self.shop2.id, self.outsider, {"name": "Ext Category"})

        # Fix 2 tests: direct self-parenting, multi-hop cycle (A -> B -> C -> A), cross-shop parent
        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/categories/{cat_a['id']}/",
                {"parent_id": cat_a["id"]},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/categories/{cat_a['id']}/",
                {"parent_id": cat_c["id"]},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/categories/{cat_b['id']}/",
                {"parent_id": str(ext_cat.id)},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Fix 1 tests: valid & invalid ?category= filter on product list
        p1 = catalog_services.create_product(
            self.shop1.id, self.owner1, {"name": "Poplin Shirt", "category_id": cat_c["id"]}
        )
        catalog_services.create_product(
            self.shop1.id, self.owner1, {"name": "Trench Coat", "category_id": cat_active2["id"]}
        )

        valid_filter = client.get(f"/api/v1/shops/{self.shop1.id}/products/?category={cat_c['id']}")
        self.assertEqual(valid_filter.status_code, status.HTTP_200_OK)
        self.assertEqual(len(valid_filter.data), 1)
        self.assertEqual(valid_filter.data[0]["id"], str(p1.id))

        other_shop_cat_filter = client.get(f"/api/v1/shops/{self.shop1.id}/products/?category={ext_cat.id}")
        self.assertEqual(other_shop_cat_filter.status_code, status.HTTP_200_OK)
        self.assertEqual(len(other_shop_cat_filter.data), 0)

        invalid_filter = client.get(f"/api/v1/shops/{self.shop1.id}/products/?category=not-a-valid-uuid")
        self.assertEqual(invalid_filter.status_code, status.HTTP_400_BAD_REQUEST)

        # Fix 3 tests: deactivate category then block reassigning product to inactive or cross-shop category
        deact_res = client.delete(f"/api/v1/shops/{self.shop1.id}/categories/{cat_active2['id']}/")
        self.assertEqual(deact_res.status_code, status.HTTP_200_OK)
        self.assertFalse(deact_res.data["is_active"])

        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/products/{p1.id}/",
                {"category_id": cat_active2["id"]},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/products/{p1.id}/",
                {"category_id": str(ext_cat.id)},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Deactivating p1's current category still lets p1 keep its unchanged category on unrelated updates
        client.delete(f"/api/v1/shops/{self.shop1.id}/categories/{cat_c['id']}/")
        keep_res = client.patch(
            f"/api/v1/shops/{self.shop1.id}/products/{p1.id}/",
            {"category_id": cat_c["id"], "brand": "Heritage"},
            format="json",
        )
        self.assertEqual(keep_res.status_code, status.HTTP_200_OK)
        self.assertEqual(keep_res.data["brand"], "Heritage")

    def test_upload_rollback_cleans_only_new_file_and_pending_setup_archived_checks(self):
        # PENDING_SETUP shop: catalog managers can read/create/upload, while STAFF/VIEWER/BRANCH_MANAGER are denied (403)
        pending_shop = shop_services.create_shop(
            self.org1.id, self.owner1, {"name": "New Branch Launch", "code": "PEND"}, owner_membership_id=self.mem_owner1.id
        )
        for mem, role, scope in (
            (self.mem_mgr_all, ShopRole.SHOP_MANAGER, BranchAccessScope.ALL_BRANCHES),
            (self.mem_branch_mgr, ShopRole.SHOP_MANAGER, BranchAccessScope.ASSIGNED_BRANCHES),
            (self.mem_staff, ShopRole.SHOP_STAFF, BranchAccessScope.ALL_BRANCHES),
            (self.mem_viewer, ShopRole.SHOP_VIEWER, BranchAccessScope.ALL_BRANCHES),
        ):
            shop_services.assign_shop_member(pending_shop.id, self.owner1, mem.id, role, scope=scope)

        pending_prod = catalog_services.create_product(pending_shop.id, self.shop_mgr_all, {"name": "Launch Blazer"})
        catalog_services.activate_product(pending_shop.id, pending_prod.id, self.owner1)

        mgr_pending_c = self._client(self.shop_mgr_all, self.org1, pending_shop)
        self.assertEqual(mgr_pending_c.get(f"/api/v1/shops/{pending_shop.id}/products/").status_code, status.HTTP_200_OK)

        for denied_user in (self.branch_mgr, self.shop_staff, self.shop_viewer):
            dc = self._client(denied_user, self.org1, pending_shop)
            self.assertEqual(dc.get(f"/api/v1/shops/{pending_shop.id}/products/").status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(
                dc.post(f"/api/v1/shops/{pending_shop.id}/products/", {"name": "Blocked"}, format="json").status_code,
                status.HTTP_403_FORBIDDEN,
            )

        with override_settings(MEDIA_ROOT=self.media_dir):
            self.assertEqual(
                self._client(self.shop_staff, self.org1, pending_shop)
                .post(
                    f"/api/v1/shops/{pending_shop.id}/products/{pending_prod.id}/images/",
                    {"image": _make_image_file("pending_staff.png")},
                    format="multipart",
                )
                .status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                mgr_pending_c.post(
                    f"/api/v1/shops/{pending_shop.id}/products/{pending_prod.id}/images/",
                    {"image": _make_image_file("pending_mgr.png")},
                    format="multipart",
                ).status_code,
                status.HTTP_201_CREATED,
            )

        # Fix 4 test: failed DB save during upload cleans up ONLY newly written file
        client = self._client(self.owner1, self.org1, self.shop1)
        prod = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Cashmere Sweater"})
        prod_var = catalog_services.create_variant(
            self.shop1.id, prod.id, self.owner1, {"size": "L", "color": "Camel"}
        )
        with override_settings(MEDIA_ROOT=self.media_dir):
            existing_res = client.post(
                f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/",
                {"image": _make_image_file("keep.png")},
                format="multipart",
            )
            self.assertEqual(existing_res.status_code, status.HTTP_201_CREATED)
            existing_img = ProductImage.objects.get(pk=existing_res.data["id"])
            existing_abs = os.path.join(self.media_dir, existing_img.image.name)
            self.assertTrue(os.path.exists(existing_abs))

            prod_dir = os.path.dirname(existing_abs)
            before_files = set(os.listdir(prod_dir))

            with patch.object(ProductImage, "save", side_effect=IntegrityError("Simulated DB failure")):
                with self.assertRaises(IntegrityError):
                    catalog_services.upload_product_image(
                        self.shop1.id,
                        prod.id,
                        self.owner1,
                        _make_image_file("rollback.png"),
                        {"is_primary": False},
                    )

            after_files = set(os.listdir(prod_dir))
            self.assertTrue(os.path.exists(existing_abs))
            self.assertEqual(after_files, before_files)
            self.assertEqual(ProductImage.objects.filter(product=prod).count(), 1)

        # Archived product rejects variant and image writes (create, update, delete, reorder, set-primary)
        catalog_services.archive_product(self.shop1.id, prod.id, self.owner1)
        self.assertEqual(
            client.post(
                f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/variants/",
                {"size": "M", "color": "Camel"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.patch(
                f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/variants/{prod_var.id}/",
                {"price_override": "99.00"},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            client.delete(
                f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/variants/{prod_var.id}/"
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        with override_settings(MEDIA_ROOT=self.media_dir):
            self.assertEqual(
                client.post(
                    f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/",
                    {"image": _make_image_file("blocked.png")},
                    format="multipart",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                client.patch(
                    f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/{existing_img.id}/",
                    {"alt_text": "Should fail"},
                    format="json",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                client.post(
                    f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/reorder/",
                    {"image_ids": [str(existing_img.id)]},
                    format="json",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                client.post(
                    f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/{existing_img.id}/set-primary/",
                    {},
                    format="json",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                client.delete(
                    f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/{existing_img.id}/"
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )

    def test_foreign_variant_attachment_invalid_reorders_and_search_filter(self):
        client = self._client(self.owner1, self.org1, self.shop1)
        cat_shirts = catalog_services.create_category(self.shop1.id, self.owner1, {"name": "Casual Shirts"})
        cat_denim = catalog_services.create_category(self.shop1.id, self.owner1, {"name": "Denim"})

        p_a = catalog_services.create_product(
            self.shop1.id,
            self.owner1,
            {"name": "chambray Workshirt", "category_id": cat_shirts.id, "brand": "BlueLoom", "product_code": "SRCH-100"},
        )
        p_b = catalog_services.create_product(
            self.shop1.id,
            self.owner1,
            {"name": "Selvedge Jean", "category_id": cat_denim.id, "brand": "BlueLoom", "product_code": "DEN-200"},
        )
        var_a = catalog_services.create_variant(
            self.shop1.id, p_a.id, self.owner1, {"size": "M", "color": "Indigo", "sku": "WORK-IND-M"}
        )
        var_b = catalog_services.create_variant(
            self.shop1.id, p_b.id, self.owner1, {"size": "32", "color": "Raw", "sku": "JEAN-RAW-32"}
        )

        # Same SKU in external shop must not leak into shop1 searches
        ext_p = catalog_services.create_product(self.shop2.id, self.outsider, {"name": "Foreign Shirt"})
        catalog_services.create_variant(
            self.shop2.id, ext_p.id, self.outsider, {"size": "M", "color": "Indigo", "sku": "WORK-IND-M"}
        )

        with override_settings(MEDIA_ROOT=self.media_dir):
            # Attaching another product's variant on upload or PATCH is rejected
            bad_upload = client.post(
                f"/api/v1/shops/{self.shop1.id}/products/{p_a.id}/images/",
                {"image": _make_image_file("wrong_var.png"), "variant_id": str(var_b.id)},
                format="multipart",
            )
            self.assertEqual(bad_upload.status_code, status.HTTP_400_BAD_REQUEST)

            img_a1 = client.post(
                f"/api/v1/shops/{self.shop1.id}/products/{p_a.id}/images/",
                {"image": _make_image_file("a1.png"), "variant_id": str(var_a.id)},
                format="multipart",
            ).data
            img_a2 = client.post(
                f"/api/v1/shops/{self.shop1.id}/products/{p_a.id}/images/",
                {"image": _make_image_file("a2.png")},
                format="multipart",
            ).data
            img_b1 = client.post(
                f"/api/v1/shops/{self.shop1.id}/products/{p_b.id}/images/",
                {"image": _make_image_file("b1.png")},
                format="multipart",
            ).data

            self.assertEqual(
                client.patch(
                    f"/api/v1/shops/{self.shop1.id}/products/{p_a.id}/images/{img_a2['id']}/",
                    {"variant_id": str(var_b.id)},
                    format="json",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )

            # Invalid reorder payloads: missing ID, duplicate IDs, foreign image ID
            self.assertEqual(
                client.post(
                    f"/api/v1/shops/{self.shop1.id}/products/{p_a.id}/images/reorder/",
                    {"image_ids": [img_a1["id"]]},
                    format="json",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                client.post(
                    f"/api/v1/shops/{self.shop1.id}/products/{p_a.id}/images/reorder/",
                    {"image_ids": [img_a1["id"], img_a1["id"]]},
                    format="json",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                client.post(
                    f"/api/v1/shops/{self.shop1.id}/products/{p_a.id}/images/reorder/",
                    {"image_ids": [img_a1["id"], img_b1["id"]]},
                    format="json",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )

        # Search by name, code, brand, SKU, and barcode + combined category filter
        r_sku = client.get(f"/api/v1/shops/{self.shop1.id}/products/?search=WORK-IND-M")
        self.assertEqual(r_sku.status_code, status.HTTP_200_OK)
        self.assertEqual([p["id"] for p in r_sku.data], [str(p_a.id)])

        r_bc = client.get(f"/api/v1/shops/{self.shop1.id}/products/?search={var_b.internal_barcode}")
        self.assertEqual(r_bc.status_code, status.HTTP_200_OK)
        self.assertEqual([p["id"] for p in r_bc.data], [str(p_b.id)])

        r_brand = client.get(f"/api/v1/shops/{self.shop1.id}/products/?search=BlueLoom")
        self.assertEqual(r_brand.status_code, status.HTTP_200_OK)
        self.assertEqual(len(r_brand.data), 2)

        r_combined = client.get(
            f"/api/v1/shops/{self.shop1.id}/products/?search=BlueLoom&category={cat_denim.id}"
        )
        self.assertEqual(r_combined.status_code, status.HTTP_200_OK)
        self.assertEqual([p["id"] for p in r_combined.data], [str(p_b.id)])

    def test_photo_types_metadata_and_safe_image_replacement(self):
        client = self._client(self.owner1, self.org1, self.shop1)
        staff_c = self._client(self.shop_staff, self.org1, self.shop1)
        viewer_c = self._client(self.shop_viewer, self.org1, self.shop1)
        outsider_c = self._client(self.outsider, self.org2, self.shop2)

        prod = catalog_services.create_product(
            self.shop1.id, self.owner1, {"name": "Tailored Wool Blazer", "base_price": "249.00"}
        )
        catalog_services.activate_product(self.shop1.id, prod.id, self.owner1)
        variant = catalog_services.create_variant(
            self.shop1.id, prod.id, self.owner1, {"size": "M", "color": "Charcoal", "sku": "BLZ-CHR-M"}
        )

        with override_settings(MEDIA_ROOT=self.media_dir):
            base_url = f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/images/"

            # Invalid photo_type rejected
            self.assertEqual(
                client.post(
                    base_url,
                    {"image": _make_image_file("bad_angle.png"), "photo_type": "AERIAL"},
                    format="multipart",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )

            # Upload all valid angles and default OTHER
            angles = [
                (ProductPhotoType.FRONT, str(variant.id)),
                (ProductPhotoType.BACK, ""),
                (ProductPhotoType.SIDE, str(variant.id)),
                (ProductPhotoType.DETAIL, None),
            ]
            uploaded = []
            for idx, (angle, vid) in enumerate(angles):
                payload = {
                    "image": _make_image_file(f"{angle.lower()}.png", size=(80 + idx * 10, 80)),
                    "photo_type": angle,
                    "alt_text": f"{angle.title()} photo",
                }
                if vid is not None:
                    payload["variant_id"] = vid
                res = client.post(base_url, payload, format="multipart")
                self.assertEqual(res.status_code, status.HTTP_201_CREATED)
                self.assertEqual(res.data["photo_type"], angle)
                uploaded.append(res.data)

            default_res = client.post(
                base_url,
                {"image": _make_image_file("default_angle.jpg", "JPEG", content_type="image/jpeg")},
                format="multipart",
            )
            self.assertEqual(default_res.status_code, status.HTTP_201_CREATED)
            self.assertEqual(default_res.data["photo_type"], ProductPhotoType.OTHER)

            front_id = uploaded[0]["id"]
            front_detail_url = f"{base_url}{front_id}/"
            front_obj = ProductImage.objects.get(pk=front_id)
            old_rel_path = front_obj.image.name
            old_abs_path = os.path.join(self.media_dir, old_rel_path)
            self.assertTrue(os.path.exists(old_abs_path))
            self.assertTrue(front_obj.is_primary)
            self.assertEqual(front_obj.display_order, 0)

            # Metadata update via JSON changes angle, alt_text, and clears variant link
            meta_patch = client.patch(
                front_detail_url,
                {"photo_type": ProductPhotoType.DETAIL, "alt_text": "Lapel weave", "variant_id": None},
                format="json",
            )
            self.assertEqual(meta_patch.status_code, status.HTTP_200_OK)
            self.assertEqual(meta_patch.data["photo_type"], ProductPhotoType.DETAIL)
            self.assertEqual(meta_patch.data["alt_text"], "Lapel weave")
            self.assertIsNone(meta_patch.data["variant"])

            # Invalid replacement rejected; original record and file stay intact
            bad_replace = client.patch(
                front_detail_url,
                {"image": SimpleUploadedFile("bad.jpg", b"not-image", content_type="image/jpeg")},
                format="multipart",
            )
            self.assertEqual(bad_replace.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertTrue(os.path.exists(old_abs_path))

            # Simulated DB failure during replacement cleans up ONLY newly written file
            prod_dir = os.path.dirname(old_abs_path)
            before_files = set(os.listdir(prod_dir))
            with patch.object(ProductImage, "save", side_effect=IntegrityError("Simulated replace failure")):
                with self.assertRaises(IntegrityError):
                    catalog_services.update_product_image(
                        self.shop1.id,
                        prod.id,
                        front_id,
                        self.owner1,
                        {"image": _make_image_file("fail_replace.webp", "WEBP", size=(120, 120), content_type="image/webp")},
                    )
            self.assertEqual(set(os.listdir(prod_dir)), before_files)
            self.assertTrue(os.path.exists(old_abs_path))

            # Valid replacement preserves ID/order/primary, updates dimensions/MIME, deletes old file on commit
            with self.captureOnCommitCallbacks(execute=True):
                rep_res = staff_c.patch(
                    front_detail_url,
                    {
                        "image": _make_image_file("front_v2.webp", "WEBP", size=(160, 140), content_type="image/webp"),
                        "photo_type": ProductPhotoType.FRONT,
                        "variant_id": str(variant.id),
                    },
                    format="multipart",
                )
            self.assertEqual(rep_res.status_code, status.HTTP_200_OK)
            self.assertEqual(rep_res.data["id"], front_id)
            self.assertTrue(rep_res.data["is_primary"])
            self.assertEqual(rep_res.data["display_order"], 0)
            self.assertEqual(rep_res.data["photo_type"], ProductPhotoType.FRONT)
            self.assertEqual(str(rep_res.data["variant"]), str(variant.id))
            self.assertEqual(rep_res.data["content_type"], "image/webp")
            self.assertEqual(rep_res.data["width"], 160)
            self.assertEqual(rep_res.data["height"], 140)
            self.assertNotEqual(rep_res.data["image_url"], uploaded[0]["image_url"])

            front_obj.refresh_from_db()
            new_abs_path = os.path.join(self.media_dir, front_obj.image.name)
            self.assertTrue(os.path.exists(new_abs_path))
            self.assertFalse(os.path.exists(old_abs_path))

            # Viewer and cross-tenant replacement denied (403)
            self.assertEqual(
                viewer_c.patch(
                    front_detail_url,
                    {"image": _make_image_file("v.png")},
                    format="multipart",
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )
            self.assertEqual(
                outsider_c.patch(
                    front_detail_url,
                    {"image": _make_image_file("o.png")},
                    format="multipart",
                ).status_code,
                status.HTTP_403_FORBIDDEN,
            )

            # Archiving product blocks image replacement (400) and keeps stored file intact
            catalog_services.archive_product(self.shop1.id, prod.id, self.owner1)
            self.assertEqual(
                client.patch(
                    front_detail_url,
                    {"image": _make_image_file("arch.png")},
                    format="multipart",
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertTrue(os.path.exists(new_abs_path))

    def test_monotonic_identifier_sequences_non_reuse_on_delete_and_shop_isolation(self):
        p1 = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Item One"})
        p2 = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Item Two"})
        self.assertEqual(p1.product_code, "PRD-0001")
        self.assertEqual(p2.product_code, "PRD-0002")

        # Deleting a product must NOT reuse its sequence number
        p2.delete()
        p3 = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Item Three"})
        self.assertEqual(p3.product_code, "PRD-0003")

        p1.delete()
        p4 = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Item Four"})
        self.assertEqual(p4.product_code, "PRD-0004")

        # Manual PRD-0007 advances sequence counter; deleting it still moves forward to PRD-0008
        p7 = catalog_services.create_product(
            self.shop1.id, self.owner1, {"name": "Item Seven", "product_code": "PRD-0007"}
        )
        p7.delete()
        p8 = catalog_services.create_product(self.shop1.id, self.owner1, {"name": "Item Eight"})
        self.assertEqual(p8.product_code, "PRD-0008")

        # Variant internal barcodes are also monotonic & never reused after deletion
        v1 = catalog_services.create_variant(
            self.shop1.id, p3.id, self.owner1, {"size": "S", "color": "Ivory"}
        )
        v2 = catalog_services.create_variant(
            self.shop1.id, p3.id, self.owner1, {"size": "M", "color": "Ivory"}
        )
        self.assertEqual(v1.internal_barcode, "INT-DTWN-000001")
        self.assertEqual(v2.internal_barcode, "INT-DTWN-000002")
        v2.delete()
        v3 = catalog_services.create_variant(
            self.shop1.id, p3.id, self.owner1, {"size": "L", "color": "Ivory"}
        )
        self.assertEqual(v3.internal_barcode, "INT-DTWN-000003")

        # Shop 2 keeps an independent ShopCatalogCounter starting cleanly at PRD-0001 & INT-EXTB-000001
        ext_p = catalog_services.create_product(self.shop2.id, self.outsider, {"name": "External Shirt"})
        ext_v = catalog_services.create_variant(
            self.shop2.id, ext_p.id, self.outsider, {"size": "M", "color": "Black"}
        )
        self.assertEqual(ext_p.product_code, "PRD-0001")
        self.assertEqual(ext_v.internal_barcode, "INT-EXTB-000001")

    def test_code128_barcode_dynamic_qr_rendering_resolver_and_permissions(self):
        client = self._client(self.owner1, self.org1, self.shop1)
        staff_c = self._client(self.shop_staff, self.org1, self.shop1)
        viewer_c = self._client(self.shop_viewer, self.org1, self.shop1)
        outsider_c = self._client(self.outsider, self.org2, self.shop2)
        anon_c = APIClient()

        prod = catalog_services.create_product(
            self.shop1.id,
            self.owner1,
            {"name": "Heritage Indigo Kurta", "product_code": "PRD-0042", "base_price": "1499.00"},
        )
        var_bc = catalog_services.create_variant(
            self.shop1.id,
            prod.id,
            self.owner1,
            {"size": "M", "color": "Indigo", "sku": "KRT-IND-M", "price_override": "1599.00"},
        )
        var_none = catalog_services.create_variant(
            self.shop1.id,
            prod.id,
            self.owner1,
            {"size": "L", "color": "Indigo", "sku": "KRT-IND-L", "barcode_type": BarcodeType.NONE},
        )
        var_inactive = catalog_services.create_variant(
            self.shop1.id,
            prod.id,
            self.owner1,
            {"size": "XL", "color": "Indigo", "sku": "KRT-IND-XL", "is_active": False},
        )

        # Other shop's product & variant for tenant isolation checks
        ext_prod = catalog_services.create_product(self.shop2.id, self.outsider, {"name": "Other Shop Coat"})
        catalog_services.activate_product(self.shop2.id, ext_prod.id, self.outsider)
        ext_var = catalog_services.create_variant(
            self.shop2.id, ext_prod.id, self.outsider, {"size": "M", "color": "Tan"}
        )

        bc_url = f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/variants/{var_bc.id}/barcode/"
        bc_none_url = f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/variants/{var_none.id}/barcode/"
        bc_inact_url = f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/variants/{var_inactive.id}/barcode/"
        prod_qr_url = f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/qr/"
        var_qr_url = f"/api/v1/shops/{self.shop1.id}/products/{prod.id}/variants/{var_bc.id}/qr/"
        resolve_url = f"/api/v1/shops/{self.shop1.id}/catalog/qr/resolve/"

        # Unauthenticated denied (401)
        self.assertEqual(anon_c.get(bc_url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon_c.get(prod_qr_url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon_c.get(resolve_url, {"product_id": str(prod.id)}).status_code, status.HTTP_401_UNAUTHORIZED)

        # Non-managers cannot see DRAFT product barcode/QR or resolver
        self.assertEqual(staff_c.get(bc_url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(viewer_c.get(prod_qr_url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            staff_c.get(resolve_url, {"product_id": str(prod.id)}).status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # Catalog manager CAN render DRAFT barcode/QR and resolve
        res_svg = client.get(bc_url)
        self.assertEqual(res_svg.status_code, status.HTTP_200_OK)
        self.assertTrue(res_svg["Content-Type"].startswith("image/svg+xml"))
        self.assertEqual(res_svg["X-Content-Type-Options"], "nosniff")
        self.assertIn("inline;", res_svg["Content-Disposition"])
        self.assertIn("default-src 'none'", res_svg["Content-Security-Policy"])
        self.assertIn("<svg", res_svg.content.decode("utf-8"))
        self.assertIn(var_bc.internal_barcode, res_svg.content.decode("utf-8"))

        res_png_dl = client.get(bc_url, {"format": "png", "download": "1"})
        self.assertEqual(res_png_dl.status_code, status.HTTP_200_OK)
        self.assertEqual(res_png_dl["Content-Type"], "image/png")
        self.assertIn('attachment; filename="barcode-KRT-IND-M.png"', res_png_dl["Content-Disposition"])
        with Image.open(io.BytesIO(res_png_dl.content)) as bc_im:
            self.assertEqual(bc_im.format, "PNG")

        res_png_output = client.get(bc_url, {"output": "png"})
        self.assertEqual(res_png_output.status_code, status.HTTP_200_OK)
        self.assertEqual(res_png_output["Content-Type"], "image/png")

        # Variant without internal barcode (NONE) rejected cleanly; never synthesizes EAN/UPC or SKU
        self.assertEqual(client.get(bc_none_url).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(client.get(bc_url, {"format": "jpg"}).status_code, status.HTTP_400_BAD_REQUEST)

        # Dynamic QR rendering (SVG & PNG) for product and variant
        res_pqr_svg = client.get(prod_qr_url)
        self.assertEqual(res_pqr_svg.status_code, status.HTTP_200_OK)
        self.assertTrue(res_pqr_svg["Content-Type"].startswith("image/svg+xml"))
        self.assertIn("<svg", res_pqr_svg.content.decode("utf-8"))

        res_vqr_png = client.get(var_qr_url, {"format": "png", "download": "true"})
        self.assertEqual(res_vqr_png.status_code, status.HTTP_200_OK)
        self.assertEqual(res_vqr_png["Content-Type"], "image/png")
        self.assertIn('attachment; filename="qr-KRT-IND-M.png"', res_vqr_png["Content-Disposition"])
        with Image.open(io.BytesIO(res_vqr_png.content)) as qr_im:
            self.assertEqual(qr_im.format, "PNG")

        # Activate product -> staff and viewer can access ACTIVE variant codes, still blocked on inactive variant
        catalog_services.activate_product(self.shop1.id, prod.id, self.owner1)
        self.assertEqual(viewer_c.get(bc_url).status_code, status.HTTP_200_OK)
        self.assertEqual(staff_c.get(var_qr_url).status_code, status.HTTP_200_OK)
        self.assertEqual(staff_c.get(bc_inact_url).status_code, status.HTTP_404_NOT_FOUND)

        # Resolver returns non-secret product & variant details and works via full QR payload
        r_res_prod = staff_c.get(resolve_url, {"product_id": str(prod.id)})
        self.assertEqual(r_res_prod.status_code, status.HTTP_200_OK)
        self.assertEqual(r_res_prod.data["entity_type"], "PRODUCT")
        self.assertFalse(r_res_prod.data["is_public_verification"])
        self.assertIsNone(r_res_prod.data["variant"])
        self.assertEqual(r_res_prod.data["product"]["product_code"], "PRD-0042")
        self.assertIn(f"product_id={prod.id}", r_res_prod.data["qr_url"])

        r_res_var = staff_c.get(resolve_url, {"qr": build_catalog_qr_payload(None, self.shop1.id, prod.id, var_bc.id)})
        self.assertEqual(r_res_var.status_code, status.HTTP_200_OK)
        self.assertEqual(r_res_var.data["entity_type"], "VARIANT")
        self.assertEqual(r_res_var.data["variant"]["sku"], "KRT-IND-M")
        self.assertEqual(r_res_var.data["variant"]["internal_barcode"], var_bc.internal_barcode)
        self.assertEqual(r_res_var.data["variant"]["effective_price"], "1599.00")

        # Inactive variant cannot be resolved by non-manager
        self.assertEqual(
            staff_c.get(resolve_url, {"product_id": str(prod.id), "variant_id": str(var_inactive.id)}).status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # Cross-tenant outsider denied (403) and cross-shop QR payload rejected (403)
        self.assertEqual(outsider_c.get(bc_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(outsider_c.get(prod_qr_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(outsider_c.get(resolve_url, {"product_id": str(prod.id)}).status_code, status.HTTP_403_FORBIDDEN)
        ext_qr = build_catalog_qr_payload(None, self.shop2.id, ext_prod.id, ext_var.id)
        self.assertEqual(client.get(resolve_url, {"qr": ext_qr}).status_code, status.HTTP_403_FORBIDDEN)
        # External variant UUID without shop2 QR also cannot be resolved in shop1
        self.assertEqual(client.get(resolve_url, {"variant_id": str(ext_var.id)}).status_code, status.HTTP_404_NOT_FOUND)

        # Verify no duplicate binaries or files saved anywhere in storage
        self.assertEqual(os.listdir(self.media_dir), [])

    def test_item_serial_tracking_lifecycle_history_validation_and_isolation(self):
        client = self._client(self.owner1, self.org1, self.shop1)
        staff_c = self._client(self.shop_staff, self.org1, self.shop1)
        viewer_c = self._client(self.shop_viewer, self.org1, self.shop1)
        bm_c = self._client(self.branch_mgr, self.org1, self.shop1)
        outsider_c = self._client(self.outsider, self.org2, self.shop2)
        anon_c = APIClient()

        branch_b = shop_services.create_branch(self.shop1.id, self.owner1, {"name": "Boutique Suite", "code": "SUIT"})

        # 1. Ordinary products default to track_serial_numbers=False
        plain_prod = catalog_services.create_product(
            self.shop1.id, self.owner1, {"name": "Everyday Cotton Tee", "base_price": "499.00"}
        )
        self.assertFalse(plain_prod.track_serial_numbers)
        self.assertTrue(plain_prod.product_code.startswith("PRD-"))
        plain_var = catalog_services.create_variant(
            self.shop1.id, plain_prod.id, self.owner1, {"size": "M", "color": "White"}
        )
        catalog_services.activate_product(self.shop1.id, plain_prod.id, self.owner1)
        self.assertTrue(plain_var.internal_barcode.startswith("INT-DTWN-"))

        # Serial creation on non-serialized SKU is rejected by inventory serial workflows
        with self.assertRaises(DRFValidationError):
            inv_services.record_stock_receipt(
                self.shop1.id,
                self.branch1.id,
                self.owner1,
                {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": plain_var.id, "quantity": 1, "serial_numbers": ["SN-1"]}]},
                raw_header_key="cat-plain-sn",
            )

        # Catalog serial routes are strictly read-only GET (unsafe methods denied)
        plain_serial_url = f"/api/v1/shops/{self.shop1.id}/products/{plain_prod.id}/serials/"
        self.assertEqual(client.post(plain_serial_url, {}, format="json").status_code, status.HTTP_403_FORBIDDEN)

        # 2. Opt-in track_serial_numbers on luxury garment, keep PRD-#### & INT-<SHOP>-###### unchanged
        lux_res = client.post(
            f"/api/v1/shops/{self.shop1.id}/products/",
            {"name": "Couture Silk Sherwani", "base_price": "24999.00", "track_serial_numbers": True},
            format="json",
        )
        self.assertEqual(lux_res.status_code, status.HTTP_201_CREATED)
        self.assertTrue(lux_res.data["track_serial_numbers"])
        self.assertEqual(lux_res.data["product_code"], "PRD-0002")
        lux_id = lux_res.data["id"]

        v_lux_m = catalog_services.create_variant(
            self.shop1.id, lux_id, self.owner1, {"size": "M", "color": "Ivory"}
        )
        v_lux_inactive = catalog_services.create_variant(
            self.shop1.id, lux_id, self.owner1, {"size": "L", "color": "Ivory", "is_active": False}
        )
        self.assertEqual(v_lux_m.internal_barcode, "INT-DTWN-000002")

        ext_branch = self.shop2.branches.first()
        ext_prod = catalog_services.create_product(
            self.shop2.id, self.outsider, {"name": "External Silk Shawl", "track_serial_numbers": True}
        )
        catalog_services.activate_product(self.shop2.id, ext_prod.id, self.outsider)
        ext_var = catalog_services.create_variant(
            self.shop2.id, ext_prod.id, self.outsider, {"size": "OS", "color": "Gold"}
        )

        prod_serials_url = f"/api/v1/shops/{self.shop1.id}/products/{lux_id}/serials/"
        var_serials_url = f"/api/v1/shops/{self.shop1.id}/products/{lux_id}/variants/{v_lux_m.id}/serials/"
        shop_serials_url = f"/api/v1/shops/{self.shop1.id}/serials/"
        self.assertEqual(client.post(var_serials_url, {}, format="json").status_code, status.HTTP_403_FORBIDDEN)

        # DRAFT serialized product serials cannot be minted via receipts; activate briefly or mint locked?
        # Activation unlocks branch receipts; test visibility & non-disable guard once minted:
        with self.assertRaises(DRFValidationError):
            inv_services.record_stock_receipt(
                self.shop1.id,
                self.branch1.id,
                self.owner1,
                {"receipt_type": "OPENING_STOCK", "items": [{"variant_id": v_lux_m.id, "quantity": 1}]},
                raw_header_key="cat-draft-blocked",
            )

        catalog_services.activate_product(self.shop1.id, lux_id, self.owner1)

        # Mint two sequential serials (ITEM-000001, ITEM-000002) + 1 manual + 1 jump ITEM-000005 via stock receipt
        rec_payload, rec_code = inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch1.id,
            self.owner1,
            {
                "receipt_type": "OPENING_STOCK",
                "items": [{"variant_id": v_lux_m.id, "quantity": 2}],
            },
            raw_header_key="cat-lux-init",
        )
        self.assertEqual(rec_code, status.HTTP_201_CREATED)
        self.assertEqual(rec_payload["movements"][0]["serial_numbers"], ["ITEM-000001", "ITEM-000002"])
        s1 = ItemSerialNumber.objects.get(shop=self.shop1, serial_number="ITEM-000001")
        s2 = ItemSerialNumber.objects.get(shop=self.shop1, serial_number="ITEM-000002")

        # Cannot disable track_serial_numbers while active/in-stock serials exist
        self.assertEqual(
            client.patch(f"/api/v1/shops/{self.shop1.id}/products/{lux_id}/", {"track_serial_numbers": False}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Validation on manual serial characters & duplicate detection
        with self.assertRaises(DRFValidationError):
            inv_services.record_stock_receipt(
                self.shop1.id,
                self.branch1.id,
                self.owner1,
                {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": v_lux_m.id, "quantity": 1, "serial_numbers": ["BAD SERIAL!"]}]},
                raw_header_key="cat-bad-chars",
            )
        with self.assertRaises(DRFValidationError):
            inv_services.record_stock_receipt(
                self.shop1.id,
                self.branch1.id,
                self.owner1,
                {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": v_lux_m.id, "quantity": 1, "serial_numbers": ["item-000001"]}]},
                raw_header_key="cat-dup-sn",
            )

        inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch1.id,
            self.owner1,
            {
                "receipt_type": "PURCHASE_RECEIPT",
                "items": [{"variant_id": v_lux_m.id, "quantity": 2, "serial_numbers": ["couture-tag-01", "ITEM-000005"]}],
            },
            raw_header_key="cat-manual-jump",
        )
        s_tag = ItemSerialNumber.objects.get(shop=self.shop1, serial_number="COUTURE-TAG-01")
        s_jump = ItemSerialNumber.objects.get(shop=self.shop1, serial_number="ITEM-000005")
        self.assertEqual(s_tag.serial_number, "COUTURE-TAG-01")

        # Even if a serial record is removed/damaged or DB-deleted, ShopCatalogCounter never reuses ITEM-000005
        s_jump.delete()
        BranchInventory.objects.filter(branch=self.branch1, variant=v_lux_m).update(on_hand=3)
        after_del_payload, _ = inv_services.record_stock_receipt(
            self.shop1.id,
            self.branch1.id,
            self.owner1,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": v_lux_m.id, "quantity": 1}]},
            raw_header_key="cat-after-del",
        )
        self.assertEqual(after_del_payload["movements"][0]["serial_numbers"], ["ITEM-000006"])

        # 3. Direct catalog PATCH bypass blocking + notes-only metadata edit
        s1_url = f"/api/v1/shops/{self.shop1.id}/serials/{s1.id}/"
        s2_url = f"/api/v1/shops/{self.shop1.id}/serials/{s2.id}/"

        for blocked_payload in [
            {"status": SerialStatus.SOLD},
            {"status": SerialStatus.DAMAGED},
            {"branch_id": str(branch_b.id)},
            {"serial_number": "ITEM-999999"},
            {"product_id": str(plain_prod.id)},
            {"variant_id": str(v_lux_inactive.id)},
        ]:
            self.assertEqual(client.patch(s1_url, blocked_payload, format="json").status_code, status.HTTP_400_BAD_REQUEST)

        r_note = client.patch(s1_url, {"notes": "Hand-stitched collar verified"}, format="json")
        self.assertEqual(r_note.status_code, status.HTTP_200_OK)
        self.assertEqual(r_note.data["notes"], "Hand-stitched collar verified")
        self.assertEqual(r_note.data["status"], SerialStatus.IN_STOCK)
        self.assertEqual(r_note.data["events"][-1]["reference_type"], "NOTES")
        self.assertEqual(r_note.data["events"][-1]["to_status"], SerialStatus.IN_STOCK)

        # 4. Lifecycle transitions through domain workflows + immutable audit history
        # IN_STOCK -> RESERVED -> IN_STOCK -> SOLD (locked domain transition) -> RETURNED -> IN_STOCK
        inv_services.reserve_branch_serials(
            self.shop1.id,
            self.branch1.id,
            self.owner1,
            {"serial_ids": [s1.id], "reference_code": "HOLD-01", "reason": "VIP try-on"},
            raw_header_key="cat-res-1",
        )
        inv_services.release_branch_serials(
            self.shop1.id,
            self.branch1.id,
            self.owner1,
            {"serial_ids": [s1.id], "reason": "Hold expired"},
            raw_header_key="cat-rel-1",
        )
        with self.assertRaises(DRFValidationError):
            inv_services.restock_returned_serials(
                self.shop1.id,
                self.branch1.id,
                self.owner1,
                {"serial_ids": [s1.id]},
                raw_header_key="cat-bad-restock",
            )
        inv_services.record_sale_deduction(
            self.shop1.id,
            self.branch1.id,
            self.owner1,
            {"reference_code": "POS-TEST-1", "items": [{"variant_id": v_lux_m.id, "quantity": 1}]},
            raw_header_key="cat-sale-1",
            serial_ids_by_variant={str(v_lux_m.id): [str(s1.id)]},
        )
        s1.refresh_from_db()
        self.assertEqual(s1.status, SerialStatus.SOLD)

        # Cannot reserve or sell already-SOLD serial
        with self.assertRaises(DRFValidationError):
            inv_services.reserve_branch_serials(
                self.shop1.id,
                self.branch1.id,
                self.owner1,
                {"serial_ids": [s1.id]},
                raw_header_key="cat-sold-res-fail",
            )

        # Authorized domain transition SOLD -> RETURNED -> IN_STOCK (via restock_returned_serials)
        s1_locked = ItemSerialNumber.objects.get(pk=s1.id)
        catalog_services.transition_serial_record_locked(
            s1_locked, target_status=SerialStatus.RETURNED, actor=self.owner1, reason="Return check-in"
        )
        inv_services.restock_returned_serials(
            self.shop1.id,
            self.branch1.id,
            self.owner1,
            {"serial_ids": [s1.id], "reference_code": "RET-QC-1", "reason": "Passed steam QC"},
            raw_header_key="cat-restock-1",
        )
        s1.refresh_from_db()
        self.assertEqual(s1.status, SerialStatus.IN_STOCK)

        # Immutable ItemSerialEvent cannot be altered in-place
        ev = ItemSerialEvent.objects.filter(serial_item=s1).first()
        ev.reason = "Tampered reason"
        with self.assertRaises(DjangoValidationError):
            ev.save()

        # Terminal DAMAGED retirement blocks all further transitions & stays non-reusable
        inv_services.mark_serials_damaged(
            self.shop1.id,
            self.branch1.id,
            self.owner1,
            {"serial_ids": [s2.id], "reason": "Torn silk panel"},
            raw_header_key="cat-dmg-s2",
        )
        s2.refresh_from_db()
        self.assertEqual(s2.status, SerialStatus.DAMAGED)
        for bad_target in [SerialStatus.IN_STOCK, SerialStatus.RESERVED, SerialStatus.SOLD, SerialStatus.RETURNED]:
            with self.assertRaises(DRFValidationError):
                catalog_services.transition_serial_record_locked(
                    s2, target_status=bad_target, actor=self.owner1, reason="Should fail"
                )

        # 5. Serial Code-128 Barcode & Dynamic QR rendering + QR Resolution (no disk binaries, no PII)
        s1_bc_url = f"/api/v1/shops/{self.shop1.id}/serials/{s1.id}/barcode/"
        s1_qr_url = f"/api/v1/shops/{self.shop1.id}/serials/{s1.id}/qr/"
        resolve_url = f"/api/v1/shops/{self.shop1.id}/catalog/qr/resolve/"

        with override_settings(MEDIA_ROOT=self.media_dir):
            bc_svg = staff_c.get(s1_bc_url)
            self.assertEqual(bc_svg.status_code, status.HTTP_200_OK)
            self.assertTrue(bc_svg["Content-Type"].startswith("image/svg+xml"))
            self.assertIn("ITEM-000001", bc_svg.content.decode("utf-8"))

            bc_png = staff_c.get(s1_bc_url, {"format": "png", "download": "true"})
            self.assertEqual(bc_png.status_code, status.HTTP_200_OK)
            self.assertEqual(bc_png["Content-Type"], "image/png")
            self.assertIn('attachment; filename="barcode-ITEM-000001.png"', bc_png["Content-Disposition"])
            with Image.open(io.BytesIO(bc_png.content)) as im_bc:
                self.assertEqual(im_bc.format, "PNG")

            qr_svg = viewer_c.get(s1_qr_url)
            self.assertEqual(qr_svg.status_code, status.HTTP_200_OK)
            self.assertTrue(qr_svg["Content-Type"].startswith("image/svg+xml"))
            self.assertIn("<svg", qr_svg.content.decode("utf-8"))

            qr_png = viewer_c.get(s1_qr_url, {"format": "png", "download": "true"})
            self.assertEqual(qr_png.status_code, status.HTTP_200_OK)
            self.assertEqual(qr_png["Content-Type"], "image/png")
            self.assertIn('attachment; filename="qr-ITEM-000001.png"', qr_png["Content-Disposition"])
            with Image.open(io.BytesIO(qr_png.content)) as im_qr:
                self.assertEqual(im_qr.format, "PNG")
            self.assertEqual(os.listdir(self.media_dir), [])

        qr_payload_s1 = build_catalog_qr_payload(None, self.shop1.id, lux_id, v_lux_m.id, serial_id=s1.id)
        res_qr = staff_c.get(resolve_url, {"qr": qr_payload_s1})
        self.assertEqual(res_qr.status_code, status.HTTP_200_OK)
        self.assertEqual(res_qr.data["entity_type"], "SERIAL")
        self.assertEqual(res_qr.data["serial"]["serial_number"], "ITEM-000001")
        self.assertEqual(res_qr.data["serial"]["status"], SerialStatus.IN_STOCK)
        self.assertEqual(res_qr.data["serial"]["branch_id"], str(self.branch1.id))
        self.assertEqual(res_qr.data["product"]["product_code"], "PRD-0002")
        self.assertIn(f"serial_id={s1.id}", res_qr.data["qr_url"])
        self.assertNotIn("customer", res_qr.data)
        self.assertNotIn("customer", res_qr.data["serial"])

        # Direct serial_id resolution & mismatch rejection
        self.assertEqual(staff_c.get(resolve_url, {"serial_id": str(s1.id)}).data["entity_type"], "SERIAL")
        self.assertEqual(
            staff_c.get(resolve_url, {"qr": qr_payload_s1, "product_id": str(plain_prod.id)}).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # 6. Permissions, visibility (DRAFT vs ACTIVE vs ARCHIVED), filters & cross-tenant isolation
        self.assertEqual(anon_c.get(shop_serials_url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon_c.get(s1_bc_url).status_code, status.HTTP_401_UNAUTHORIZED)
        for non_mgr in [staff_c, viewer_c, bm_c]:
            self.assertEqual(non_mgr.patch(s1_url, {"notes": "hack"}, format="json").status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(non_mgr.get(s1_url).status_code, status.HTTP_200_OK)

        r_list_var = staff_c.get(var_serials_url, {"status": SerialStatus.IN_STOCK, "branch_id": str(self.branch1.id)})
        self.assertEqual(r_list_var.status_code, status.HTTP_200_OK)
        self.assertIn("ITEM-000001", [x["serial_number"] for x in r_list_var.data])
        r_search = staff_c.get(shop_serials_url, {"search": "COUTURE-TAG-01"})
        self.assertEqual(r_search.status_code, status.HTTP_200_OK)
        self.assertEqual(len(r_search.data), 1)
        self.assertEqual(staff_c.get(shop_serials_url, {"status": "BOGUS"}).status_code, status.HTTP_400_BAD_REQUEST)

        # Move product to ARCHIVED -> preserves reading serials, hides from non-managers!
        catalog_services.archive_product(self.shop1.id, lux_id, self.owner1)
        self.assertEqual(client.get(s1_url).status_code, status.HTTP_200_OK)
        self.assertEqual(staff_c.get(prod_serials_url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(staff_c.get(s1_url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(staff_c.get(s1_bc_url).status_code, status.HTTP_404_NOT_FOUND)

        # Shop 2 maintains independent sequence counter & outsider is blocked
        ext_rec, _ = inv_services.record_stock_receipt(
            self.shop2.id,
            ext_branch.id,
            self.outsider,
            {
                "receipt_type": "OPENING_STOCK",
                "items": [{"variant_id": ext_var.id, "quantity": 2, "serial_numbers": ["COUTURE-TAG-01", "EXT-ONLY-2"]}],
            },
            raw_header_key="ext-sn-1",
        )
        self.assertEqual(ext_rec["movements"][0]["serial_numbers"], ["COUTURE-TAG-01", "EXT-ONLY-2"])
        ext_auto, _ = inv_services.record_stock_receipt(
            self.shop2.id,
            ext_branch.id,
            self.outsider,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": ext_var.id, "quantity": 1}]},
            raw_header_key="ext-sn-auto",
        )
        self.assertEqual(ext_auto["movements"][0]["serial_numbers"], ["ITEM-000001"])
        ext_serial = ItemSerialNumber.objects.get(shop=self.shop2, serial_number="ITEM-000001")

        self.assertEqual(outsider_c.get(shop_serials_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(outsider_c.get(s1_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(outsider_c.get(s1_qr_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(outsider_c.patch(s1_url, {"notes": "steal"}, format="json").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            client.get(f"/api/v1/shops/{self.shop1.id}/serials/{ext_serial.id}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        ext_qr_s = build_catalog_qr_payload(None, self.shop2.id, ext_prod.id, ext_var.id, serial_id=ext_serial.id)
        self.assertEqual(client.get(resolve_url, {"qr": ext_qr_s}).status_code, status.HTTP_403_FORBIDDEN)




class CatalogConcurrencyTests(TransactionTestCase):
    """PostgreSQL locking and constraint verification under concurrent catalog writes."""

    def setUp(self):
        self.media_dir = tempfile.mkdtemp(prefix="retailone_catalog_conc_")
        self.addCleanup(lambda: shutil.rmtree(self.media_dir, ignore_errors=True))

        self.owner = User.objects.create_user(email="conc_cat_owner@r1.test", password="Password123!")
        self.org = Organization.objects.create(name="Concurrent Apparel Org")
        self.mem = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.shop = shop_services.create_shop(
            self.org.id, self.owner, {"name": "Concurrency Shop", "code": "CONC"}, owner_membership_id=self.mem.id
        )
        shop_services.create_branch(self.shop.id, self.owner, {"name": "Conc Branch", "code": "CONCB"})
        shop_services.activate_shop(self.shop.id, self.owner)

    def test_parallel_product_sku_and_primary_image_operations(self):
        # 1. Parallel auto-generated product_code & slug allocation
        def _create_prod(idx):
            connections.close_all()
            try:
                return catalog_services.create_product(
                    self.shop.id, self.owner, {"name": "Classic Crew Tee"}
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_create_prod, 1)
            f2 = pool.submit(_create_prod, 2)
            p1 = f1.result()
            p2 = f2.result()

        self.assertNotEqual(p1.product_code, p2.product_code)
        self.assertNotEqual(p1.slug, p2.slug)

        # 2. Parallel duplicate SKU creation on same shop -> exactly one succeeds
        def _create_dup_sku(size_label):
            connections.close_all()
            try:
                catalog_services.create_variant(
                    self.shop.id,
                    p1.id,
                    self.owner,
                    {"size": size_label, "color": "Black", "sku": "RACE-SKU-1"},
                )
                return "ok"
            except DRFValidationError:
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(_create_dup_sku, "S")
            r2 = pool.submit(_create_dup_sku, "M")
            outcomes = sorted([r1.result(), r2.result()])

        self.assertEqual(outcomes, ["ok", "rejected"])
        self.assertEqual(ProductVariant.objects.filter(shop=self.shop, sku="RACE-SKU-1").count(), 1)

        # 3. Concurrent set_primary_product_image -> strictly one primary remains
        with override_settings(MEDIA_ROOT=self.media_dir):
            img1 = catalog_services.upload_product_image(
                self.shop.id, p1.id, self.owner, _make_image_file("p1.png"), {"is_primary": True}
            )
            img2 = catalog_services.upload_product_image(
                self.shop.id, p1.id, self.owner, _make_image_file("p2.png"), {"is_primary": False}
            )
            img3 = catalog_services.upload_product_image(
                self.shop.id, p1.id, self.owner, _make_image_file("p3.png"), {"is_primary": False}
            )

        def _set_prim(img_id):
            connections.close_all()
            try:
                return catalog_services.set_primary_product_image(self.shop.id, p1.id, img_id, self.owner)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            pa = pool.submit(_set_prim, img2.id)
            pb = pool.submit(_set_prim, img3.id)
            pa.result()
            pb.result()

        self.assertEqual(ProductImage.objects.filter(product=p1, is_primary=True).count(), 1)

        # 4. High-concurrency PostgreSQL monotonic allocation of PRD-#### & INT-<SHOP>-######
        def _create_conc_prod(idx):
            connections.close_all()
            try:
                return catalog_services.create_product(
                    self.shop.id, self.owner, {"name": f"Concurrent Apparel {idx}"}
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            prod_futs = [pool.submit(_create_conc_prod, i) for i in range(4)]
            conc_prods = [f.result() for f in prod_futs]

        created_codes = sorted(p.product_code for p in conc_prods)
        self.assertEqual(len(set(created_codes)), 4)
        self.assertEqual(created_codes, ["PRD-0003", "PRD-0004", "PRD-0005", "PRD-0006"])

        def _create_conc_variant(idx):
            connections.close_all()
            try:
                return catalog_services.create_variant(
                    self.shop.id,
                    conc_prods[idx].id,
                    self.owner,
                    {"size": f"S{idx}", "color": "Slate"},
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            var_futs = [pool.submit(_create_conc_variant, i) for i in range(4)]
            conc_vars = [f.result() for f in var_futs]

        barcodes = sorted(v.internal_barcode for v in conc_vars)
        self.assertEqual(len(set(barcodes)), 4)
        # RACE-SKU-1 in step 2 consumed INT-CONC-000001, so these 4 take 000002..000005
        self.assertEqual(
            barcodes,
            [
                "INT-CONC-000002",
                "INT-CONC-000003",
                "INT-CONC-000004",
                "INT-CONC-000005",
            ],
        )

        # Deletion leaves ShopCatalogCounter ahead so deleted sequences never repeat
        deleted_code = conc_prods[-1].product_code
        deleted_bc = conc_vars[-1].internal_barcode
        conc_prods[-1].delete()
        next_prod = catalog_services.create_product(self.shop.id, self.owner, {"name": "Post-Delete Tee"})
        next_var = catalog_services.create_variant(
            self.shop.id, next_prod.id, self.owner, {"size": "M", "color": "White"}
        )
        self.assertEqual(next_prod.product_code, "PRD-0007")
        self.assertEqual(next_var.internal_barcode, "INT-CONC-000006")
        self.assertNotEqual(next_prod.product_code, deleted_code)
        self.assertNotEqual(next_var.internal_barcode, deleted_bc)

        counter = ShopCatalogCounter.objects.get(shop=self.shop)
        self.assertEqual(counter.next_product_seq, 8)
        self.assertEqual(counter.next_barcode_seq, 7)

        # 5. High-concurrency PostgreSQL monotonic serial allocation (ITEM-000001..) & deletion safety
        serial_prod = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Bespoke Velvet Jacket", "track_serial_numbers": True, "base_price": "15000.00"},
        )
        catalog_services.activate_product(self.shop.id, serial_prod.id, self.owner)
        serial_var = catalog_services.create_variant(
            self.shop.id, serial_prod.id, self.owner, {"size": "40", "color": "Emerald"}
        )
        conc_branch = self.shop.branches.first()

        def _register_conc_serial(idx):
            connections.close_all()
            try:
                payload, _ = inv_services.record_stock_receipt(
                    self.shop.id,
                    conc_branch.id,
                    self.owner,
                    {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": serial_var.id, "quantity": 1}]},
                    raw_header_key=f"cat-conc-rec-{idx}",
                )
                return payload["movements"][0]["serial_numbers"][0]
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            s_futs = [pool.submit(_register_conc_serial, i) for i in range(4)]
            serial_codes = sorted(f.result() for f in s_futs)

        self.assertEqual(len(set(serial_codes)), 4)
        self.assertEqual(
            serial_codes,
            ["ITEM-000001", "ITEM-000002", "ITEM-000003", "ITEM-000004"],
        )

        # Parallel duplicate manual serial registration -> strictly 1 succeeds
        def _register_dup_serial(idx):
            connections.close_all()
            try:
                inv_services.record_stock_receipt(
                    self.shop.id,
                    conc_branch.id,
                    self.owner,
                    {
                        "receipt_type": "PURCHASE_RECEIPT",
                        "items": [{"variant_id": serial_var.id, "quantity": 1, "serial_numbers": ["RACE-ITEM-99"]}],
                    },
                    raw_header_key=f"cat-conc-dup-{idx}",
                )
                return "ok"
            except DRFValidationError:
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            d1 = pool.submit(_register_dup_serial, 1)
            d2 = pool.submit(_register_dup_serial, 2)
            dup_outcomes = sorted([d1.result(), d2.result()])

        self.assertEqual(dup_outcomes, ["ok", "rejected"])

        # Deletion leaves ShopCatalogCounter.next_serial_seq strictly ahead
        last_serial = ItemSerialNumber.objects.get(shop=self.shop, serial_number="ITEM-000004")
        deleted_serial = last_serial.serial_number
        last_serial.delete()
        next_payload, _ = inv_services.record_stock_receipt(
            self.shop.id,
            conc_branch.id,
            self.owner,
            {"receipt_type": "PURCHASE_RECEIPT", "items": [{"variant_id": serial_var.id, "quantity": 1}]},
            raw_header_key="cat-conc-after-del",
        )
        next_code = next_payload["movements"][0]["serial_numbers"][0]
        self.assertEqual(next_code, "ITEM-000005")
        self.assertNotEqual(next_code, deleted_serial)

        counter.refresh_from_db()
        self.assertEqual(counter.next_serial_seq, 6)


class PhaseASerialToggleGuardTests(APITestCase):
    def test_enable_serial_tracking_blocked_by_open_pos_return(self):
        from apps.pos import return_services, services as pos_services
        from apps.pos.models import POSPaymentMethod

        owner = User.objects.create_user(email="ser_tog_owner@r1.test", password="Password123!")
        org = Organization.objects.create(name="Serial Toggle Org")
        OrganizationMembership.objects.create(
            organization=org, user=owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        shop = shop_services.create_shop(org.id, owner, {"name": "Toggle Shop", "code": "TGS-1"})
        branch = shop_services.create_branch(shop.id, owner, {"name": "Main", "code": "MAIN"})
        shop_services.activate_shop(shop.id, owner)

        prod = catalog_services.create_product(
            shop.id, owner, {"name": "Open Return Kurta", "base_price": Decimal("800.00"), "track_serial_numbers": False}
        )
        catalog_services.activate_product(shop.id, prod.id, owner)
        var = catalog_services.create_variant(shop.id, prod.id, owner, {"size": "L", "color": "Blue"})
        inv_services.record_stock_receipt(
            shop.id, branch.id, owner, {"items": [{"variant_id": var.id, "quantity": 2}]}, raw_header_key="tgs-rec"
        )
        sale_payload, _ = pos_services.atomic_checkout(
            shop.id,
            branch.id,
            owner,
            {
                "items": [{"variant_id": str(var.id), "quantity": 1}],
                "payment": {
                    "payment_method": POSPaymentMethod.CASH,
                    "amount": Decimal("800.00"),
                    "tendered_amount": Decimal("800.00"),
                    "confirmed_received": True,
                },
            },
            raw_header_key="tgs-sale",
        )
        return_services.create_draft_return(
            shop.id,
            branch.id,
            owner,
            {
                "original_sale_id": sale_payload["sale"]["id"],
                "return_reason": "Exchange",
                "items": [{"sale_item_id": sale_payload["sale"]["items"][0]["id"], "quantity": 1}],
            },
            raw_header_key="tgs-ret",
        )
        with self.assertRaises(DRFValidationError):
            catalog_services.update_product(shop.id, prod.id, owner, {"track_serial_numbers": True})
