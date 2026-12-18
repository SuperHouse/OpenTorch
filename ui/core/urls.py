from django.urls import path

from core import views

urlpatterns = [
    path('settings/', views.device_settings_edit, name='device_settings_edit'),
    path('theme/', views.toggle_theme, name='toggle_theme'),
]
