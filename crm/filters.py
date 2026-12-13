from django.contrib.auth.models import User
from django.db.models import Q
from django_filters import rest_framework as filters

from crm.constants import MIN_PHONE_SEARCH_DIGITS, PHONE_MATCH_DIGITS
from crm.models import Activity, Client


class ActivityFilter(filters.FilterSet):
    """Query parameters for /v1/activities — type, actor, client, date range."""

    occurred_after = filters.DateTimeFilter(
        field_name='occurred_at',
        lookup_expr='gte',
    )
    occurred_before = filters.DateTimeFilter(
        field_name='occurred_at',
        lookup_expr='lte',
    )
    title = filters.CharFilter(lookup_expr='icontains')

    class Meta:
        model = Activity
        fields = ('type', 'client', 'performed_by')


class ClientFilter(filters.FilterSet):
    """Query parameters for /v1/clients."""

    q = filters.CharFilter(method='filter_q')
    name = filters.CharFilter(lookup_expr='icontains')
    created_after = filters.DateTimeFilter(
        field_name='created_at',
        lookup_expr='gte',
    )
    created_before = filters.DateTimeFilter(
        field_name='created_at',
        lookup_expr='lte',
    )

    class Meta:
        model = Client
        fields = ('uncontacted', 'source', 'owner')

    def filter_q(self, queryset, name, value):
        """One search box across name, phone and email.

        A million clients drawn from a finite pool of names means a name is
        not an identifier — there are 277 people called Priya Nair in the
        seeded database. The phone number is what actually tells two of them
        apart, which is why a search that only reads names is not a search.

        `name` remains available as the precise filter. This is the box.
        """
        value = value.strip()
        if not value:
            return queryset

        matches = Q(name__icontains=value) | Q(email__icontains=value)

        # Stored numbers are E.164 and typed numbers are whatever was to hand,
        # so the digits are compared rather than the strings: 0564461617 and
        # +971 56 446 1617 both end in the same nine digits as the record.
        #
        # Only when the query has no letters in it. An email address carries a
        # run of digits too — searching for laura.volkov780793@example.com was
        # matching two strangers whose numbers happened to end in 780793.
        if not any(character.isalpha() for character in value):
            digits = ''.join(c for c in value if c.isdigit())
            if len(digits) >= MIN_PHONE_SEARCH_DIGITS:
                matches |= Q(phone__endswith=digits[-PHONE_MATCH_DIGITS:])

        return queryset.filter(matches)


class AgentFilter(filters.FilterSet):
    """Query parameters for /v1/agents.

    `icontains` across the name fields, which is the query Q5 was cut for —
    there it was an unindexed scan of a million clients, here it is 250 rows.
    The same shape is right at one size and wrong at the other.

    Usernames are deliberately not searched. They are not returned either, so
    a caller has no way to understand why `?name=agent` would match the whole
    agency — every seeded username begins with it.
    """

    name = filters.CharFilter(method='filter_name')

    class Meta:
        model = User
        fields = ()

    def filter_name(self, queryset, name, value):
        """Every word has to land somewhere, in either column.

        A staff name is two columns, so matching the string as a whole means
        "Farah Wehbe" finds nobody — it is not contained in her first name or
        in her last name. Which is the first thing anyone types. Splitting on
        whitespace and requiring each word to match one column or the other
        makes the full name work, and keeps "Wehbe" and "farah weh" working
        as well.
        """
        for term in value.split():
            queryset = queryset.filter(
                Q(first_name__icontains=term) | Q(last_name__icontains=term)
            )

        return queryset
