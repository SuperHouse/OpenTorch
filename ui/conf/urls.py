"""OpenTorch UI URL configuration."""
from django.contrib import admin
from django.templatetags.static import static as static_url
from django.urls import include, path
from django.views.generic.base import RedirectView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('django.contrib.auth.urls')),
    path('favicon.ico', RedirectView.as_view(url=static_url('img/favicon.svg'), permanent=True)),
    path('profiles/', include('profiles.urls')),
    path('', include('core.urls')),
]
