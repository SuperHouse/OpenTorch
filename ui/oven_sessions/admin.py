from django.contrib import admin

from .models import Upload


@admin.register(Upload)
class UploadAdmin(admin.ModelAdmin):
    list_display = ['log_name', 'state', 'attempts', 'last_attempt_dt', 'next_try_dt', 'uploaded_dt']
    list_filter = ['state']
    readonly_fields = ['log_name', 'session_uuid', 'register_id', 'created_dt']
