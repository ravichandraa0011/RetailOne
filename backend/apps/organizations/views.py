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
        org = self.get_object(pk)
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
        members = OrganizationMembership.objects.filter(
            organization=org
        ).exclude(status=MembershipStatus.REMOVED).select_related('user')
        serializer = OrganizationMembershipSerializer(members, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request, pk):
        with transaction.atomic():
            org = Organization.objects.select_for_update().get(pk=pk)
            list(
                OrganizationMembership.objects.select_for_update()
                .filter(organization=org)
                .order_by("id")
            )
            serializer = AddMemberSerializer(
                data=request.data,
                context={
                    'organization': org,
                    'caller_membership': request.membership,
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

    def get_membership(self, org_pk, member_pk):
        return get_object_or_404(
            OrganizationMembership.objects.select_for_update().select_related('organization', 'user'),
            pk=member_pk,
            organization_id=org_pk,
        )

    def patch(self, request, pk, member_id):
        from apps.shops.services import validate_org_member_deactivation_locked

        with transaction.atomic():
            org = Organization.objects.select_for_update().get(pk=pk)
            membership = self.get_membership(pk, member_id)
            serializer = UpdateMemberSerializer(
                membership,
                data=request.data,
                partial=True,
                context={'caller_membership': request.membership},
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
            org = Organization.objects.select_for_update().get(pk=pk)
            membership = self.get_membership(pk, member_id)

            # Protect last active owner from removal
            if membership.role == OrganizationRole.OWNER and membership.status == MembershipStatus.ACTIVE:
                active_owners_count = OrganizationMembership.objects.filter(
                    organization=membership.organization,
                    role=OrganizationRole.OWNER,
                    status=MembershipStatus.ACTIVE,
                ).exclude(pk=membership.pk).count()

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
