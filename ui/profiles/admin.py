from django.contrib import admin

from .models import OvenInfo, PasteProfile, SettingsVersion, SyncState


class ReadOnlyAdmin(admin.ModelAdmin):
    """The cache comes from Register. Change it there, then sync."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OvenInfo)
class OvenInfoAdmin(ReadOnlyAdmin):
    list_display = ['name', 'oven_type_name', 'zone_count', 'sv_max', 'synced_dt']


@admin.register(PasteProfile)
class PasteProfileAdmin(ReadOnlyAdmin):
    list_display = ['name', 'paste', 'alloy', 'liquidus_c', 'register_id', 'synced_dt']


@admin.register(SettingsVersion)
class SettingsVersionAdmin(ReadOnlyAdmin):
    list_display = ['name', 'version', 'profile', 'belt_hz', 'source', 'listed', 'register_id']
    list_filter = ['listed', 'source']


@admin.register(SyncState)
class SyncStateAdmin(ReadOnlyAdmin):
    list_display = ['last_attempt_dt', 'last_success_dt', 'last_error']
