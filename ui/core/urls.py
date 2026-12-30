from django.urls import path

from core import views

urlpatterns = [
    path('settings/', views.device_settings_edit, name='device_settings_edit'),
    path('settings/prices/', views.electricity_prices, name='electricity_prices'),
    path('theme/', views.toggle_theme, name='toggle_theme'),
]
