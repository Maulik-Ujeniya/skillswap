from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("management/", include("core.management_urls")),
    path("skills/", include("skills.urls")),
    path("barters/", include("barters.urls")),
    path("wallet/", include("credits.urls")),
    path("notifications/", include("notifications.urls")),
    path("", include("reviews.urls")),
    path("", include("accounts.urls")),
    path("", include("core.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
