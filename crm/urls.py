from django.urls import include, path
from rest_framework.routers import DefaultRouter

from crm.views import (
    ActivityViewSet,
    AgentViewSet,
    ClientViewSet,
    CustomFieldDefViewSet,
    CustomFieldValueViewSet,
    IngestView,
    LeadEventViewSet,
    SourceAdapterViewSet,
    StatsView,
)

# No trailing slashes: a URL handed to a third party should not depend on a
# redirect, which many HTTP clients follow without re-sending the body.
router = DefaultRouter(trailing_slash=False)
router.register('clients', ClientViewSet)
router.register('agents', AgentViewSet, basename='agent')
router.register('activities', ActivityViewSet)
router.register('adapters', SourceAdapterViewSet)
router.register('lead-events', LeadEventViewSet)
router.register('custom-field-defs', CustomFieldDefViewSet)
router.register('custom-field-values', CustomFieldValueViewSet)

urlpatterns = [
    # Listed before the router include so the slug is matched as part of this
    # address rather than looked up as a resource.
    path('ingest/<slug:slug>', IngestView.as_view(), name='ingest'),
    path('stats', StatsView.as_view(), name='stats'),
    path('', include(router.urls)),
]
