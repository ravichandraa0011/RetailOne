import io
import shutil
import tempfile
from decimal import Decimal
from PIL import Image

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.inventory import services as inv_services
from apps.marketplace import services as mkt_services
from apps.marketplace.models import MarketplaceListing, MarketplaceListingStatus
from apps.organizations.models import MembershipStatus, Organization, OrganizationMembership, OrganizationRole
from apps.shops import services as shop_services
from apps.shops.models import (
    AssignmentStatus,
    BranchAccessScope,
    BranchRole,
    ShopMembership,
    ShopRole,
)

User = get_user_model()


class MarketplaceSettingsListingsAndDiscoveryTests(APITestCase):
    """Phase 9 tests: owner opt-in, settings validation, listing CRUD/pricing, and public discovery."""

    def setUp(self):
        self.owner = User.objects.create_user(email="mkt_owner@r1.test", password="Password123!")
        self.admin_user = User.objects.create_user(email="mkt_admin@r1.test", password="Password123!")
        self.manager = User.objects.create_user(email="mkt_mgr@r1.test", password="Password123!")
        self.staff = User.objects.create_user(email="mkt_staff@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="mkt_outsider@r1.test", password="Password123!")

        self.org = Organization.objects.create(name="Marketplace Test Org")
        self.mem_owner = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_admin = OrganizationMembership.objects.create(
            organization=self.org, user=self.admin_user, role=OrganizationRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.mem_mgr = OrganizationMembership.objects.create(
            organization=self.org, user=self.manager, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff = OrganizationMembership.objects.create(
            organization=self.org, user=self.staff, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )

        self.shop = shop_services.create_shop(
            self.org.id, self.owner, {"name": "Aura Apparel", "code": "AURA"}, owner_membership_id=self.mem_owner.id
        )
        self.branch_a = shop_services.create_branch(self.shop.id, self.owner, {"name": "Main", "code": "MAIN"})
        self.branch_b = shop_services.create_branch(self.shop.id, self.owner, {"name": "Annex", "code": "ANNEX"})
        shop_services.activate_shop(self.shop.id, self.owner)

        self.sm_mgr = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_mgr.id, ShopRole.SHOP_MANAGER, BranchAccessScope.ALL_BRANCHES
        )
        self.sm_staff = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff.id, ShopRole.SHOP_STAFF, BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(
            self.shop.id, self.branch_a.id, self.owner, self.sm_staff.id, BranchRole.BRANCH_STAFF
        )

        # Second shop for cross-tenant isolation tests
        self.other_org = Organization.objects.create(name="Other Apparel Co")
        self.other_mem = OrganizationMembership.objects.create(
            organization=self.other_org, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.other_shop = shop_services.create_shop(
            self.other_org.id,
            self.outsider,
            {"name": "Rival Couture", "code": "RIVAL"},
            owner_membership_id=self.other_mem.id,
        )
        self.other_branch = shop_services.create_branch(
            self.other_shop.id, self.outsider, {"name": "HQ", "code": "HQ"}
        )
        shop_services.activate_shop(self.other_shop.id, self.outsider)

        self.prod = catalog_services.create_product(
            self.shop.id,
            self.owner,
            {"name": "Linen Kurta", "brand": "Aura", "base_price": "1200.00"},
        )
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)
        self.var_m = catalog_services.create_variant(
            self.shop.id,
            self.prod.id,
            self.owner,
            {"size": "M", "color": "Ivory", "sku": "AUR-KUR-M", "price_override": "1350.00"},
        )
        self.var_l = catalog_services.create_variant(
            self.shop.id,
            self.prod.id,
            self.owner,
            {"size": "L", "color": "Ivory", "sku": "AUR-KUR-L"},
        )

        inv_services.record_stock_receipt(
            self.shop.id,
            self.branch_a.id,
            self.owner,
            {
                "receipt_type": "OPENING_STOCK",
                "items": [
                    {"variant_id": self.var_m.id, "quantity": 5},
                    {"variant_id": self.var_l.id, "quantity": 3},
                ],
            },
            raw_header_key="seed-mkt-lst-1",
        )

    def _client(self, user=None, org=None, shop=None):
        c = APIClient()
        if user:
            c.force_authenticate(user=user)
        if org:
            c.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
        if shop and org:
            c.credentials(HTTP_X_ORGANIZATION_ID=str(org.id), HTTP_X_SHOP_ID=str(shop.id))
        return c

    def test_owner_only_opt_in_and_settings_validation(self):
        shop_url = f"/api/v1/shops/{self.shop.id}/"
        settings_url = f"/api/v1/shops/{self.shop.id}/marketplace/settings/"

        # Admin & Shop Manager CANNOT toggle is_marketplace_enabled (Owner-only)
        self.assertEqual(
            self._client(self.admin_user).patch(shop_url, {"is_marketplace_enabled": True}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._client(self.manager).patch(shop_url, {"is_marketplace_enabled": True}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._client(self.owner).patch(shop_url, {"is_marketplace_enabled": True}, format="json").status_code,
            status.HTTP_200_OK,
        )

        # Shop Manager (ALL_BRANCHES) CAN configure ShopMarketplaceSettings
        r_get = self._client(self.manager).get(settings_url)
        self.assertEqual(r_get.status_code, 200)
        self.assertTrue(r_get.data["accepts_delivery"])
        self.assertTrue(r_get.data["accepts_cod"])
        self.assertTrue(r_get.data["accepts_pickup"])
        self.assertTrue(r_get.data["accepts_pay_at_pickup"])
        self.assertEqual(r_get.data["default_fulfillment_branch"], str(self.branch_a.id))

        # Validation rejects accepts_delivery=True without accepts_cod
        r_bad_cod = self._client(self.manager).patch(
            settings_url,
            {"accepts_delivery": True, "accepts_cod": False},
            format="json",
        )
        self.assertEqual(r_bad_cod.status_code, status.HTTP_400_BAD_REQUEST)

        # Validation rejects accepts_pickup=True without accepts_pay_at_pickup
        r_bad_pup = self._client(self.manager).patch(
            settings_url,
            {"accepts_pickup": True, "accepts_pay_at_pickup": False},
            format="json",
        )
        self.assertEqual(r_bad_pup.status_code, status.HTTP_400_BAD_REQUEST)

        # Validation rejects cross-shop fulfillment branch
        r_bad_br = self._client(self.manager).patch(
            settings_url,
            {"default_fulfillment_branch_id": str(self.other_branch.id)},
            format="json",
        )
        self.assertEqual(r_bad_br.status_code, status.HTTP_400_BAD_REQUEST)

        # Validation rejects inactive fulfillment branch
        shop_services.deactivate_branch(self.shop.id, self.branch_b.id, self.owner)
        r_inact_br = self._client(self.manager).patch(
            settings_url,
            {"default_fulfillment_branch_id": str(self.branch_b.id)},
            format="json",
        )
        self.assertEqual(r_inact_br.status_code, status.HTTP_400_BAD_REQUEST)

        # Staff cannot mutate settings, outsider gets 403, tampered headers rejected
        self.assertEqual(
            self._client(self.staff).patch(settings_url, {"public_tagline": "x"}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._client(self.outsider).get(settings_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._client(self.owner, org=self.other_org, shop=self.shop).get(settings_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_listing_consistency_pricing_precedence_and_public_discovery(self):
        listings_url = f"/api/v1/shops/{self.shop.id}/marketplace/listings/"

        # Staff cannot create listings
        self.assertEqual(
            self._client(self.staff).post(listings_url, {"product_id": str(self.prod.id)}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Cross-shop product rejected
        other_prod = catalog_services.create_product(
            self.other_shop.id, self.outsider, {"name": "Rival Jacket", "base_price": "2500.00"}
        )
        self.assertEqual(
            self._client(self.manager)
            .post(listings_url, {"product_id": str(other_prod.id)}, format="json")
            .status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Create listing with marketplace override on var_m only
        r_create = self._client(self.manager).post(
            listings_url,
            {
                "product_id": str(self.prod.id),
                "title_override": "Summer Linen Kurta",
                "variant_offers": [
                    {"variant_id": str(self.var_m.id), "is_listed": True, "marketplace_price": "1499.00"},
                    {"variant_id": str(self.var_l.id), "is_listed": True},
                ],
            },
            format="json",
        )
        self.assertEqual(r_create.status_code, status.HTTP_201_CREATED)
        listing_id = r_create.data["id"]

        # Verify price precedence: var_m = 1499.00 (listing override), var_l = 1200.00 (product base_price)
        offers_by_id = {o["variant_id"]: o for o in r_create.data["variant_offers"]}
        self.assertEqual(offers_by_id[str(self.var_m.id)]["effective_price"], "1499.00")
        self.assertEqual(offers_by_id[str(self.var_l.id)]["effective_price"], "1200.00")

        # Cannot publish while shop has is_marketplace_enabled=False
        pub_url = f"/api/v1/shops/{self.shop.id}/marketplace/listings/{listing_id}/publish/"
        self.assertEqual(self._client(self.manager).post(pub_url, {}, format="json").status_code, 400)

        # Zero / negative listing override rejected
        self.assertEqual(
            self._client(self.manager)
            .patch(
                f"{listings_url}{listing_id}/",
                {"variant_offers": [{"variant_id": str(self.var_m.id), "marketplace_price": "0.00"}]},
                format="json",
            )
            .status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Opt shop in and publish
        self._client(self.owner).patch(f"/api/v1/shops/{self.shop.id}/", {"is_marketplace_enabled": True}, format="json")
        r_pub = self._client(self.manager).post(pub_url, {}, format="json")
        self.assertEqual(r_pub.status_code, status.HTTP_200_OK)
        self.assertEqual(r_pub.data["status"], MarketplaceListingStatus.PUBLISHED)

        # Public discovery works anonymously & strips internal on_hand/reserved fields
        anon = APIClient()
        r_shops = anon.get("/api/v1/marketplace/shops/")
        self.assertEqual(r_shops.status_code, 200)
        self.assertEqual(r_shops.data["count"], 1)
        self.assertEqual(r_shops.data["results"][0]["slug"], self.shop.slug)

        r_prods = anon.get("/api/v1/marketplace/products/", {"q": "Summer", "in_stock_only": "true"})
        self.assertEqual(r_prods.status_code, 200)
        self.assertEqual(r_prods.data["count"], 1)
        pub_item = r_prods.data["results"][0]
        self.assertEqual(pub_item["min_price"], "1200.00")
        self.assertEqual(pub_item["max_price"], "1499.00")
        self.assertNotIn("on_hand", pub_item["variant_offers"][0])
        self.assertNotIn("reserved", pub_item["variant_offers"][0])

        # Pausing hides from public storefront cleanly
        self._client(self.manager).post(f"{listings_url}{listing_id}/pause/", {}, format="json")
        self.assertEqual(anon.get("/api/v1/marketplace/products/").data["count"], 0)
        self.assertEqual(anon.get(f"/api/v1/marketplace/products/{listing_id}/").status_code, 404)

    def test_marketplace_listing_exposes_multi_angle_and_variant_images(self):
        media_dir = tempfile.mkdtemp(prefix="retailone_mkt_img_")
        self.addCleanup(lambda: shutil.rmtree(media_dir, ignore_errors=True))

        def _img(name):
            buf = io.BytesIO()
            Image.new("RGB", (60, 60), color=(40, 90, 120)).save(buf, format="PNG")
            buf.seek(0)
            return SimpleUploadedFile(name, buf.read(), content_type="image/png")

        with override_settings(MEDIA_ROOT=media_dir):
            catalog_services.upload_product_image(
                self.shop.id,
                self.prod.id,
                self.owner,
                _img("front.png"),
                {"photo_type": "FRONT", "alt_text": "Kurta front", "is_primary": True},
            )
            catalog_services.upload_product_image(
                self.shop.id,
                self.prod.id,
                self.owner,
                _img("detail.png"),
                {
                    "photo_type": "DETAIL",
                    "variant_id": self.var_m.id,
                    "alt_text": "Embroidery closeup",
                    "is_primary": False,
                },
            )

            self._client(self.owner).patch(f"/api/v1/shops/{self.shop.id}/", {"is_marketplace_enabled": True}, format="json")
            r_create = self._client(self.manager).post(
                f"/api/v1/shops/{self.shop.id}/marketplace/listings/",
                {
                    "product_id": str(self.prod.id),
                    "variant_offers": [{"variant_id": str(self.var_m.id), "is_listed": True}],
                },
                format="json",
            )
            self.assertEqual(r_create.status_code, status.HTTP_201_CREATED)
            listing_id = r_create.data["id"]
            r_pub = self._client(self.manager).post(
                f"/api/v1/shops/{self.shop.id}/marketplace/listings/{listing_id}/publish/",
                {},
                format="json",
            )
            self.assertEqual(r_pub.status_code, status.HTTP_200_OK)

            res = APIClient().get(f"/api/v1/marketplace/products/{listing_id}/")
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            imgs = res.data["images"]
            self.assertEqual(len(imgs), 2)
            self.assertEqual(imgs[0]["photo_type"], "FRONT")
            self.assertTrue(imgs[0]["is_primary"])
            self.assertIsNone(imgs[0]["variant_id"])
            self.assertEqual(imgs[1]["photo_type"], "DETAIL")
            self.assertEqual(imgs[1]["variant_id"], str(self.var_m.id))

    def test_suspended_organization_hidden_from_public_discovery(self):
        self._client(self.owner).patch(f"/api/v1/shops/{self.shop.id}/", {"is_marketplace_enabled": True}, format="json")
        r_create = self._client(self.manager).post(
            f"/api/v1/shops/{self.shop.id}/marketplace/listings/",
            {
                "product_id": str(self.prod.id),
                "variant_offers": [{"variant_id": str(self.var_m.id), "is_listed": True}],
            },
            format="json",
        )
        self.assertEqual(r_create.status_code, status.HTTP_201_CREATED)
        listing_id = r_create.data["id"]
        self.assertEqual(
            self._client(self.manager)
            .post(f"/api/v1/shops/{self.shop.id}/marketplace/listings/{listing_id}/publish/", {}, format="json")
            .status_code,
            status.HTTP_200_OK,
        )

        anon = APIClient()
        self.assertEqual(anon.get("/api/v1/marketplace/shops/").data["count"], 1)
        self.assertEqual(anon.get("/api/v1/marketplace/products/").data["count"], 1)

        self.org.is_active = False
        self.org.save(update_fields=["is_active"])

        self.assertEqual(anon.get("/api/v1/marketplace/shops/").data["count"], 0)
        self.assertEqual(anon.get("/api/v1/marketplace/products/").data["count"], 0)
        self.assertEqual(anon.get(f"/api/v1/marketplace/products/{listing_id}/").status_code, status.HTTP_404_NOT_FOUND)
