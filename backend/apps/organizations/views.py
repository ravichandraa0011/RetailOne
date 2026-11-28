from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Organization, OrganizationMembership, OrganizationRole, MembershipStatus
from .permissions import IsOrganizationMember, IsOrganizationAdmin, IsOrganizationOwner, get_active_membership
from .serializers import (
    OrganizationSerializer,
    OrganizationMembershipSerializer,
    AddMemberSerializer,
    UpdateMemberSerializer,
)


class OrganizationListCreateView(APIView):
    """
    List user's active organizations or create a new organization.
    GET /api/v1/organizations/
    POST /api/v1/organizations/
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        memberships = OrganizationMembership.objects.filter(
            user=request.user,
            status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        ).select_related('organization')

        orgs = [m.organization for m in memberships]
        serializer = OrganizationSerializer(orgs, many=True, context={'request': request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = OrganizationSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            org = serializer.save()
            # Assign creator as Organization OWNER
            OrganizationMembership.objects.create(
                organization=org,
                user=request.user,
                role=OrganizationRole.OWNER,
                status=MembershipStatus.ACTIVE,
            )

        return Response(
            OrganizationSerializer(org, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class OrganizationDetailView(APIView):
    """
    Retrieve, update or deactivate an organization.
    GET /api/v1/organizations/{id}/
    PATCH /api/v1/organizations/{id}/
    DELETE /api/v1/organizations/{id}/
    """
    def get_permissions(self):
        if self.request.method == 'GET':
            return [IsAuthenticated(), IsOrganizationMember()]
        elif self.request.method in ['PATCH', 'PUT']:
            return [IsAuthenticated(), IsOrganizationAdmin()]
        elif self.request.method == 'DELETE':
            return [IsAuthenticated(), IsOrganizationOwner()]
        return [IsAuthenticated()]

    def get_object(self, pk):
        return get_object_or_404(Organization, pk=pk)

    def get(self, request, pk):
        org = self.get_object(pk)
        return Response(
            OrganizationSerializer(org, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )

    def patch(self, request, pk):
        org = self.get_object(pk)
        serializer = OrganizationSerializer(org, data=request.data, partial=True, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        with transaction.atomic():
            org = get_object_or_404(Organization.objects.select_for_update(), pk=pk)
            caller_membership = OrganizationMembership.objects.select_for_update().filter(
                organization=org,
                user=request.user,
                status=MembershipStatus.ACTIVE,
                role=OrganizationRole.OWNER,
            ).first()
            if caller_membership is None or not org.is_active:
                raise PermissionDenied("Active Organization Owner permissions required.")
            # Soft-deactivate organization
            org.is_active = False
            org.save(update_fields=['is_active'])
        return Response(
            {"message": "Organization deactivated successfully."},
            status=status.HTTP_200_OK,
        )


class OrganizationMemberListCreateView(APIView):
    """
    List organization members or add an existing user.
    GET /api/v1/organizations/{id}/members/
    POST /api/v1/organizations/{id}/members/
    """
    def get_permissions(self):
        if self.request.method == 'GET':
            return [IsAuthenticated(), IsOrganizationMember()]
        return [IsAuthenticated(), IsOrganizationAdmin()]

    def get_organization(self, pk):
        return get_object_or_404(Organization, pk=pk)

    def get(self, request, pk):
        org = self.get_organization(pk)
        members = OrganizationMembership.objects.filter(organization=org)
        if request.membership.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
            members = members.exclude(status=MembershipStatus.REMOVED)
        else:
            members = members.filter(status=MembershipStatus.ACTIVE)
        members = members.select_related('user')
        serializer = OrganizationMembershipSerializer(members, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request, pk):
        with transaction.atomic():
            org = get_object_or_404(Organization.objects.select_for_update(), pk=pk)
            locked_memberships = list(
                OrganizationMembership.objects.select_for_update()
                .filter(organization=org)
                .order_by("id")
            )
            caller_membership = next(
                (
                    m
                    for m in locked_memberships
                    if m.user_id == request.user.id
                    and m.status == MembershipStatus.ACTIVE
                    and m.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]
                ),
                None,
            )
            if caller_membership is None or not org.is_active:
                raise PermissionDenied("Active Organization Owner or Admin permissions required.")
            serializer = AddMemberSerializer(
                data=request.data,
                context={
                    'organization': org,
                    'caller_membership': caller_membership,
                },
            )
            serializer.is_valid(raise_exception=True)
            membership = serializer.save()
            return Response(
                OrganizationMembershipSerializer(membership).data,
                status=status.HTTP_201_CREATED,
            )


class OrganizationMemberDetailView(APIView):
    """
    Update member role/status or remove a member.
    PATCH /api/v1/organizations/{id}/members/{member_id}/
    DELETE /api/v1/organizations/{id}/members/{member_id}/
    """
    permission_classes = [IsAuthenticated, IsOrganizationAdmin]

    def _lock_org_and_caller(self, org_pk, user):
        org = get_object_or_404(Organization.objects.select_for_update(), pk=org_pk)
        locked_memberships = list(
            OrganizationMembership.objects.select_for_update()
            .select_related('organization', 'user')
            .filter(organization=org)
            .order_by("id")
        )
        caller_membership = next(
            (
                m
                for m in locked_memberships
                if m.user_id == user.id
                and m.status == MembershipStatus.ACTIVE
                and m.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]
            ),
            None,
        )
        if caller_membership is None or not org.is_active:
            raise PermissionDenied("Active Organization Owner or Admin permissions required.")
        return org, locked_memberships, caller_membership

    def patch(self, request, pk, member_id):
        from apps.shops.services import validate_org_member_deactivation_locked

        with transaction.atomic():
            org, locked_memberships, caller_membership = self._lock_org_and_caller(pk, request.user)
            membership = next((m for m in locked_memberships if str(m.id) == str(member_id)), None)
            if membership is None:
                from django.http import Http404
                raise Http404("Organization membership not found.")
            serializer = UpdateMemberSerializer(
                membership,
                data=request.data,
                partial=True,
                context={'caller_membership': caller_membership},
            )
            serializer.is_valid(raise_exception=True)
            new_status = serializer.validated_data.get('status', membership.status)
            if membership.status == MembershipStatus.ACTIVE and new_status != MembershipStatus.ACTIVE:
                validate_org_member_deactivation_locked(org, membership)
            updated = serializer.save()
            return Response(
                OrganizationMembershipSerializer(updated).data,
                status=status.HTTP_200_OK,
            )

    def delete(self, request, pk, member_id):
        from apps.shops.services import validate_org_member_deactivation_locked

        with transaction.atomic():
            org, locked_memberships, caller_membership = self._lock_org_and_caller(pk, request.user)
            membership = next((m for m in locked_memberships if str(m.id) == str(member_id)), None)
            if membership is None:
                from django.http import Http404
                raise Http404("Organization membership not found.")

            if membership.role == OrganizationRole.OWNER and caller_membership.role != OrganizationRole.OWNER:
                raise PermissionDenied("Only Organization Owners can remove another Owner's membership.")

            # Protect last active owner from removal
            if membership.role == OrganizationRole.OWNER and membership.status == MembershipStatus.ACTIVE:
                active_owners_count = sum(
                    1
                    for m in locked_memberships
                    if m.pk != membership.pk
                    and m.role == OrganizationRole.OWNER
                    and m.status == MembershipStatus.ACTIVE
                )

                if active_owners_count == 0:
                    raise ValidationError("Cannot remove the last active Owner of the organization.")

            if membership.status == MembershipStatus.ACTIVE:
                validate_org_member_deactivation_locked(org, membership)

            # Soft-remove
            membership.status = MembershipStatus.REMOVED
            membership.save(update_fields=['status'])
            return Response(
                {"message": "Member removed from organization successfully."},
                status=status.HTTP_200_OK,
            )
