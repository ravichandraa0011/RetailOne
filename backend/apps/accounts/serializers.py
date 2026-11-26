from rest_framework import serializers
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings as simplejwt_settings
from rest_framework_simplejwt.tokens import RefreshToken
from .models import User


class UserRegisterSerializer(serializers.ModelSerializer):
    """
    Serializer for new user account registration.
    Validates email uniqueness and enforces strong Django password validation.
    """
    password = serializers.CharField(
        write_only=True,
        required=True,
        style={'input_type': 'password'},
    )
    password_confirm = serializers.CharField(
        write_only=True,
        required=True,
        style={'input_type': 'password'},
    )

    class Meta:
        model = User
        fields = [
            'id',
            'email',
            'first_name',
            'last_name',
            'phone_number',
            'password',
            'password_confirm',
        ]
        read_only_fields = ['id']

    def validate_email(self, value):
        normalized = value.strip().lower()
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError("A user with this email address already exists.")
        return normalized

    def validate(self, attrs):
        if attrs['password'] != attrs['password_confirm']:
            raise serializers.ValidationError({"password_confirm": "Password fields do not match."})

        # Run Django password validators
        user = User(email=attrs['email'])
        validate_password(attrs['password'], user=user)
        return attrs

    def create(self, validated_data):
        validated_data.pop('password_confirm')
        password = validated_data.pop('password')
        return User.objects.create_user(password=password, **validated_data)


class UserLoginSerializer(serializers.Serializer):
    """
    Serializer for authenticating users via email and password.
    Returns JWT access and refresh tokens.
    """
    email = serializers.EmailField(required=True)
    password = serializers.CharField(required=True, write_only=True, style={'input_type': 'password'})

    def validate(self, attrs):
        email = attrs.get('email', '').strip().lower()
        password = attrs.get('password', '')

        user = authenticate(email=email, password=password)
        if not user:
            # Fallback direct lookup in case standard backend doesn't normalize
            try:
                candidate = User.objects.get(email__iexact=email)
                if candidate.check_password(password):
                    user = candidate
            except User.DoesNotExist:
                user = None

        if not user:
            raise serializers.ValidationError("Invalid email address or password.")

        if not user.is_active:
            raise serializers.ValidationError("This account has been deactivated.")

        # Generate JWT tokens
        refresh = RefreshToken.for_user(user)

        return {
            'user': user,
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        }


class UserMembershipSummarySerializer(serializers.Serializer):
    """
    Summarized organization membership details for the current user.
    """
    organization_id = serializers.UUIDField(source='organization.id')
    organization_name = serializers.CharField(source='organization.name')
    organization_slug = serializers.CharField(source='organization.slug')
    role = serializers.CharField()
    status = serializers.CharField()


class UserDetailSerializer(serializers.ModelSerializer):
    """
    Detailed user profile serializer including active organization memberships
    and authoritative server-derived platform operator status.
    """
    memberships = serializers.SerializerMethodField()
    is_platform_operator = serializers.SerializerMethodField()
    platform_role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'email',
            'first_name',
            'last_name',
            'phone_number',
            'is_active',
            'date_joined',
            'memberships',
            'is_platform_operator',
            'platform_role',
        ]
        read_only_fields = fields

    def _get_platform_status(self, obj):
        if not hasattr(obj, '_cached_platform_status'):
            from apps.platform_admin.permissions import resolve_platform_operator
            obj._cached_platform_status = resolve_platform_operator(obj)
        return obj._cached_platform_status

    def get_is_platform_operator(self, obj):
        allowed, _ = self._get_platform_status(obj)
        return allowed

    def get_platform_role(self, obj):
        allowed, role = self._get_platform_status(obj)
        return role if allowed else None

    def get_memberships(self, obj):
        memberships = obj.organization_memberships.filter(
            status='ACTIVE',
            organization__is_active=True,
        ).select_related('organization')
        return UserMembershipSummarySerializer(memberships, many=True).data


class UserProfileUpdateSerializer(serializers.ModelSerializer):
    """
    Serializer for updating user profile fields.
    Strictly forbids modifying identity, authentication or privilege fields.
    """
    class Meta:
        model = User
        fields = [
            'first_name',
            'last_name',
            'phone_number',
        ]

    def validate(self, attrs):
        protected_fields = ['id', 'email', 'is_superuser', 'is_staff', 'is_active', 'date_joined', 'last_login']
        for field in protected_fields:
            if field in self.initial_data:
                raise serializers.ValidationError({field: f"Modifying protected field '{field}' is strictly forbidden."})
        return attrs


class PasswordChangeSerializer(serializers.Serializer):
    """
    Serializer for changing user password with validation of old password and Django policies.
    """
    old_password = serializers.CharField(required=True, write_only=True)
    new_password = serializers.CharField(required=True, write_only=True)
    new_password_confirm = serializers.CharField(required=True, write_only=True)

    def validate_old_password(self, value):
        user = self.context['request'].user
        if not user.check_password(value):
            raise serializers.ValidationError("Current password does not match.")
        return value

    def validate(self, attrs):
        if attrs['new_password'] != attrs['new_password_confirm']:
            raise serializers.ValidationError({"new_password_confirm": "New password fields do not match."})

        user = self.context['request'].user
        validate_password(attrs['new_password'], user=user)
        return attrs


class LogoutSerializer(serializers.Serializer):
    """
    Serializer for validating and blacklisting the refresh token on user logout.
    """
    refresh = serializers.CharField(required=True, allow_blank=False)

    def validate(self, attrs):
        raw_token = attrs['refresh']
        request = self.context.get('request')
        try:
            token = RefreshToken(raw_token)
        except TokenError:
            raise serializers.ValidationError({"refresh": "Invalid or already blacklisted token."})

        if request and getattr(request, 'user', None) and request.user.is_authenticated:
            token_user_id = token.payload.get(simplejwt_settings.USER_ID_CLAIM)
            user_id = getattr(request.user, simplejwt_settings.USER_ID_FIELD, None)
            if str(token_user_id) != str(user_id):
                raise serializers.ValidationError({"refresh": "Invalid or already blacklisted token."})

        self.token = token
        return attrs

    def save(self, **kwargs):
        try:
            self.token.blacklist()
        except TokenError:
            raise serializers.ValidationError({"refresh": "Invalid or already blacklisted token."})

