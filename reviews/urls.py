from django.urls import path
from . import views

app_name = "reviews"
urlpatterns = [
    path("reviews/sessions/<int:pk>/", views.create, name="create"),
    path("profiles/<int:pk>/", views.public_profile, name="profile"),
]
