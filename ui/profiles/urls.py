from django.urls import path

from profiles import views

app_name = 'profiles'

urlpatterns = [
    path('', views.profile_list, name='list'),
    path('sync/', views.profile_sync, name='sync'),
    path('<int:pk>/use/', views.profile_use, name='use'),
]
