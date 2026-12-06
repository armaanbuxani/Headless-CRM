from rest_framework.permissions import SAFE_METHODS, BasePermission

from crm.constants import ApiKeyScope

MAY_READ = frozenset({ApiKeyScope.READ, ApiKeyScope.WRITE})
MAY_DELIVER_LEADS = frozenset({ApiKeyScope.INGEST, ApiKeyScope.WRITE})


class HasRequiredScope(BasePermission):
    """Reading needs a READ or WRITE key; changing anything needs WRITE.

    Checked against request.auth rather than request.user, because nothing
    human authenticates here — the API key is the caller.

    This used to say "any valid key may read", which was true while READ and
    WRITE were the only scopes. It stopped being true the moment a third one
    existed: the narrow key handed to a lead source would have been able to
    list every client we have.
    """

    def has_permission(self, request, view):
        api_key = request.auth

        if api_key is None:
            return False

        if request.method in SAFE_METHODS:
            if api_key.scope in MAY_READ:
                return True
            self.message = 'This API key cannot read.'
            return False

        if api_key.scope == ApiKeyScope.WRITE:
            return True

        self.message = 'This API key is read-only.'
        return False


class CanDeliverLeads(BasePermission):
    """The only thing a lead source's key may do.

    WRITE passes too — it is strictly more powerful, and it keeps the
    endpoint testable with an ordinary key.
    """

    message = 'This API key cannot deliver leads.'

    def has_permission(self, request, view):
        api_key = request.auth

        return api_key is not None and api_key.scope in MAY_DELIVER_LEADS
