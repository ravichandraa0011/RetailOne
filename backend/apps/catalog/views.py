import uuid
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .models import Product, ProductCategory, ProductImage, ProductStatus, ProductVariant
from .permissions import (
    CanAccessCatalog,
    CanManageCatalog,
    CanManageProductImages,
    is_catalog_manager,
)
from .serializers import (
    ProductCategoryCreateSerializer,
    ProductCategorySerializer,
    ProductCategoryUpdateSerializer,
    ProductCreateSerializer,
    ProductImageReorderSerializer,
    ProductImageSerializer,
    ProductImageUpdateSerializer,
    ProductImageUploadSerializer,
    ProductSerializer,
    ProductUpdateSerializer,
    ProductVariantCreateSerializer,
    ProductVariantSerializer,
    ProductVariantUpdateSerializer,
)


class _CatalogBaseView(APIView):
    def _is_manager(self, request):
        return is_catalog_manager(
            getattr(request, "org_membership", None),
            getattr(request, "shop_membership", None),
        )

    def _get_visible_product(self, request, shop, product_id):
        qs = Product.objects.filter(pk=product_id, shop=shop).select_related("category").prefetch_related(
            "variants", "images"
        )
        if not self._is_manager(request):
            qs = qs.filter(status=ProductStatus.ACTIVE)
        return get_object_or_404(qs)


class CategoryListCreateView(_CatalogBaseView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageCatalog()]

    def get(self, request, shop_id):
        shop = request.shop
        qs = ProductCategory.objects.filter(shop=shop).order_by("name")
        if not self._is_manager(request) or request.query_params.get("active_only") == "true":
            qs = qs.filter(is_active=True)
        return Response(ProductCategorySerializer(qs, many=True).data)

    def post(self, request, shop_id):
        serializer = ProductCategoryCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        cat = services.create_category(request.shop.id, request.user, serializer.validated_data)
        return Response(ProductCategorySerializer(cat).data, status=status.HTTP_201_CREATED)


class CategoryDetailView(_CatalogBaseView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageCatalog()]

    def get(self, request, shop_id, category_id):
        qs = ProductCategory.objects.filter(pk=category_id, shop=request.shop)
        if not self._is_manager(request):
            qs = qs.filter(is_active=True)
        cat = get_object_or_404(qs)
        return Response(ProductCategorySerializer(cat).data)

    def patch(self, request, shop_id, category_id):
        serializer = ProductCategoryUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        cat = services.update_category(
            request.shop.id, category_id, request.user, serializer.validated_data
        )
        return Response(ProductCategorySerializer(cat).data)

    def delete(self, request, shop_id, category_id):
        cat = services.deactivate_category(request.shop.id, category_id, request.user)
        return Response(ProductCategorySerializer(cat).data)


class ProductListCreateView(_CatalogBaseView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageCatalog()]

    def get(self, request, shop_id):
        shop = request.shop
        is_mgr = self._is_manager(request)
        qs = (
            Product.objects.filter(shop=shop)
            .select_related("category")
            .prefetch_related("variants", "images")
        )
        if is_mgr:
            status_filter = request.query_params.get("status")
            if status_filter:
                qs = qs.filter(status=status_filter)
        else:
            qs = qs.filter(status=ProductStatus.ACTIVE)

        category_filter = request.query_params.get("category")
        if category_filter:
            try:
                parsed_category_id = uuid.UUID(str(category_filter))
            except (ValueError, TypeError, AttributeError):
                raise ValidationError({"category": "Invalid category UUID."})
            qs = qs.filter(category_id=parsed_category_id)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(product_code__icontains=search)
                | Q(brand__icontains=search)
                | Q(variants__sku__icontains=search)
                | Q(variants__internal_barcode__icontains=search)
            ).distinct()

        serializer = ProductSerializer(
            qs,
            many=True,
            context={"active_variants_only": not is_mgr},
        )
        return Response(serializer.data)

    def post(self, request, shop_id):
        serializer = ProductCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = services.create_product(request.shop.id, request.user, serializer.validated_data)
        return Response(ProductSerializer(product).data, status=status.HTTP_201_CREATED)


class ProductDetailView(_CatalogBaseView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageCatalog()]

    def get(self, request, shop_id, product_id):
        is_mgr = self._is_manager(request)
        product = self._get_visible_product(request, request.shop, product_id)
        return Response(
            ProductSerializer(product, context={"active_variants_only": not is_mgr}).data
        )

    def patch(self, request, shop_id, product_id):
        serializer = ProductUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = services.update_product(
            request.shop.id, product_id, request.user, serializer.validated_data
        )
        return Response(ProductSerializer(product).data)


