from concurrent.futures import ThreadPoolExecutor
import uuid
from datetime import timedelta
from django.conf import settings
from django.db import connections
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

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
        self.assertNotIn("refresh", response.data)
        self.assertIn("csrf_token", response.data)
        self.assertIn("user", response.data)

        refresh_cookie = response.cookies.get(settings.AUTH_REFRESH_COOKIE_NAME)
        self.assertIsNotNone(refresh_cookie)
        self.assertTrue(refresh_cookie.value)
        self.assertTrue(refresh_cookie["httponly"])
        self.assertEqual(refresh_cookie["path"], settings.AUTH_REFRESH_COOKIE_PATH)
        self.assertEqual(refresh_cookie["samesite"], settings.AUTH_REFRESH_COOKIE_SAMESITE)
        self.assertEqual(int(refresh_cookie["max-age"]), 7 * 24 * 60 * 60)
        self.assertEqual(bool(refresh_cookie["secure"]), bool(settings.AUTH_REFRESH_COOKIE_SECURE))

        csrf_cookie = response.cookies.get(settings.CSRF_COOKIE_NAME)
        self.assertIsNotNone(csrf_cookie)
        self.assertTrue(csrf_cookie.value)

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
        """Verify HttpOnly cookie refresh rotation, CSRF enforcement, and blacklisting on logout."""
        csrf_client = APIClient(enforce_csrf_checks=True)
        trusted_origin = "http://localhost:5173"

        # 1. Login to obtain in-memory access token, CSRF token, and HttpOnly refresh cookie
        login_resp = csrf_client.post(
            reverse('auth-login'),
            {"email": self.user2.email, "password": "StrongPassword123!"},
            format='json',
            HTTP_ORIGIN=trusted_origin,
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK)
        self.assertNotIn("refresh", login_resp.data)
        access_token = login_resp.data["access"]
        csrf_token = login_resp.data["csrf_token"]
        initial_refresh = login_resp.cookies[settings.AUTH_REFRESH_COOKIE_NAME].value

        # Verify access token exp - iat is 15 minutes (900 seconds)
        token_obj = AccessToken(access_token)
        lifetime_seconds = token_obj['exp'] - token_obj['iat']
        self.assertEqual(lifetime_seconds, 900)

        # 2. Refresh token rotation via HttpOnly cookie + CSRF header
        refresh_resp = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(refresh_resp.status_code, status.HTTP_200_OK)
        self.assertIn("access", refresh_resp.data)
        self.assertNotIn("refresh", refresh_resp.data)
        rotated_refresh = refresh_resp.cookies[settings.AUTH_REFRESH_COOKIE_NAME].value
        self.assertNotEqual(initial_refresh, rotated_refresh)
        self.assertTrue(refresh_resp.cookies[settings.AUTH_REFRESH_COOKIE_NAME]["httponly"])
        self.assertEqual(refresh_resp.cookies[settings.AUTH_REFRESH_COOKIE_NAME]["path"], settings.AUTH_REFRESH_COOKIE_PATH)

        # Old pre-rotation token is blacklisted and rejected even if replayed in cookie
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = initial_refresh
        old_replay_resp = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(old_replay_resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # Restore rotated cookie and perform CSRF-validated logout
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = rotated_refresh
        headers = {
            'HTTP_AUTHORIZATION': f'Bearer {refresh_resp.data["access"]}',
            'HTTP_ORIGIN': trusted_origin,
            'HTTP_X_CSRFTOKEN': csrf_token,
        }
        logout_resp = csrf_client.post(reverse('auth-logout'), {}, format='json', **headers)
        self.assertEqual(logout_resp.status_code, status.HTTP_200_OK)
        cleared_cookie = logout_resp.cookies.get(settings.AUTH_REFRESH_COOKIE_NAME)
        self.assertIsNotNone(cleared_cookie)
        self.assertEqual(cleared_cookie.value, '')
        self.assertEqual(int(cleared_cookie["max-age"]), 0)
        self.assertTrue(cleared_cookie["httponly"])
        self.assertEqual(cleared_cookie["path"], settings.AUTH_REFRESH_COOKIE_PATH)

        # 4. Attempt to replay the blacklisted refresh token after logout
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = rotated_refresh
        replay_resp = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(replay_resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_cookie_refresh_rejects_missing_body_only_invalid_expired_and_inactive(self):
        """Verify /auth/refresh/ enforces cookie presence, validity, expiry, and active user status."""
        csrf_client = APIClient(enforce_csrf_checks=True)
        trusted_origin = "http://localhost:5173"

        csrf_resp = csrf_client.get(reverse('auth-csrf'), HTTP_ORIGIN=trusted_origin)
        self.assertEqual(csrf_resp.status_code, status.HTTP_200_OK)
        csrf_token = csrf_resp.data["csrf_token"]
        self.assertIn(settings.CSRF_COOKIE_NAME, csrf_resp.cookies)

        # 1. Missing refresh cookie -> 401
        missing_resp = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(missing_resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # 2. Body-supplied refresh token WITHOUT HttpOnly cookie MUST be rejected (401)
        direct_token = str(RefreshToken.for_user(self.user1))
        body_only_resp = csrf_client.post(
            reverse('auth-refresh'),
            {"refresh": direct_token},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(body_only_resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # 3. Malformed cookie -> 401 and cookie cleared
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = "not-a-valid-jwt"
        invalid_resp = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(invalid_resp.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(int(invalid_resp.cookies[settings.AUTH_REFRESH_COOKIE_NAME]["max-age"]), 0)

        # 4. Expired refresh token -> 401 and cookie cleared
        expired_token = RefreshToken.for_user(self.user1)
        expired_token.set_exp(lifetime=timedelta(seconds=-10))
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = str(expired_token)
        expired_resp = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(expired_resp.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(int(expired_resp.cookies[settings.AUTH_REFRESH_COOKIE_NAME]["max-age"]), 0)

        # 5. Deactivated user refresh token -> 401
        inactive_user = User.objects.create_user(
            email="inactive_refresh@retailone.test",
            password="StrongPassword123!",
            is_active=True,
        )
        inactive_refresh = str(RefreshToken.for_user(inactive_user))
        inactive_user.is_active = False
        inactive_user.save(update_fields=["is_active"])
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = inactive_refresh
        inactive_resp = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(inactive_resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_csrf_protection_enforced_on_refresh_and_logout(self):
        """Verify missing/invalid CSRF tokens and untrusted origins are rejected (403) without clearing valid cookies."""
        csrf_client = APIClient(enforce_csrf_checks=True)
        trusted_origin = "http://localhost:5173"

        login_resp = csrf_client.post(
            reverse('auth-login'),
            {"email": self.user1.email, "password": "StrongPassword123!"},
            format='json',
            HTTP_ORIGIN=trusted_origin,
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK)
        access_token = login_resp.data["access"]
        csrf_token = login_resp.data["csrf_token"]
        refresh_val = login_resp.cookies[settings.AUTH_REFRESH_COOKIE_NAME].value

        # Refresh without X-CSRFToken header -> 403 and cookie NOT cleared
        no_csrf_refresh = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
        )
        self.assertEqual(no_csrf_refresh.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn(settings.AUTH_REFRESH_COOKIE_NAME, no_csrf_refresh.cookies)

        # Refresh with wrong X-CSRFToken header -> 403
        bad_csrf_refresh = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN="tampered-csrf-token",
        )
        self.assertEqual(bad_csrf_refresh.status_code, status.HTTP_403_FORBIDDEN)

        # Refresh from untrusted Origin -> 403
        bad_origin_refresh = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN="https://evil.example",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(bad_origin_refresh.status_code, status.HTTP_403_FORBIDDEN)

        # Authenticated logout without X-CSRFToken -> 403 and refresh token stays intact
        auth_headers = {
            'HTTP_AUTHORIZATION': f'Bearer {access_token}',
            'HTTP_ORIGIN': trusted_origin,
        }
        no_csrf_logout = csrf_client.post(reverse('auth-logout'), {}, format='json', **auth_headers)
        self.assertEqual(no_csrf_logout.status_code, status.HTTP_403_FORBIDDEN)

        # Authenticated logout from untrusted Origin -> 403
        bad_origin_logout = csrf_client.post(
            reverse('auth-logout'),
            {},
            format='json',
            HTTP_AUTHORIZATION=f'Bearer {access_token}',
            HTTP_ORIGIN="https://evil.example",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(bad_origin_logout.status_code, status.HTTP_403_FORBIDDEN)

        # Original refresh token was never invalidated by failed CSRF attacks and still refreshes cleanly
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = refresh_val
        ok_refresh = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(ok_refresh.status_code, status.HTTP_200_OK)

    def test_logout_rejects_unauthenticated_missing_invalid_and_cross_user_cookie(self):
        """Verify logout enforces Bearer authentication, valid refresh cookie, and token ownership."""
        csrf_client = APIClient(enforce_csrf_checks=True)
        trusted_origin = "http://localhost:5173"

        # 1. Unauthenticated logout -> 401
        unauth_resp = csrf_client.post(reverse('auth-logout'), {}, format='json', HTTP_ORIGIN=trusted_origin)
        self.assertEqual(unauth_resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # Login User 1
        login_u1 = csrf_client.post(
            reverse('auth-login'),
            {"email": self.user1.email, "password": "StrongPassword123!"},
            format='json',
            HTTP_ORIGIN=trusted_origin,
        )
        u1_access = login_u1.data["access"]
        u1_csrf = login_u1.data["csrf_token"]
        u1_headers = {
            'HTTP_AUTHORIZATION': f'Bearer {u1_access}',
            'HTTP_ORIGIN': trusted_origin,
            'HTTP_X_CSRFTOKEN': u1_csrf,
        }

        # 2. Missing cookie on logout -> 400
        del csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME]
        missing_logout = csrf_client.post(reverse('auth-logout'), {}, format='json', **u1_headers)
        self.assertEqual(missing_logout.status_code, status.HTTP_400_BAD_REQUEST)

        # 3. Malformed cookie on logout -> 400
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = "corrupt-token"
        invalid_logout = csrf_client.post(reverse('auth-logout'), {}, format='json', **u1_headers)
        self.assertEqual(invalid_logout.status_code, status.HTTP_400_BAD_REQUEST)

        # 4. User 1 attempting logout with User 2's refresh cookie -> 400, User 2 token stays usable
        u2_refresh = str(RefreshToken.for_user(self.user2))
        csrf_client.cookies[settings.AUTH_REFRESH_COOKIE_NAME] = u2_refresh
        cross_logout = csrf_client.post(reverse('auth-logout'), {}, format='json', **u1_headers)
        self.assertEqual(cross_logout.status_code, status.HTTP_400_BAD_REQUEST)

        u2_check = csrf_client.post(
            reverse('auth-refresh'),
            {},
            format='json',
            HTTP_ORIGIN=trusted_origin,
            HTTP_X_CSRFTOKEN=u1_csrf,
        )
        self.assertEqual(u2_check.status_code, status.HTTP_200_OK)

    def test_cors_credentials_and_production_secure_cookie_flags(self):
        """Verify credentialed CORS allows only configured origins and production cookie flags propagate."""
        allowed_resp = self.client.post(
            reverse('auth-login'),
            {"email": self.user1.email, "password": "StrongPassword123!"},
            format='json',
            HTTP_ORIGIN="http://localhost:5173",
        )
        self.assertEqual(allowed_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(allowed_resp.headers.get("Access-Control-Allow-Origin"), "http://localhost:5173")
        self.assertEqual(allowed_resp.headers.get("Access-Control-Allow-Credentials"), "true")

        disallowed_resp = self.client.post(
            reverse('auth-login'),
            {"email": self.user1.email, "password": "StrongPassword123!"},
            format='json',
            HTTP_ORIGIN="https://evil.example",
        )
        self.assertEqual(disallowed_resp.status_code, status.HTTP_200_OK)
        self.assertNotIn("Access-Control-Allow-Origin", disallowed_resp.headers)

        with override_settings(
            AUTH_REFRESH_COOKIE_SECURE=True,
            CSRF_COOKIE_SECURE=True,
            AUTH_REFRESH_COOKIE_SAMESITE="Strict",
        ):
            secure_login = self.client.post(
                reverse('auth-login'),
                {"email": self.user1.email, "password": "StrongPassword123!"},
                format='json',
            )
            self.assertEqual(secure_login.status_code, status.HTTP_200_OK)
            cookie = secure_login.cookies[settings.AUTH_REFRESH_COOKIE_NAME]
            self.assertTrue(cookie["httponly"])
            self.assertTrue(cookie["secure"])
            self.assertEqual(cookie["samesite"], "Strict")
            self.assertEqual(cookie["path"], settings.AUTH_REFRESH_COOKIE_PATH)
            self.assertTrue(secure_login.cookies[settings.CSRF_COOKIE_NAME]["secure"])

            secure_logout = self.client.post(
                reverse('auth-logout'),
                {},
                format='json',
                HTTP_AUTHORIZATION=f'Bearer {secure_login.data["access"]}',
            )
            self.assertEqual(secure_logout.status_code, status.HTTP_200_OK)
            cleared = secure_logout.cookies[settings.AUTH_REFRESH_COOKIE_NAME]
            self.assertTrue(cleared["httponly"])
            self.assertTrue(cleared["secure"])
            self.assertEqual(cleared["samesite"], "Strict")
            self.assertEqual(int(cleared["max-age"]), 0)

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


class PhaseAOrganizationSecurityAndConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.owner1 = User.objects.create_user(email="p3a_owner1@r1.test", password="StrongPassword123!")
        self.owner2 = User.objects.create_user(email="p3a_owner2@r1.test", password="StrongPassword123!")
        self.admin = User.objects.create_user(email="p3a_admin@r1.test", password="StrongPassword123!")
        self.staff = User.objects.create_user(email="p3a_staff@r1.test", password="StrongPassword123!")
        self.susp_user = User.objects.create_user(email="p3a_susp@r1.test", password="StrongPassword123!")

        self.org = Organization.objects.create(name="P3A Org")
        self.other_org = Organization.objects.create(name="P3A Other Org")
        self.m_o1 = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner1, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.m_o2 = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner2, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        OrganizationMembership.objects.create(
            organization=self.other_org, user=self.owner1, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
        )
        self.m_adm = OrganizationMembership.objects.create(
            organization=self.org, user=self.admin, role=OrganizationRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        OrganizationMembership.objects.create(
            organization=self.org, user=self.staff, role=OrganizationRole.STAFF, status=MembershipStatus.ACTIVE
        )
        OrganizationMembership.objects.create(
            organization=self.org, user=self.susp_user, role=OrganizationRole.STAFF, status=MembershipStatus.SUSPENDED
        )

    def _auth_header(self, user):
        refresh = RefreshToken.for_user(user)
        return {"HTTP_AUTHORIZATION": f"Bearer {refresh.access_token}"}

    def test_header_mismatch_admin_delete_owner_staff_visibility_and_cookie_clearing(self):
        client = APIClient()

        # 1. X-Organization-ID header mismatch against URL pk -> 403
        res_hdr = client.get(
            reverse("organization-detail", kwargs={"pk": self.org.id}),
            HTTP_X_ORGANIZATION_ID=str(self.other_org.id),
            **self._auth_header(self.owner1),
        )
        self.assertEqual(res_hdr.status_code, status.HTTP_403_FORBIDDEN)

        # 2. ADMIN cannot remove an OWNER (403)
        res_del_owner = client.delete(
            reverse("organization-member-detail", kwargs={"pk": self.org.id, "member_id": self.m_o1.id}),
            **self._auth_header(self.admin),
        )
        self.assertEqual(res_del_owner.status_code, status.HTTP_403_FORBIDDEN)
        self.m_o1.refresh_from_db()
        self.assertEqual(self.m_o1.status, MembershipStatus.ACTIVE)

        # 3. STAFF sees only ACTIVE members (SUSPENDED hidden)
        res_staff_list = client.get(
            reverse("organization-members", kwargs={"pk": self.org.id}),
            **self._auth_header(self.staff),
        )
        self.assertEqual(res_staff_list.status_code, status.HTTP_200_OK)
        emails = {m["user"]["email"] for m in res_staff_list.data}
        self.assertIn("p3a_owner1@r1.test", emails)
        self.assertNotIn("p3a_susp@r1.test", emails)

        # 4. Login -> password change clears refresh cookie -> refresh fails; inactive user refresh clears cookie
        login_res = client.post(
            reverse("auth-login"),
            {"email": "p3a_staff@r1.test", "password": "StrongPassword123!"},
            format="json",
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        access_tok = login_res.data["access"]
        pw_res = client.post(
            reverse("auth-password-change"),
            {
                "old_password": "StrongPassword123!",
                "new_password": "NewStrongPassword456!",
                "new_password_confirm": "NewStrongPassword456!",
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {access_tok}",
        )
        self.assertEqual(pw_res.status_code, status.HTTP_200_OK)
        cleared = pw_res.cookies.get(settings.AUTH_REFRESH_COOKIE_NAME)
        self.assertIsNotNone(cleared)
        self.assertEqual(cleared.value, "")

        # Log back in with admin -> deactivate admin -> /auth/refresh/ rejects & clears cookie
        adm_login = client.post(
            reverse("auth-login"),
            {"email": "p3a_admin@r1.test", "password": "StrongPassword123!"},
            format="json",
        )
        self.assertEqual(adm_login.status_code, status.HTTP_200_OK)
        self.admin.is_active = False
        self.admin.save(update_fields=["is_active"])
        ref_res = client.post(reverse("auth-refresh"), {}, format="json")
        self.assertEqual(ref_res.status_code, status.HTTP_401_UNAUTHORIZED)
        cleared_ref = ref_res.cookies.get(settings.AUTH_REFRESH_COOKIE_NAME)
        self.assertIsNotNone(cleared_ref)
        self.assertEqual(cleared_ref.value, "")

    def test_concurrent_last_owner_demotion_preserves_at_least_one_owner(self):
        import threading

        barrier = threading.Barrier(2)

        def _demote(target_mem_id, actor):
            connections.close_all()
            try:
                barrier.wait(timeout=5)
                c = APIClient()
                refresh = RefreshToken.for_user(actor)
                resp = c.patch(
                    reverse("organization-member-detail", kwargs={"pk": self.org.id, "member_id": target_mem_id}),
                    {"role": OrganizationRole.ADMIN},
                    format="json",
                    HTTP_AUTHORIZATION=f"Bearer {refresh.access_token}",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_demote, self.m_o1.id, self.owner2)
            f2 = pool.submit(_demote, self.m_o2.id, self.owner1)
            codes = sorted([f1.result(), f2.result()])

        self.assertEqual(codes, [status.HTTP_200_OK, status.HTTP_400_BAD_REQUEST])
        self.assertEqual(
            OrganizationMembership.objects.filter(
                organization=self.org, role=OrganizationRole.OWNER, status=MembershipStatus.ACTIVE
            ).count(),
            1,
        )
