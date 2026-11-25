from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, connections, transaction
from django.test import TransactionTestCase
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient, APITestCase

from apps.catalog import services as catalog_services
from apps.customers import services as customer_services
from apps.customers.models import (
    Customer,
    CustomerOperation,
    CustomerStatus,
)
from apps.inventory import services as inv_services
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.pos.models import (
    POSPaymentMethod,
    POSReturnDetailCondition,
    POSReturnDisposition,
    POSSale,
)
from apps.shops import services as shop_services
from apps.shops.models import (
    BranchAccessScope,
    BranchRole,
    ShopRole,
    ShopStatus,
)

User = get_user_model()


class CustomersCRMAndPOSIntegrationTests(APITestCase):
    """
    Phase 8 tests:
    - Model constraints (shop+code, non-blank phone/email uniqueness, blank allowed, CustomerOperation immutability)
    - Phone/email normalization, customer CRUD, search, pagination, minimal PII list responses
    - RBAC, cross-shop/cross-tenant isolation, shop lifecycle, branch-scoped purchase & return history
    - Optional POS walk-in checkout vs customer-linked checkout, returns, and historical snapshots after deactivation
    """

    def setUp(self):
        self.owner = User.objects.create_user(email="cust_owner@r1.test", password="Password123!")
        self.bm_a = User.objects.create_user(email="cust_bm_a@r1.test", password="Password123!")
        self.staff_a = User.objects.create_user(email="cust_staff_a@r1.test", password="Password123!")
        self.staff_b = User.objects.create_user(email="cust_staff_b@r1.test", password="Password123!")
        self.viewer_a = User.objects.create_user(email="cust_viewer_a@r1.test", password="Password123!")
        self.outsider = User.objects.create_user(email="cust_outsider@r2.test", password="Password123!")

        self.org1 = Organization.objects.create(name="Kala Threads")
        self.org2 = Organization.objects.create(name="Other House")

        self.mem_owner = OrganizationMembership.objects.create(
            organization=self.org1, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.mem_bm_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.bm_a, role=OrganizationRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        self.mem_staff_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.staff_a, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_staff_b = OrganizationMembership.objects.create(
            organization=self.org1, user=self.staff_b, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        self.mem_viewer_a = OrganizationMembership.objects.create(
            organization=self.org1, user=self.viewer_a, role=OrganizationRole.VIEWER, status=MembershipStatus.ACTIVE
        )
        self.mem_outsider = OrganizationMembership.objects.create(
            organization=self.org2, user=self.outsider, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )

        self.shop = shop_services.create_shop(
            self.org1.id, self.owner, {"name": "Kala Silk", "code": "KAL"}, owner_membership_id=self.mem_owner.id
        )
        self.branch_a = shop_services.create_branch(self.shop.id, self.owner, {"name": "Branch A", "code": "BRA"})
        self.branch_b = shop_services.create_branch(self.shop.id, self.owner, {"name": "Branch B", "code": "BRB"})
        shop_services.activate_shop(self.shop.id, self.owner)

        self.shop2 = shop_services.create_shop(
            self.org2.id, self.outsider, {"name": "Other Shop", "code": "OTH"}, owner_membership_id=self.mem_outsider.id
        )
        self.branch_ext = shop_services.create_branch(self.shop2.id, self.outsider, {"name": "Ext Br", "code": "EXT"})
        shop_services.activate_shop(self.shop2.id, self.outsider)

        sm_bm_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_bm_a.id, ShopRole.SHOP_MANAGER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_bm_a.id, BranchRole.BRANCH_MANAGER)

        sm_staff_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_a.id, ShopRole.SHOP_STAFF, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_staff_a.id, BranchRole.BRANCH_STAFF)

        sm_staff_b = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_staff_b.id, ShopRole.SHOP_STAFF, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_b.id, self.owner, sm_staff_b.id, BranchRole.BRANCH_STAFF)

        sm_viewer_a = shop_services.assign_shop_member(
            self.shop.id, self.owner, self.mem_viewer_a.id, ShopRole.SHOP_VIEWER, scope=BranchAccessScope.ASSIGNED_BRANCHES
        )
        shop_services.assign_branch_staff(self.shop.id, self.branch_a.id, self.owner, sm_viewer_a.id, BranchRole.BRANCH_VIEWER)

        self.prod = catalog_services.create_product(
            self.shop.id, self.owner, {"name": "Cotton Kurta", "base_price": Decimal("800.00")}
        )
        catalog_services.activate_product(self.shop.id, self.prod.id, self.owner)
        self.var = catalog_services.create_variant(
            self.shop.id, self.prod.id, self.owner, {"size": "M", "color": "Ivory", "sku": "KUR-IVR-M"}
        )
        for br, key in ((self.branch_a, "stk-a"), (self.branch_b, "stk-b")):
            inv_services.record_stock_receipt(
                self.shop.id, br.id, self.owner, {"items": [{"variant_id": self.var.id, "quantity": 10}]}, raw_header_key=key
            )

    def _client(self, user, org=None, shop=None):
        client = APIClient()
        client.force_authenticate(user=user)
        if org:
            client.credentials(
                **({"HTTP_X_ORGANIZATION_ID": str(org.id)} | ({"HTTP_X_SHOP_ID": str(shop.id)} if shop else {}))
            )
        return client

    def _cust_base(self):
        return f"/api/v1/shops/{self.shop.id}/customers"

    def _pos_base(self):
        return f"/api/v1/shops/{self.shop.id}/pos"

    def test_phone_normalization_model_constraints_and_immutability(self):
        self.assertEqual(customer_services.normalize_phone("98100 11223"), "+919810011223")
        self.assertEqual(customer_services.normalize_phone("098100-11223"), "+919810011223")
        self.assertEqual(customer_services.normalize_phone("+91 (98100) 11223"), "+919810011223")
        self.assertEqual(customer_services.normalize_phone("+1 (555) 234-5678"), "+15552345678")
        self.assertEqual(customer_services.normalize_phone("   "), "")

        with self.assertRaises(DRFValidationError):
            customer_services.normalize_phone("123")
        with self.assertRaises(DRFValidationError):
            customer_services.normalize_phone("abc12345")

        c1 = Customer.objects.create(
            shop=self.shop,
            home_branch=self.branch_a,
            customer_code="CUS-90001",
            full_name="Walk One",
            phone="",
            email="Same@Test.com",
            created_by=self.owner,
        )
        # Multiple blank phones and blank emails allowed
        c2 = Customer.objects.create(
            shop=self.shop,
            customer_code="CUS-90002",
            full_name="Walk Two",
            phone="",
            email="",
            created_by=self.owner,
        )
        c3 = Customer.objects.create(
            shop=self.shop,
            customer_code="CUS-90003",
            full_name="Walk Three",
            phone="",
            email="",
            created_by=self.owner,
        )
        self.assertEqual(c2.phone, "")
        self.assertEqual(c3.email, "")

        # Duplicate customer_code in shop rejected at DB level
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Customer.objects.create(
                    shop=self.shop, customer_code="CUS-90001", full_name="Dup Code", created_by=self.owner
                )

        # Case-insensitive email uniqueness per shop enforced at DB level
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Customer.objects.create(
                    shop=self.shop,
                    customer_code="CUS-90004",
                    full_name="Dup Email",
                    email="same@test.com",
                    created_by=self.owner,
                )

        # Cross-shop home branch caught by clean()
        c_bad = Customer(
            shop=self.shop,
            home_branch=self.branch_ext,
            customer_code="CUS-90005",
            full_name="Cross Branch",
            created_by=self.owner,
        )
        with self.assertRaises(DjangoValidationError):
            c_bad.full_clean()

        # CustomerOperation is append-only
        customer_services.create_customer(
            self.shop.id, self.owner, {"full_name": "Op Cust"}, raw_header_key="op-cust-1"
        )
        op = CustomerOperation.objects.filter(shop=self.shop).first()
        with self.assertRaises(DjangoValidationError):
            op.save()
        with self.assertRaises(DjangoValidationError):
            op.delete()
        self.assertEqual(c1.customer_code, "CUS-90001")

    def test_customer_crud_search_pagination_list_pii_and_rbac_isolation(self):
        staff_a_client = self._client(self.staff_a, self.org1, self.shop)
        bm_a_client = self._client(self.bm_a, self.org1, self.shop)
        viewer_a_client = self._client(self.viewer_a, self.org1, self.shop)
        outsider_client = self._client(self.outsider, self.org2, self.shop2)

        # Staff A can create customer for branch_a (normalized phone & email)
        res = staff_a_client.post(
            f"{self._cust_base()}/",
            {
                "full_name": "Meera Iyer",
                "phone": "98100 11223",
                "email": "Meera.Iyer@Example.COM",
                "home_branch_id": str(self.branch_a.id),
                "marketing_opt_in": True,
                "notes": "Prefers natural cotton",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="cust-c-1",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["customer_code"], "CUS-00001")
        self.assertEqual(res.data["phone"], "+919810011223")
        self.assertEqual(res.data["email"], "meera.iyer@example.com")
        cust_id = res.data["id"]

        # Idempotent replay returns 201 and same code; payload mismatch returns 409
        replay = staff_a_client.post(
            f"{self._cust_base()}/",
            {
                "full_name": "Meera Iyer",
                "phone": "98100 11223",
                "email": "Meera.Iyer@Example.COM",
                "home_branch_id": str(self.branch_a.id),
                "marketing_opt_in": True,
                "notes": "Prefers natural cotton",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="cust-c-1",
        )
        self.assertEqual(replay.status_code, status.HTTP_201_CREATED)
        self.assertEqual(replay.data["id"], cust_id)
        self.assertEqual(
            staff_a_client.post(
                f"{self._cust_base()}/",
                {"full_name": "Other Name", "phone": "9810011223"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-c-1",
            ).status_code,
            status.HTTP_409_CONFLICT,
        )

        # Normalized phone duplicate rejected even formatted differently; shop2 can use same phone (shop-scoped!)
        dup = staff_a_client.post(
            f"{self._cust_base()}/",
            {"full_name": "Duplicate Phone", "phone": "098100-11223"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="cust-c-dup",
        )
        self.assertEqual(dup.status_code, status.HTTP_400_BAD_REQUEST)
        other_shop_ok = outsider_client.post(
            f"/api/v1/shops/{self.shop2.id}/customers/",
            {"full_name": "Meera Shop2", "phone": "9810011223"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="cust-s2-1",
        )
        self.assertEqual(other_shop_ok.status_code, status.HTTP_201_CREATED)

        # Blank phone/email allows multiple profiles
        self.assertEqual(
            staff_a_client.post(
                f"{self._cust_base()}/",
                {"full_name": "No Phone A"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-np-1",
            ).status_code,
            status.HTTP_201_CREATED,
        )
        self.assertEqual(
            staff_a_client.post(
                f"{self._cust_base()}/",
                {"full_name": "No Phone B"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-np-2",
            ).status_code,
            status.HTTP_201_CREATED,
        )

        # List minimizes PII (omits notes, marketing_opt_in, created_by_email) & searches by formatted phone/code/email
        list_res = staff_a_client.get(f"{self._cust_base()}/?search=98100%2011223")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(list_res.data["count"], 1)
        row = list_res.data["results"][0]
        self.assertEqual(row["customer_code"], "CUS-00001")
        self.assertNotIn("notes", row)
        self.assertNotIn("marketing_opt_in", row)
        self.assertNotIn("created_by_email", row)

        # Detail returns full profile
        det_res = viewer_a_client.get(f"{self._cust_base()}/{cust_id}/")
        self.assertEqual(det_res.status_code, status.HTTP_200_OK)
        self.assertEqual(det_res.data["notes"], "Prefers natural cotton")

        # Staff A cannot create for unauthorized Branch B (403); Viewer cannot create/edit (403); Outsider blocked (403)
        self.assertEqual(
            staff_a_client.post(
                f"{self._cust_base()}/",
                {"full_name": "Branch B Guy", "home_branch_id": str(self.branch_b.id)},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-brb-deny",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            viewer_a_client.post(
                f"{self._cust_base()}/",
                {"full_name": "Viewer Fail"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-v-deny",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        # Staff B (Branch B only) cannot edit or hijack Branch A customer by clearing/changing home_branch_id
        staff_b_client = self._client(self.staff_b, self.org1, self.shop)
        self.assertEqual(
            staff_b_client.patch(
                f"{self._cust_base()}/{cust_id}/",
                {"home_branch_id": None, "notes": "Hijack attempt"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-brb-hijack-1",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            staff_b_client.patch(
                f"{self._cust_base()}/{cust_id}/",
                {"home_branch_id": str(self.branch_b.id)},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-brb-hijack-2",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Staff A can clear home_branch_id on their own branch's customer
        clr = staff_a_client.patch(
            f"{self._cust_base()}/{cust_id}/",
            {"home_branch_id": None},
            format="json",
            HTTP_IDEMPOTENCY_KEY="cust-bra-clear",
        )
        self.assertEqual(clr.status_code, status.HTTP_200_OK)
        self.assertIsNone(clr.data["home_branch_id"])

        # Outsider blocked (403)
        self.assertEqual(
            outsider_client.get(f"{self._cust_base()}/{cust_id}/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Deactivate & Reactivate restricted to Manager+ with auth-before-replay
        self.assertEqual(
            staff_a_client.post(
                f"{self._cust_base()}/{cust_id}/deactivate/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-deact-1",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        deact = bm_a_client.post(
            f"{self._cust_base()}/{cust_id}/deactivate/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="cust-deact-1",
        )
        self.assertEqual(deact.status_code, status.HTTP_200_OK)
        self.assertEqual(deact.data["status"], CustomerStatus.INACTIVE)
        # Staff replay of Manager's key MUST return 403
        self.assertEqual(
            staff_a_client.post(
                f"{self._cust_base()}/{cust_id}/deactivate/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-deact-1",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Inactive shop blocks mutations
        self.shop.__class__.objects.filter(pk=self.shop.id).update(status=ShopStatus.INACTIVE)
        self.assertEqual(
            bm_a_client.post(
                f"{self._cust_base()}/{cust_id}/reactivate/",
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="cust-inact-shop",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.shop.__class__.objects.filter(pk=self.shop.id).update(status=ShopStatus.ACTIVE)

        react = bm_a_client.post(
            f"{self._cust_base()}/{cust_id}/reactivate/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="cust-react-1",
        )
        self.assertEqual(react.status_code, status.HTTP_200_OK)
        self.assertEqual(react.data["status"], CustomerStatus.ACTIVE)

    def test_pos_walk_in_customer_linked_history_branch_scoping_and_deactivation_snapshots(self):
        owner_client = self._client(self.owner, self.org1, self.shop)
        staff_a_client = self._client(self.staff_a, self.org1, self.shop)
        staff_b_client = self._client(self.staff_b, self.org1, self.shop)
        bm_a_client = self._client(self.bm_a, self.org1, self.shop)
        outsider_client = self._client(self.outsider, self.org2, self.shop2)

        # Shop2 customer cannot be used on Shop1 POS
        cust_s2 = outsider_client.post(
            f"/api/v1/shops/{self.shop2.id}/customers/",
            {"full_name": "Ext Buyer", "phone": "9900011223"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-s2-cust",
        ).data

        # Create active Shop1 customer
        cust = staff_a_client.post(
            f"{self._cust_base()}/",
            {"full_name": "Rohan Verma", "phone": "98765 43210"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-s1-cust",
        ).data

        # 1. Walk-in checkout without customer_id continues working normally
        walkin = staff_a_client.post(
            f"{self._pos_base()}/branches/{self.branch_a.id}/checkout/",
            {
                "customer_name": "Walkin Guest",
                "items": [{"variant_id": str(self.var.id), "quantity": 1}],
                "payment": {"payment_method": POSPaymentMethod.CASH, "amount": "800.00", "tendered_amount": "800.00"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-walkin-1",
        )
        self.assertEqual(walkin.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(walkin.data["sale"]["customer_id"])
        self.assertEqual(walkin.data["sale"]["customer_name"], "Walkin Guest")

        # 2. Cross-shop customer rejected at POS checkout
        self.assertEqual(
            staff_a_client.post(
                f"{self._pos_base()}/branches/{self.branch_a.id}/checkout/",
                {
                    "customer_id": cust_s2["id"],
                    "items": [{"variant_id": str(self.var.id), "quantity": 1}],
                    "payment": {"payment_method": POSPaymentMethod.CASH, "amount": "800.00", "tendered_amount": "800.00"},
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="pos-xshop-cust",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # 3. Customer-linked checkout at Branch A (qty=2 -> 1600) AND Branch B (qty=1 -> 800)
        sale_a = staff_a_client.post(
            f"{self._pos_base()}/branches/{self.branch_a.id}/checkout/",
            {
                "customer_id": cust["id"],
                "items": [{"variant_id": str(self.var.id), "quantity": 2}],
                "payment": {"payment_method": POSPaymentMethod.CASH, "amount": "1600.00", "tendered_amount": "1600.00"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-bra",
        )
        self.assertEqual(sale_a.status_code, status.HTTP_201_CREATED)
        self.assertEqual(sale_a.data["sale"]["customer_id"], cust["id"])
        self.assertEqual(sale_a.data["sale"]["customer_code"], "CUS-00001")
        self.assertEqual(sale_a.data["sale"]["customer_name"], "Rohan Verma")
        self.assertEqual(sale_a.data["sale"]["customer_phone"], "+919876543210")

        sale_b = staff_b_client.post(
            f"{self._pos_base()}/branches/{self.branch_b.id}/checkout/",
            {
                "customer_id": cust["id"],
                "items": [{"variant_id": str(self.var.id), "quantity": 1}],
                "payment": {"payment_method": POSPaymentMethod.CASH, "amount": "800.00", "tendered_amount": "800.00"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-brb",
        )
        self.assertEqual(sale_b.status_code, status.HTTP_201_CREATED)

        # 4. Now deactivate customer:
        bm_a_client.post(
            f"{self._cust_base()}/{cust['id']}/deactivate/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-deact",
        )

        # Inactive customer CANNOT be used on new POS sale/checkout
        self.assertEqual(
            staff_a_client.post(
                f"{self._pos_base()}/branches/{self.branch_a.id}/checkout/",
                {
                    "customer_id": cust["id"],
                    "items": [{"variant_id": str(self.var.id), "quantity": 1}],
                    "payment": {"payment_method": POSPaymentMethod.CASH, "amount": "800.00", "tendered_amount": "800.00"},
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="pos-cust-inact-chk",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Historical receipt stays readable & preserves snapshots/customer_code
        rcp_a = staff_a_client.get(f"{self._pos_base()}/sales/{sale_a.data['sale']['id']}/receipt/")
        self.assertEqual(rcp_a.status_code, status.HTTP_200_OK)
        self.assertEqual(rcp_a.data["customer_code"], "CUS-00001")
        self.assertEqual(rcp_a.data["customer_name"], "Rohan Verma")

        # Partial return on historical sale STILL works after customer deactivation, inheriting sale.customer
        si_a_id = sale_a.data["sale"]["items"][0]["id"]
        pay_a_id = sale_a.data["sale"]["payments"][0]["id"]
        ret = staff_a_client.post(
            f"{self._pos_base()}/returns/",
            {
                "branch_id": str(self.branch_a.id),
                "original_sale_id": sale_a.data["sale"]["id"],
                "items": [{"sale_item_id": si_a_id, "quantity": 1}],
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-ret-1",
        )
        self.assertEqual(ret.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ret.data["customer_id"], cust["id"])
        self.assertEqual(ret.data["customer_name"], "Rohan Verma")

        # Complete full Phase 7B2 return cycle cleanly
        ri_id = ret.data["items"][0]["id"]
        staff_a_client.post(
            f"{self._pos_base()}/returns/{ret.data['id']}/inspect/",
            {
                "items": [
                    {
                        "return_item_id": ri_id,
                        "details": [
                            {
                                "condition": POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                                "disposition": POSReturnDisposition.RESTOCK_SELLABLE,
                                "quantity": 1,
                            }
                        ],
                    }
                ]
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-ret-ins",
        )
        bm_a_client.post(
            f"{self._pos_base()}/returns/{ret.data['id']}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-ret-app",
        )
        ref = staff_a_client.post(
            f"{self._pos_base()}/returns/{ret.data['id']}/refunds/",
            {"original_payment_id": pay_a_id, "amount": "800.00"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-ret-ref",
        ).data["refunds"][0]["id"]
        bm_a_client.post(
            f"{self._pos_base()}/returns/{ret.data['id']}/refunds/{ref}/approve/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-ret-ref-app",
        )
        bm_a_client.post(
            f"{self._pos_base()}/returns/{ret.data['id']}/refunds/{ref}/record-manual/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-ret-ref-rec",
        )
        comp = bm_a_client.post(
            f"{self._pos_base()}/returns/{ret.data['id']}/complete/",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="pos-cust-ret-comp",
        )
        self.assertEqual(comp.status_code, status.HTTP_200_OK)
        self.assertEqual(comp.data["customer_code"], "CUS-00001")

        # 5. Customer purchase/return history strictly enforces branch isolation!
        owner_hist = owner_client.get(f"{self._cust_base()}/{cust['id']}/history/")
        self.assertEqual(owner_hist.status_code, status.HTTP_200_OK)
        self.assertEqual(owner_hist.data["summary"]["completed_sales_count"], 2)
        self.assertEqual(owner_hist.data["summary"]["total_spent"], "2400.00")
        self.assertEqual(owner_hist.data["summary"]["settled_refund_total"], "800.00")

        staff_a_hist = staff_a_client.get(f"{self._cust_base()}/{cust['id']}/history/")
        self.assertEqual(staff_a_hist.status_code, status.HTTP_200_OK)
        self.assertEqual(staff_a_hist.data["summary"]["completed_sales_count"], 1)
        self.assertEqual(staff_a_hist.data["summary"]["total_spent"], "1600.00")
        self.assertEqual(staff_a_hist.data["sales"][0]["branch_code"], "BRA")

        # Staff A querying Branch B history explicitly gets 403
        self.assertEqual(
            staff_a_client.get(
                f"{self._cust_base()}/{cust['id']}/history/?branch_id={self.branch_b.id}"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Referenced customer cannot be deleted at DB level (on_delete=PROTECT)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Customer.objects.filter(pk=cust["id"]).delete()
        self.assertEqual(POSSale.objects.filter(customer_id=cust["id"]).count(), 2)


class CustomerConcurrencyTests(TransactionTestCase):
    """Real PostgreSQL concurrency tests for sequential CUS-##### allocation and duplicate normalized phone race."""

    def setUp(self):
        self.owner = User.objects.create_user(email="conc_cust_owner@r1.test", password="Password123!")
        self.org = Organization.objects.create(name="Concurrent Customers Co")
        self.mem = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.shop = shop_services.create_shop(
            self.org.id, self.owner, {"name": "Conc Cust Shop", "code": "CCST"}, owner_membership_id=self.mem.id
        )
        self.b1 = shop_services.create_branch(self.shop.id, self.owner, {"name": "Main", "code": "MAIN"})
        shop_services.activate_shop(self.shop.id, self.owner)

    def test_concurrent_customer_code_allocation_and_duplicate_phone_race(self):
        def _create(name, phone, key):
            connections.close_all()
            try:
                res, _ = customer_services.create_customer(
                    self.shop.id,
                    self.owner,
                    {"full_name": name, "phone": phone},
                    raw_header_key=key,
                )
                return ("ok", res["customer_code"])
            except DRFValidationError:
                return ("rejected", None)
            finally:
                connections.close_all()

        # 4 concurrent creations with distinct phones -> 4 unique sequential CUS-##### codes
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(_create, f"Cust {idx}", f"981000000{idx}", f"conc-cust-{idx}")
                for idx in range(4)
            ]
            results = [f.result() for f in futs]

        self.assertTrue(all(r[0] == "ok" for r in results))
        codes = {r[1] for r in results}
        self.assertEqual(codes, {"CUS-00001", "CUS-00002", "CUS-00003", "CUS-00004"})

        # 2 concurrent creations racing with equivalent normalized phones -> 1 succeeds, 1 rejected cleanly
        with ThreadPoolExecutor(max_workers=2) as pool:
            d1 = pool.submit(_create, "Race A", "98200 55443", "conc-dup-1")
            d2 = pool.submit(_create, "Race B", "+91-9820055443", "conc-dup-2")
            outcomes = sorted([d1.result()[0], d2.result()[0]])

        self.assertEqual(outcomes, ["ok", "rejected"])
