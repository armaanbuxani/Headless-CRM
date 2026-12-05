from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path('admin/', admin.site.urls),
    # Listed before the router include so these are matched as themselves
    # rather than looked up as resources.
    path('v1/schema', SpectacularAPIView.as_view(), name='schema'),
    path('v1/docs', SpectacularSwaggerView.as_view(url_name='schema'), name='docs'),
    path('v1/', include('crm.urls')),
]
