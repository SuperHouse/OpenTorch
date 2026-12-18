from django.urls import path

from operator_view import views

urlpatterns = [
    path('', views.operator_view, name='home'),
    path('wall/', views.wall, name='wall'),
    path('oven/status/', views.status_json, name='oven_status'),
    path('oven/history/', views.history_json, name='oven_history'),
    path('oven/events/', views.events, name='oven_events'),
    path('oven/heartbeat/', views.heartbeat, name='oven_heartbeat'),
    path('oven/start/', views.start, name='oven_start'),
    path('oven/stop/', views.stop, name='oven_stop'),
    path('oven/reset/', views.reset, name='oven_reset'),
]
