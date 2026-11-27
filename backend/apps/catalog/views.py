import uuid
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.exceptions import ValidationError
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .codes import (
    build_catalog_qr_payload,
    build_rendered_code_response,
    render_code128_barcode,
    render_dynamic_qr_code,
    sanitize_filename_component,
)
from .models import (
    BarcodeType,
    ItemSerialNumber,
    Product,
    ProductCategory,
    ProductImage,
    ProductStatus,
    ProductVariant,
    SerialStatus,
)
from .permissions import (
    CanAccessCatalog,
    CanManageCatalog,
    CanManageProductImages,
    is_catalog_manager,
)
from .serializers import (
    ItemSerialNotesUpdateSerializer,
    ItemSerialNumberDetailSerializer,
    ItemSerialNumberSerializer,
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

    def _get_visible_serial(self, request, shop, serial_id):
        qs = (
            ItemSerialNumber.objects.filter(pk=serial_id, shop=shop)
            .select_related("product", "variant", "branch", "created_by", "updated_by")
            .prefetch_related("events__from_branch", "events__branch", "events__actor")
        )
        if not self._is_manager(request):
            qs = qs.filter(product__status=ProductStatus.ACTIVE).filter(
                Q(variant__isnull=True) | Q(variant__is_active=True)
            )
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


class _CodeRenderContentNegotiation(DefaultContentNegotiation):
    """
    Bypass DRF's ?format= renderer override on binary/SVG code endpoints so JSON
    errors return cleanly and views select SVG/PNG output via query params.
    """

    def select_renderer(self, request, renderers, format_suffix=None):
        return (renderers[0], renderers[0].media_type)


class _BaseCodeRenderView(_CatalogBaseView):
    permission_classes = [IsAuthenticated, CanAccessCatalog]
    content_negotiation_class = _CodeRenderContentNegotiation

    def _is_download_requested(self, request) -> bool:
        raw = (request.query_params.get("download") or "").strip().lower()
        return raw in ("1", "true", "yes")

    def _render_format(self, request) -> str:
        return request.query_params.get("output") or request.query_params.get("format") or "svg"


class VariantBarcodeView(_BaseCodeRenderView):
    def get(self, request, shop_id, product_id, variant_id):
        is_mgr = self._is_manager(request)
        product = self._get_visible_product(request, request.shop, product_id)
        qs = ProductVariant.objects.filter(pk=variant_id, product=product, shop=request.shop)
        if not is_mgr:
            qs = qs.filter(is_active=True)
        variant = get_object_or_404(qs)

        if variant.barcode_type != BarcodeType.INTERNAL_CODE128 or not variant.internal_barcode:
            raise ValidationError(
                {"internal_barcode": "This variant does not have an assigned Internal Code-128 barcode."}
            )

        data, content_type, ext = render_code128_barcode(
            variant.internal_barcode, fmt=self._render_format(request)
        )
        safe_sku = sanitize_filename_component(variant.sku, fallback="variant")
        return build_rendered_code_response(
            data,
            content_type,
            filename=f"barcode-{safe_sku}.{ext}",
            download=self._is_download_requested(request),
        )


class ProductQRCodeView(_BaseCodeRenderView):
    def get(self, request, shop_id, product_id):
        product = self._get_visible_product(request, request.shop, product_id)
        payload = build_catalog_qr_payload(request, request.shop.id, product.id)
        data, content_type, ext = render_dynamic_qr_code(payload, fmt=self._render_format(request))
        safe_code = sanitize_filename_component(product.product_code, fallback="product")
        return build_rendered_code_response(
            data,
            content_type,
            filename=f"qr-{safe_code}.{ext}",
            download=self._is_download_requested(request),
        )


class VariantQRCodeView(_BaseCodeRenderView):
    def get(self, request, shop_id, product_id, variant_id):
        is_mgr = self._is_manager(request)
        product = self._get_visible_product(request, request.shop, product_id)
        qs = ProductVariant.objects.filter(pk=variant_id, product=product, shop=request.shop)
        if not is_mgr:
            qs = qs.filter(is_active=True)
        variant = get_object_or_404(qs)

        payload = build_catalog_qr_payload(request, request.shop.id, product.id, variant.id)
        data, content_type, ext = render_dynamic_qr_code(payload, fmt=self._render_format(request))
        safe_sku = sanitize_filename_component(variant.sku, fallback="variant")
        return build_rendered_code_response(
            data,
            content_type,
            filename=f"qr-{safe_sku}.{ext}",
            download=self._is_download_requested(request),
        )


class CatalogQRResolveView(_CatalogBaseView):
    permission_classes = [IsAuthenticated, CanAccessCatalog]

    def get(self, request, shop_id):
        payload = services.resolve_catalog_qr(
            request.shop,
            is_manager=self._is_manager(request),
            qr_raw=request.query_params.get("qr", ""),
            product_id=request.query_params.get("product_id"),
            variant_id=request.query_params.get("variant_id"),
            serial_id=request.query_params.get("serial_id"),
            request=request,
        )
        return Response(payload, status=status.HTTP_200_OK)


class _BaseSerialView(_CatalogBaseView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessCatalog()]
        return [IsAuthenticated(), CanManageCatalog()]

    def _filtered_serials(self, request, shop, product=None, variant=None):
        is_mgr = self._is_manager(request)
        qs = ItemSerialNumber.objects.filter(shop=shop).select_related(
            "product", "variant", "branch", "created_by", "updated_by"
        )
        if not is_mgr:
            qs = qs.filter(product__status=ProductStatus.ACTIVE).filter(
                Q(variant__isnull=True) | Q(variant__is_active=True)
            )
        if product is not None:
            qs = qs.filter(product=product)
        else:
            raw_pid = request.query_params.get("product_id")
            if raw_pid:
                try:
                    qs = qs.filter(product_id=uuid.UUID(str(raw_pid)))
                except (ValueError, TypeError, AttributeError):
                    raise ValidationError({"product_id": "Invalid product UUID."})

        if variant is not None:
            qs = qs.filter(variant=variant)
        else:
            raw_vid = request.query_params.get("variant_id")
            if raw_vid:
                try:
                    qs = qs.filter(variant_id=uuid.UUID(str(raw_vid)))
                except (ValueError, TypeError, AttributeError):
                    raise ValidationError({"variant_id": "Invalid variant UUID."})

        raw_bid = request.query_params.get("branch_id")
        if raw_bid:
            try:
                qs = qs.filter(branch_id=uuid.UUID(str(raw_bid)))
            except (ValueError, TypeError, AttributeError):
                raise ValidationError({"branch_id": "Invalid branch UUID."})

        status_filter = (request.query_params.get("status") or "").strip().upper()
        if status_filter:
            valid_statuses = {s for s, _ in SerialStatus.choices}
            if status_filter not in valid_statuses:
                raise ValidationError({"status": f"Invalid serial status '{status_filter}'."})
            qs = qs.filter(status=status_filter)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(serial_number__icontains=search)
                | Q(product__product_code__icontains=search)
                | Q(product__name__icontains=search)
                | Q(variant__sku__icontains=search)
            )
        return qs


