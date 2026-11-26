from django.urls import path

from .views import PublicMallDirectoryDetailView, PublicMallDirectoryListView

urlpatterns = [
    path("malls/", PublicMallDirectoryListView.as_view(), name="marketplace-public-malls"),
    path("malls/<slug:mall_slug>/", PublicMallDirectoryDetailView.as_view(), name="marketplace-public-mall-detail"),
]
