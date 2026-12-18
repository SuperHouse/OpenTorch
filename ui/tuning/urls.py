from django.urls import path

from . import views

app_name = 'tuning'

urlpatterns = [
    path('from/<int:version_pk>/', views.tune_version, name='new'),
    path('<int:pk>/', views.tune_page, name='page'),
    path('<int:pk>/apply/', views.apply, name='apply'),
    path('<int:pk>/start/', views.start, name='start'),
    path('<int:pk>/save/', views.save, name='save'),
    path('<int:pk>/discard/', views.discard, name='discard'),
    path('<int:pk>/try-again/', views.try_again, name='try_again'),
]
