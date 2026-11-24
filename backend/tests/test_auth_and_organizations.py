import uuid
from django.urls import reverse
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from apps.organizations.models import (
    Organization,
    OrganizationMembership,
    OrganizationRole,
    MembershipStatus,
)

User = get_user_model()


class AuthenticationAndOrganizationTests(APITestCase):
    """
    Comprehensive test suite for Phase 3:
    - User registration, login, JWT token rotation and blacklist.
    - User profiles and memberships.
    - Organization creation and atomic Owner assignment.
    - Multi-tenant role isolation (different roles across different orgs).
    - Last-active-owner protection.
    - Automated cross-tenant security and authorization boundaries.
    """

    def setUp(self):
        # Create primary test users
        self.user1 = User.objects.create_user(
            email="owner@retailone.test",
            password="StrongPassword123!",
            first_name="Alice",
            last_name="Owner",
        )
        self.user2 = User.objects.create_user(
            email="manager@retailone.test",
            password="StrongPassword123!",
            first_name="Bob",
            last_name="Manager",
        )
        self.user3 = User.objects.create_user(
            email="outsider@retailone.test",
            password="StrongPassword123!",
            first_name="Charlie",
            last_name="Outsider",
        )

        # Create Organization 1 owned by User 1
        self.org1 = Organization.objects.create(
            name="Org One Retail",
            legal_name="Org One Private Limited",
            tax_identifier="29ABCDE1234F1Z5",
        )
        self.membership_u1_o1 = OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.user1,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )

        # Create Organization 2 owned by User 2
        self.org2 = Organization.objects.create(
            name="Org Two Fashion",
            legal_name="Org Two Garments Ltd",
            tax_identifier="27AABCT2345D1Z2",
        )
        self.membership_u2_o2 = OrganizationMembership.objects.create(
            organization=self.org2,
            user=self.user2,
            role=OrganizationRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )

    def get_jwt_header(self, user):
        refresh = RefreshToken.for_user(user)
        return {'HTTP_AUTHORIZATION': f'Bearer {refresh.access_token}'}

    # =========================================================================
    # 1. USER REGISTRATION & AUTHENTICATION TESTS
    # =========================================================================

    def test_user_registration_success(self):
        url = reverse('auth-register')
        payload = {
            "email": "newuser@retailone.test",
            "password": "SecurePassword987!",
            "password_confirm": "SecurePassword987!",
            "first_name": "New",
            "last_name": "User",
            "phone_number": "+919876543210",
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("user", response.data)
        self.assertEqual(response.data["user"]["email"], "newuser@retailone.test")

        # Verify UUID primary key
        created_user = User.objects.get(email="newuser@retailone.test")
        self.assertIsInstance(created_user.id, uuid.UUID)

    def test_user_registration_password_mismatch(self):
        url = reverse('auth-register')
        payload = {
            "email": "mismatch@retailone.test",
            "password": "Password123!",
            "password_confirm": "DifferentPassword123!",
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password_confirm", response.data)

    def test_user_registration_duplicate_email(self):
        url = reverse('auth-register')
        payload = {
            "email": "OWNER@retailone.test",  # case-insensitive test
            "password": "StrongPassword123!",
            "password_confirm": "StrongPassword123!",
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    def test_user_login_success_and_jwt_tokens(self):
        url = reverse('auth-login')
        payload = {
            "email": "owner@retailone.test",
            "password": "StrongPassword123!",
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)
        self.assertIn("user", response.data)

    def test_user_login_invalid_password(self):
        url = reverse('auth-login')
        payload = {
            "email": "owner@retailone.test",
            "password": "WrongPassword999!",
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_current_user_profile_and_memberships(self):
        url = reverse('auth-me')
        headers = self.get_jwt_header(self.user1)
        response = self.client.get(url, **headers)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], self.user1.email)
        self.assertEqual(len(response.data["memberships"]), 1)
        self.assertEqual(response.data["memberships"][0]["role"], "OWNER")
        self.assertEqual(response.data["memberships"][0]["organization_name"], self.org1.name)

    # =========================================================================
    # 2. ORGANIZATION CREATION & MULTI-TENANT ROLE TESTS
    # =========================================================================

    def test_organization_creation_assigns_owner_atomically(self):
        url = reverse('organization-list-create')
        headers = self.get_jwt_header(self.user1)
        payload = {
            "name": "New Enterprise Mall Stores",
            "legal_name": "New Enterprise Ltd",
            "tax_identifier": "07AAAAA0000A1Z5",
        }
        response = self.client.post(url, payload, format='json', **headers)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        new_org_id = response.data["id"]

        # Verify creator is automatically OWNER
        membership = OrganizationMembership.objects.get(
            organization_id=new_org_id,
            user=self.user1,
        )
        self.assertEqual(membership.role, OrganizationRole.OWNER)
        self.assertEqual(membership.status, MembershipStatus.ACTIVE)

    def test_multi_organization_different_roles_per_user(self):
        """
        Verify that a single user account can hold completely different roles
        across multiple organizations without a global business role.
        """
        # User 1 is OWNER in Org 1.
        # Add User 1 as MANAGER in Org 2:
        OrganizationMembership.objects.create(
            organization=self.org2,
            user=self.user1,
            role=OrganizationRole.MANAGER,
            status=MembershipStatus.ACTIVE,
        )

        # Create Org 3 and add User 1 as STAFF:
        org3 = Organization.objects.create(name="Org Three Boutique")
        OrganizationMembership.objects.create(
            organization=org3,
            user=self.user1,
            role=OrganizationRole.STAFF,
            status=MembershipStatus.ACTIVE,
        )

        # Query user profile
        headers = self.get_jwt_header(self.user1)
        response = self.client.get(reverse('auth-me'), **headers)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        memberships_map = {m["organization_id"]: m["role"] for m in response.data["memberships"]}
        self.assertEqual(memberships_map[str(self.org1.id)], "OWNER")
        self.assertEqual(memberships_map[str(self.org2.id)], "MANAGER")
        self.assertEqual(memberships_map[str(org3.id)], "STAFF")

    def test_unique_constraint_one_membership_per_user_per_org(self):
        """Verify database UniqueConstraint prevents duplicate membership for same user in same org."""
        with self.assertRaises(Exception):
            OrganizationMembership.objects.create(
                organization=self.org1,
                user=self.user1,
                role=OrganizationRole.STAFF,
            )

    # =========================================================================
    # 3. MEMBER MANAGEMENT & LAST OWNER PROTECTION TESTS
    # =========================================================================

    def test_owner_can_add_existing_user_as_member(self):
        url = reverse('organization-members', kwargs={'pk': self.org1.id})
        headers = self.get_jwt_header(self.user1)
        payload = {
            "email": "manager@retailone.test",
            "role": "MANAGER",
        }
        response = self.client.post(url, payload, format='json', **headers)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["role"], "MANAGER")
        self.assertEqual(response.data["user"]["email"], "manager@retailone.test")

    def test_add_nonexistent_user_rejected(self):
        url = reverse('organization-members', kwargs={'pk': self.org1.id})
        headers = self.get_jwt_header(self.user1)
        payload = {
            "email": "ghost@doesnotexist.test",
            "role": "STAFF",
        }
        response = self.client.post(url, payload, format='json', **headers)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    def test_cannot_demote_or_remove_last_active_owner(self):
        """
        Verify protection of the last active Owner:
        Cannot change role or remove membership of the sole owner.
        """
        url = reverse(
            'organization-member-detail',
            kwargs={'pk': self.org1.id, 'member_id': self.membership_u1_o1.id},
        )
        headers = self.get_jwt_header(self.user1)

        # Attempt to demote sole owner to MANAGER
        response = self.client.patch(url, {"role": "MANAGER"}, format='json', **headers)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("last active Owner", str(response.data))

        # Attempt to remove sole owner
        del_response = self.client.delete(url, **headers)
        self.assertEqual(del_response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("last active Owner", str(del_response.data))

    # =========================================================================
    # 4. CROSS-TENANT SECURITY & ISOLATION TESTS
    # =========================================================================

    def test_cross_tenant_access_forbidden(self):
        """
        Security verification:
        User 3 (not a member of Org 1) attempting to access Org 1 data
        must receive HTTP 403 Forbidden.
        """
        url = reverse('organization-detail', kwargs={'pk': self.org1.id})
        headers = self.get_jwt_header(self.user3)
        response = self.client.get(url, **headers)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_member_list_forbidden(self):
        """User 2 cannot list members of Org 1 (where User 2 is not a member)."""
        url = reverse('organization-members', kwargs={'pk': self.org1.id})
        headers = self.get_jwt_header(self.user2)
        response = self.client.get(url, **headers)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_header_tampering_rejected(self):
        """
        User 1 passing X-Organization-ID of Org 2 (where User 1 is not a member)
        must be rejected by server-side verification.
        """
        headers = self.get_jwt_header(self.user1)
        headers['HTTP_X_ORGANIZATION_ID'] = str(self.org2.id)

        url = reverse('organization-detail', kwargs={'pk': self.org2.id})
        response = self.client.get(url, **headers)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_suspended_member_access_forbidden(self):
        """Suspended member must be blocked server-side."""
        suspended_user = User.objects.create_user(
            email="suspended@retailone.test",
            password="StrongPassword123!",
        )
        OrganizationMembership.objects.create(
            organization=self.org1,
            user=suspended_user,
            role=OrganizationRole.STAFF,
            status=MembershipStatus.SUSPENDED,
        )

        headers = self.get_jwt_header(suspended_user)
        url = reverse('organization-detail', kwargs={'pk': self.org1.id})
        response = self.client.get(url, **headers)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_removed_member_access_forbidden(self):
        """Removed member must be blocked server-side."""
        removed_user = User.objects.create_user(
            email="removed@retailone.test",
            password="StrongPassword123!",
        )
        OrganizationMembership.objects.create(
            organization=self.org1,
            user=removed_user,
            role=OrganizationRole.STAFF,
            status=MembershipStatus.REMOVED,
        )

        headers = self.get_jwt_header(removed_user)
        url = reverse('organization-detail', kwargs={'pk': self.org1.id})
        response = self.client.get(url, **headers)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # =========================================================================
    # 5. PASSWORD HASHING, CHANGE, PROFILE & TOKEN AUDIT TESTS
    # =========================================================================

    def test_password_hashing_algorithm(self):
        """Verify PBKDF2 password hashing algorithm is used."""
        user = User.objects.create_user(
            email="hashing@retailone.test",
            password="HashedPassword123!",
        )
        self.assertTrue(user.password.startswith("pbkdf2_sha256$"))

    def test_user_profile_update_allowed_fields(self):
        """Profile update (PATCH /api/v1/auth/me/) updates first_name, last_name, phone_number."""
        headers = self.get_jwt_header(self.user1)
        url = reverse('auth-me')
        payload = {
            "first_name": "AliceUpdated",
            "last_name": "OwnerUpdated",
            "phone_number": "+919999888877",
        }
        response = self.client.patch(url, payload, format='json', **headers)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["first_name"], "AliceUpdated")
        self.assertEqual(response.data["last_name"], "OwnerUpdated")
        self.assertEqual(response.data["phone_number"], "+919999888877")

    def test_user_profile_update_protected_fields_rejected(self):
        """Modifying protected fields (email, id, is_superuser, is_staff) must be rejected."""
        headers = self.get_jwt_header(self.user1)
        url = reverse('auth-me')

        # Attempt to change email
        resp1 = self.client.patch(url, {"email": "hacked@retailone.test"}, format='json', **headers)
        self.assertEqual(resp1.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", resp1.data)

        # Attempt to elevate to superuser
        resp2 = self.client.patch(url, {"is_superuser": True}, format='json', **headers)
        self.assertEqual(resp2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("is_superuser", resp2.data)

    def test_password_change_flow(self):
        """Verify changing password via POST /api/v1/auth/password/change/."""
        headers = self.get_jwt_header(self.user1)
        url = reverse('auth-password-change')

        # Invalid old password
        bad_payload = {
            "old_password": "WrongOldPassword!",
            "new_password": "BrandNewPassword2026!",
            "new_password_confirm": "BrandNewPassword2026!",
        }
        resp_bad = self.client.post(url, bad_payload, format='json', **headers)
        self.assertEqual(resp_bad.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid password change
        good_payload = {
            "old_password": "StrongPassword123!",
            "new_password": "BrandNewPassword2026!",
            "new_password_confirm": "BrandNewPassword2026!",
        }
        resp_good = self.client.post(url, good_payload, format='json', **headers)
        self.assertEqual(resp_good.status_code, status.HTTP_200_OK)

        # Verify old password no longer works for login
        login_url = reverse('auth-login')
        old_login = self.client.post(login_url, {"email": self.user1.email, "password": "StrongPassword123!"}, format='json')
        self.assertEqual(old_login.status_code, status.HTTP_400_BAD_REQUEST)

        # Verify new password works for login
        new_login = self.client.post(login_url, {"email": self.user1.email, "password": "BrandNewPassword2026!"}, format='json')
        self.assertEqual(new_login.status_code, status.HTTP_200_OK)

    def test_token_rotation_and_blacklisting_on_logout(self):
        """Verify refresh rotation and token blacklisting on logout."""
        # 1. Login to obtain tokens
        login_resp = self.client.post(
            reverse('auth-login'),
            {"email": self.user2.email, "password": "StrongPassword123!"},
            format='json',
        )
        refresh_token = login_resp.data["refresh"]
        access_token = login_resp.data["access"]

        # Verify access token exp - iat is 15 minutes (900 seconds)
        from rest_framework_simplejwt.tokens import AccessToken
        token_obj = AccessToken(access_token)
        lifetime_seconds = token_obj['exp'] - token_obj['iat']
        self.assertEqual(lifetime_seconds, 900)  # 15 minutes

        # 2. Refresh token rotation
        refresh_resp = self.client.post(
            reverse('auth-refresh'),
            {"refresh": refresh_token},
            format='json',
        )
        self.assertEqual(refresh_resp.status_code, status.HTTP_200_OK)
        new_refresh = refresh_resp.data["refresh"]
        self.assertNotEqual(refresh_token, new_refresh)

        # 3. Logout with blacklisting
        headers = {'HTTP_AUTHORIZATION': f'Bearer {refresh_resp.data["access"]}'}
        logout_resp = self.client.post(
            reverse('auth-logout'),
            {"refresh": new_refresh},
            format='json',
            **headers,
        )
        self.assertEqual(logout_resp.status_code, status.HTTP_200_OK)

        # 4. Attempt to use blacklisted refresh token
        replay_resp = self.client.post(
            reverse('auth-refresh'),
            {"refresh": new_refresh},
            format='json',
        )
        self.assertEqual(replay_resp.status_code, status.HTTP_401_UNAUTHORIZED)

    # =========================================================================
    # 6. DETAILED ROLE HIERARCHY & PERMISSION BOUNDARY TESTS
    # =========================================================================

    def test_organization_update_permissions(self):
        """Only OWNER and ADMIN can update an organization."""
        # Add User 2 as ADMIN in Org 1
        OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.user2,
            role=OrganizationRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        # Add User 3 as MANAGER in Org 1
        OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.user3,
            role=OrganizationRole.MANAGER,
            status=MembershipStatus.ACTIVE,
        )

        url = reverse('organization-detail', kwargs={'pk': self.org1.id})

        # OWNER can update
        resp_owner = self.client.patch(url, {"name": "Org 1 Owner Renamed"}, format='json', **self.get_jwt_header(self.user1))
        self.assertEqual(resp_owner.status_code, status.HTTP_200_OK)

        # ADMIN can update
        resp_admin = self.client.patch(url, {"name": "Org 1 Admin Renamed"}, format='json', **self.get_jwt_header(self.user2))
        self.assertEqual(resp_admin.status_code, status.HTTP_200_OK)

        # MANAGER cannot update
        resp_manager = self.client.patch(url, {"name": "Org 1 Manager Renamed"}, format='json', **self.get_jwt_header(self.user3))
        self.assertEqual(resp_manager.status_code, status.HTTP_403_FORBIDDEN)

    def test_organization_delete_permissions_only_owner(self):
        """Only OWNER can deactivate/delete an organization. ADMIN cannot."""
        # Add User 2 as ADMIN in Org 1
        OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.user2,
            role=OrganizationRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )

        url = reverse('organization-detail', kwargs={'pk': self.org1.id})

        # ADMIN cannot delete
        resp_admin = self.client.delete(url, **self.get_jwt_header(self.user2))
        self.assertEqual(resp_admin.status_code, status.HTTP_403_FORBIDDEN)

        # OWNER can delete (soft deactivate)
        resp_owner = self.client.delete(url, **self.get_jwt_header(self.user1))
        self.assertEqual(resp_owner.status_code, status.HTTP_200_OK)
        self.org1.refresh_from_db()
        self.assertFalse(self.org1.is_active)

    def test_unauthorized_member_management(self):
        """MANAGER and STAFF cannot add members or modify membership roles."""
        OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.user3,
            role=OrganizationRole.STAFF,
            status=MembershipStatus.ACTIVE,
        )

        url = reverse('organization-members', kwargs={'pk': self.org1.id})
        payload = {"email": "manager@retailone.test", "role": "STAFF"}

        resp = self.client.post(url, payload, format='json', **self.get_jwt_header(self.user3))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_self_promotion_to_owner_rejected(self):
        """ADMIN cannot promote themselves or anyone else to OWNER."""
        admin_membership = OrganizationMembership.objects.create(
            organization=self.org1,
            user=self.user2,
            role=OrganizationRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )

        url = reverse(
            'organization-member-detail',
            kwargs={'pk': self.org1.id, 'member_id': admin_membership.id},
        )
        resp = self.client.patch(url, {"role": "OWNER"}, format='json', **self.get_jwt_header(self.user2))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Only Organization Owners", str(resp.data))
