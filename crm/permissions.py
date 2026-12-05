from rest_framework.permissions import SAFE_METHODS, BasePermission

from crm.constants import ApiKeyScope


class HasRequiredScope(BasePermission):
    """Reading needs a READ key; anything that changes data needs WRITE.

    Checked against request.auth rather than request.user, because nothing
    human authenticates here — the API key is the caller.
    """

    message = 'This API key is read-only.'

    def has_permission(self, request, view):
        api_key = request.auth

        if api_key is None:
            return False

        if request.method in SAFE_METHODS:
            return True

        return api_key.scope == ApiKeyScope.WRITE
