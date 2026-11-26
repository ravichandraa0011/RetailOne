from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from .views import HealthCheckView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/health/', HealthCheckView.as_view(), name='health-check'),
    path('api/v1/auth/', include('apps.accounts.urls')),
    path('api/v1/organizations/', include('apps.organizations.urls')),
    path('api/v1/shops/', include('apps.shops.urls')),
    path('api/v1/shops/', include('apps.catalog.urls')),
    path('api/v1/shops/', include('apps.inventory.urls')),
    path('api/v1/shops/', include('apps.purchasing.urls')),
    path('api/v1/shops/', include('apps.pos.urls')),
    path('api/v1/shops/', include('apps.customers.urls')),
    path('api/v1/shops/', include('apps.marketplace.seller_urls')),
    path('api/v1/shops/', include('apps.orders.seller_urls')),
    path('api/v1/shops/', include('apps.payments.seller_urls')),
    path('api/v1/shops/', include('apps.malls.shop_urls')),
    path('api/v1/shops/', include('apps.analytics.shop_urls')),
    path('api/v1/malls/', include('apps.malls.urls')),
    path('api/v1/malls/', include('apps.analytics.mall_urls')),
    path('api/v1/marketplace/', include('apps.marketplace.urls')),
    path('api/v1/marketplace/', include('apps.malls.public_urls')),
    path('api/v1/marketplace/', include('apps.orders.buyer_urls')),
    path('api/v1/marketplace/', include('apps.payments.buyer_urls')),
    path('api/v1/payments/', include('apps.payments.urls')),
    path('api/v1/platform/', include('apps.platform_admin.urls')),
    path('api/v1/platform/', include('apps.analytics.platform_urls')),
    path('api/v1/notifications/', include('apps.notifications.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
