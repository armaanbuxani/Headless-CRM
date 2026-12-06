from django.urls import include, path
from rest_framework.routers import DefaultRouter

from crm.views import (
    ActivityViewSet,
    ClientViewSet,
    CustomFieldDefViewSet,
    CustomFieldValueViewSet,
    LeadEventViewSet,
    SourceAdapterViewSet,
)

# No trailing slashes: a URL handed to a third party should not depend on a
# redirect, which many HTTP clients follow without re-sending the body.
router = DefaultRouter(trailing_slash=False)
router.register('clients', ClientViewSet)
router.register('activities', ActivityViewSet)
router.register('adapters', SourceAdapterViewSet)
router.register('lead-events', LeadEventViewSet)
router.register('custom-field-defs', CustomFieldDefViewSet)
router.register('custom-field-values', CustomFieldValueViewSet)

urlpatterns = [
    path('', include(router.urls)),
]
