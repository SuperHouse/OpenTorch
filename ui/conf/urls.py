"""OpenTorch UI URL configuration."""
from django.contrib import admin
from django.templatetags.static import static as static_url
from django.urls import include, path
from django.views.generic.base import RedirectView

from core.views import LoginView

urlpatterns = [
    path('admin/', admin.site.urls),
    # Before Django's own: the login page shows when an unattended session stops (rule 11).
    path('accounts/login/', LoginView.as_view(), name='login'),
    path('accounts/', include('django.contrib.auth.urls')),
    path('favicon.ico', RedirectView.as_view(url=static_url('img/favicon.svg'), permanent=True)),
    path('profiles/', include('profiles.urls')),
    path('sessions/', include('oven_sessions.urls')),
    path('tune/', include('tuning.urls')),
    path('', include('operator_view.urls')),
    path('', include('core.urls')),
]
