from django.contrib import admin

from crm.models import (
    Activity,
    ApiKey,
    Client,
    CustomFieldDef,
    CustomFieldValue,
    LeadEvent,
)


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ('name', 'phone', 'source', 'uncontacted', 'owner', 'created_at')
    list_filter = ('uncontacted', 'source')
    search_fields = ('name', 'email', 'phone')


@admin.register(Activity)
class ActivityAdmin(admin.ModelAdmin):
    list_display = ('type', 'client', 'title', 'occurred_at', 'performed_by')
    list_filter = ('type',)
    search_fields = ('title', 'body')


@admin.register(LeadEvent)
class LeadEventAdmin(admin.ModelAdmin):
    list_display = ('source', 'client', 'created_at')
    list_filter = ('source',)
    readonly_fields = ('source', 'raw_payload')


@admin.register(CustomFieldDef)
class CustomFieldDefAdmin(admin.ModelAdmin):
    list_display = ('name', 'type', 'prefix', 'suffix')
    list_filter = ('type',)


@admin.register(CustomFieldValue)
class CustomFieldValueAdmin(admin.ModelAdmin):
    list_display = ('client', 'field', 'value')


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ('name', 'scope', 'key_prefix', 'is_active', 'created_at')
    list_filter = ('scope',)
    readonly_fields = ('key_prefix', 'key_hash')
