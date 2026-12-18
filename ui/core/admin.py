from django.contrib import admin

from .models import DeviceSettings


@admin.register(DeviceSettings)
class DeviceSettingsAdmin(admin.ModelAdmin):
    """A singleton: no add when the row exists, and no delete."""

    def has_add_permission(self, request):
        return not DeviceSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False