class ProductActivateView(_CatalogBaseView):
    permission_classes = [IsAuthenticated, CanManageCatalog]

    def post(self, request, shop_id, product_id):
        product = services.activate_product(request.shop.id, product_id, request.user)
        return Response(ProductSerializer(product).data)


class ProductArchiveView(_CatalogBaseView):
    permission_classes = [IsAuthenticated, CanManageCatalog]

    def post(self, request, shop_id, product_id):
        product = services.archive_product(request.shop.id, product_id, request.user)
        return Response(ProductSerializer(product).data)


class VariantListCreateView(_CatalogBaseView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageCatalog()]

    def get(self, request, shop_id, product_id):
        is_mgr = self._is_manager(request)
        product = self._get_visible_product(request, request.shop, product_id)
        qs = ProductVariant.objects.filter(product=product, shop=request.shop)
        if not is_mgr:
            qs = qs.filter(is_active=True)
        return Response(ProductVariantSerializer(qs, many=True).data)

    def post(self, request, shop_id, product_id):
        serializer = ProductVariantCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        variant = services.create_variant(
            request.shop.id, product_id, request.user, serializer.validated_data
        )
        return Response(ProductVariantSerializer(variant).data, status=status.HTTP_201_CREATED)


class VariantDetailView(_CatalogBaseView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageCatalog()]

    def get(self, request, shop_id, product_id, variant_id):
        is_mgr = self._is_manager(request)
        product = self._get_visible_product(request, request.shop, product_id)
        qs = ProductVariant.objects.filter(pk=variant_id, product=product, shop=request.shop)
        if not is_mgr:
            qs = qs.filter(is_active=True)
        variant = get_object_or_404(qs)
        return Response(ProductVariantSerializer(variant).data)

    def patch(self, request, shop_id, product_id, variant_id):
        serializer = ProductVariantUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        variant = services.update_variant(
            request.shop.id, product_id, variant_id, request.user, serializer.validated_data
        )
        return Response(ProductVariantSerializer(variant).data)

    def delete(self, request, shop_id, product_id, variant_id):
        variant = services.deactivate_variant(request.shop.id, product_id, variant_id, request.user)
        return Response(ProductVariantSerializer(variant).data)


class ProductImageListCreateView(_CatalogBaseView):
    parser_classes = [MultiPartParser, FormParser]

    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageProductImages()]

    def get(self, request, shop_id, product_id):
        product = self._get_visible_product(request, request.shop, product_id)
        imgs = ProductImage.objects.filter(product=product).order_by(
            "-is_primary", "display_order", "created_at"
        )
        return Response(ProductImageSerializer(imgs, many=True).data)

    def post(self, request, shop_id, product_id):
        serializer = ProductImageUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        img = services.upload_product_image(
            request.shop.id,
            product_id,
            request.user,
            serializer.validated_data["image"],
            serializer.validated_data,
        )
        return Response(ProductImageSerializer(img).data, status=status.HTTP_201_CREATED)


class ProductImageDetailView(_CatalogBaseView):
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageProductImages()]

    def get(self, request, shop_id, product_id, image_id):
        product = self._get_visible_product(request, request.shop, product_id)
        img = get_object_or_404(ProductImage, pk=image_id, product=product)
        return Response(ProductImageSerializer(img).data)

    def patch(self, request, shop_id, product_id, image_id):
        serializer = ProductImageUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        img = services.update_product_image(
            request.shop.id, product_id, image_id, request.user, serializer.validated_data
        )
        return Response(ProductImageSerializer(img).data)

    def delete(self, request, shop_id, product_id, image_id):
        services.delete_product_image(request.shop.id, product_id, image_id, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProductImageReorderView(_CatalogBaseView):
    permission_classes = [IsAuthenticated, CanManageProductImages]

    def post(self, request, shop_id, product_id):
        serializer = ProductImageReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        imgs = services.reorder_product_images(
            request.shop.id,
            product_id,
            request.user,
            serializer.validated_data["image_ids"],
        )
        return Response(ProductImageSerializer(imgs, many=True).data)


class ProductImageSetPrimaryView(_CatalogBaseView):
    permission_classes = [IsAuthenticated, CanManageProductImages]

    def post(self, request, shop_id, product_id, image_id):
        img = services.set_primary_product_image(
            request.shop.id, product_id, image_id, request.user
        )
        return Response(ProductImageSerializer(img).data)
