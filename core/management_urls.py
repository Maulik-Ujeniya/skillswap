from django.urls import path

from . import management_views as views

app_name = "management"
urlpatterns = [
    path("", views.overview, name="overview"),
    path("<slug:section>/", views.record_list, name="list"),
    path("<slug:section>/<int:pk>/", views.record_detail, name="detail"),
    path("<slug:section>/<int:pk>/action/", views.record_action, name="action"),
]
