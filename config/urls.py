from django.contrib import admin
from django.urls import path

from routes import views

urlpatterns = [
    path("", views.index, name="index"),
    path("api/route/", views.plan_route, name="plan-route"),
    path("map/", views.route_map, name="route-map"),
    path("admin/", admin.site.urls),
]
