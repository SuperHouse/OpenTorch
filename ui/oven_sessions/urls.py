from django.urls import path

from . import views

app_name = 'oven_sessions'

urlpatterns = [
    path('', views.session_list, name='list'),
    path('upload/', views.upload_now, name='upload_now'),
    path('<str:log_name>/try-again/', views.try_again, name='try_again'),
    path('<str:log_name>/log.csv', views.log_file, name='log_file'),
]