class ShopSerialListView(_BaseSerialView):
    def get_permissions(self):
        return [IsAuthenticated(), CanAccessCatalog()]

    def get(self, request, shop_id):
        qs = self._filtered_serials(request, request.shop)
        return Response(ItemSerialNumberSerializer(qs, many=True).data)


class ProductSerialListView(_BaseSerialView):
    def get_permissions(self):
        return [IsAuthenticated(), CanAccessCatalog()]

    def get(self, request, shop_id, product_id):
        product = self._get_visible_product(request, request.shop, product_id)
        qs = self._filtered_serials(request, request.shop, product=product)
        return Response(ItemSerialNumberSerializer(qs, many=True).data)


class VariantSerialListView(_BaseSerialView):
    def get_permissions(self):
        return [IsAuthenticated(), CanAccessCatalog()]

    def get(self, request, shop_id, product_id, variant_id):
        is_mgr = self._is_manager(request)
        product = self._get_visible_product(request, request.shop, product_id)
        qs = ProductVariant.objects.filter(pk=variant_id, product=product, shop=request.shop)
        if not is_mgr:
            qs = qs.filter(is_active=True)
        variant = get_object_or_404(qs)
        qs_serials = self._filtered_serials(request, request.shop, product=product, variant=variant)
        return Response(ItemSerialNumberSerializer(qs_serials, many=True).data)


class SerialDetailView(_BaseSerialView):
    def get(self, request, shop_id, serial_id):
        serial_item = self._get_visible_serial(request, request.shop, serial_id)
        return Response(ItemSerialNumberDetailSerializer(serial_item).data)

    def patch(self, request, shop_id, serial_id):
        serializer = ItemSerialNotesUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serial_item = services.update_serial_notes(
            request.shop.id,
            serial_id,
            request.user,
            serializer.validated_data,
        )
        serial_item = self._get_visible_serial(request, request.shop, serial_item.id)
        return Response(ItemSerialNumberDetailSerializer(serial_item).data)


class SerialBarcodeView(_BaseCodeRenderView):
    def get(self, request, shop_id, serial_id):
        serial_item = self._get_visible_serial(request, request.shop, serial_id)
        data, content_type, ext = render_code128_barcode(
            serial_item.serial_number, fmt=self._render_format(request)
        )
        safe_sn = sanitize_filename_component(serial_item.serial_number, fallback="serial")
        return build_rendered_code_response(
            data,
            content_type,
            filename=f"barcode-{safe_sn}.{ext}",
            download=self._is_download_requested(request),
        )


class SerialQRCodeView(_BaseCodeRenderView):
    def get(self, request, shop_id, serial_id):
        serial_item = self._get_visible_serial(request, request.shop, serial_id)
        payload = build_catalog_qr_payload(
            request,
            request.shop.id,
            serial_item.product_id,
            serial_item.variant_id,
            serial_id=serial_item.id,
        )
        data, content_type, ext = render_dynamic_qr_code(payload, fmt=self._render_format(request))
        safe_sn = sanitize_filename_component(serial_item.serial_number, fallback="serial")
        return build_rendered_code_response(
            data,
            content_type,
            filename=f"qr-{safe_sn}.{ext}",
            download=self._is_download_requested(request),
        )
