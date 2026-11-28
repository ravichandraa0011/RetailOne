from rest_framework import serializers
from django.contrib.auth import get_user_model
from .models import Organization, OrganizationMembership, OrganizationRole, MembershipStatus

User = get_user_model()


class OrganizationSerializer(serializers.ModelSerializer):
    """
    Serializer for viewing and creating organizations.
    """
    my_role = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = [
            'id',
            'name',
            'slug',
            'legal_name',
            'tax_identifier',
            'is_active',
            'my_role',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'slug', 'is_active', 'my_role', 'created_at', 'updated_at']

    def get_my_role(self, obj):
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            membership = OrganizationMembership.objects.filter(
                organization=obj,
                user=request.user,
                status=MembershipStatus.ACTIVE,
            ).first()
            return membership.role if membership else None
        return None


class MemberUserSerializer(serializers.ModelSerializer):
    """
    Public user details embedded in membership responses.
    """
    class Meta:
        model = User
        fields = ['id', 'email', 'first_name', 'last_name', 'phone_number']
        read_only_fields = fields


class OrganizationMembershipSerializer(serializers.ModelSerializer):
    """
    Serializer for viewing membership details.
    """
    user = MemberUserSerializer(read_only=True)

    class Meta:
        model = OrganizationMembership
        fields = [
            'id',
            'user',
            'role',
            'status',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'user', 'created_at', 'updated_at']


class AddMemberSerializer(serializers.Serializer):
    """
    Serializer for adding an existing user to an organization.
    Note: Secure email invitation token workflows are deferred until email service integration.
    """
    email = serializers.EmailField(required=True)
    role = serializers.ChoiceField(choices=OrganizationRole.choices, default=OrganizationRole.STAFF)

    def validate_email(self, value):
        normalized = value.strip().lower()
        try:
            user = User.objects.get(email__iexact=normalized)
            self.context['target_user'] = user
        except User.DoesNotExist:
            raise serializers.ValidationError(
                "No registered user found with this email. Users must be registered before being added."
            )
        return normalized

    def validate(self, attrs):
        organization = self.context['organization']
        target_user = self.context['target_user']
        caller_membership = self.context['caller_membership']
        requested_role = attrs.get('role', OrganizationRole.STAFF)

        # Check if already a non-removed member
        existing = OrganizationMembership.objects.filter(
            organization=organization,
            user=target_user,
        ).first()
        if existing and existing.status != MembershipStatus.REMOVED:
            raise serializers.ValidationError({"email": "This user is already a member of this organization."})

        # Role escalation guard: Only OWNER can assign OWNER or ADMIN roles
        if requested_role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] and caller_membership.role != OrganizationRole.OWNER:
            raise serializers.ValidationError({"role": "Only Organization Owners can assign Owner or Admin roles."})

        attrs['existing_removed_membership'] = existing
        return attrs

    def create(self, validated_data):
        organization = self.context['organization']
        target_user = self.context['target_user']
        role = validated_data.get('role', OrganizationRole.STAFF)
        existing = validated_data.get('existing_removed_membership')

        if existing:
            # Reactivate removed OrganizationMembership without reviving old Shop/Branch memberships
            existing.role = role
            existing.status = MembershipStatus.ACTIVE
            existing.save(update_fields=['role', 'status', 'updated_at'])
            return existing

        return OrganizationMembership.objects.create(
            organization=organization,
            user=target_user,
            role=role,
            status=MembershipStatus.ACTIVE,
        )


class UpdateMemberSerializer(serializers.ModelSerializer):
    """
    Serializer for updating member role or status.
    Guarantees the last active Owner of an organization cannot be demoted, suspended, or removed.
    """
    class Meta:
        model = OrganizationMembership
        fields = ['role', 'status']

    def validate(self, attrs):
        instance = self.instance
        caller_membership = self.context['caller_membership']
        new_role = attrs.get('role', instance.role)
        new_status = attrs.get('status', instance.status)

        # Prevent unauthorized role escalation
        if new_role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] and caller_membership.role != OrganizationRole.OWNER:
            raise serializers.ValidationError({"role": "Only Organization Owners can promote members to Owner or Admin."})

        # Non-owners cannot modify an Owner
        if instance.role == OrganizationRole.OWNER and caller_membership.role != OrganizationRole.OWNER:
            raise serializers.ValidationError("Only Organization Owners can modify another Owner's membership.")

        # Protect the last active Owner!
        if instance.role == OrganizationRole.OWNER and instance.status == MembershipStatus.ACTIVE:
            if new_role != OrganizationRole.OWNER or new_status != MembershipStatus.ACTIVE:
                active_owners_count = OrganizationMembership.objects.filter(
                    organization=instance.organization,
                    role=OrganizationRole.OWNER,
                    status=MembershipStatus.ACTIVE,
                ).exclude(pk=instance.pk).count()

                if active_owners_count == 0:
                    raise serializers.ValidationError(
                        "Cannot demote, suspend, or remove the last active Owner of an organization."
                    )

        return attrs
