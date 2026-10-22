from django.urls import path
from . import views

app_name = "credits"
urlpatterns = [
    path("", views.wallet, name="wallet"),
    path("sessions/<int:pk>/complete/", views.complete_session, name="complete"),
]
