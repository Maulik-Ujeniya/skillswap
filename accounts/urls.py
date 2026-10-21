from django.urls import path

from . import profile_views, views

app_name = "accounts"
urlpatterns = [
    path("register/", views.register, name="register"),
    path("login/", views.UserLoginView.as_view(), name="login"),
    path("logout/", views.UserLogoutView.as_view(), name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("profile/", profile_views.profile_detail, name="profile"),
    path("profile/edit/", profile_views.profile_edit, name="profile_edit"),
]
