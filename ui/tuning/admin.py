from django.contrib import admin

from .models import Draft, Revision


class RevisionInline(admin.TabularInline):
    model = Revision
    extra = 0
    readonly_fields = ['number', 'zone_svs', 'belt_hz', 'changes', 'made_by', 'made_dt', 'session_log']


@admin.register(Draft)
class DraftAdmin(admin.ModelAdmin):
    list_display = ['name', 'profile', 'revision', 'state', 'upload_state', 'changed_dt']
    list_filter = ['state', 'upload_state']
    inlines = [RevisionInline]
