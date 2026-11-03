from django.urls import path

from . import profile_views, views, email_views, account_views

app_name = "accounts"
urlpatterns = [
    path("account/email/", account_views.account_email, name="account_email"),
    path("account/password/", account_views.account_password, name="account_password"),
    path("verify-email/", email_views.verify_email, name="verify_email"),
    path("verify-email/resend/", email_views.resend_code, name="resend_code"),
    path("password-reset/", email_views.RecoveryView.as_view(), name="password_reset"),
    path("password-reset/sent/", email_views.RecoveryDoneView.as_view(), name="password_reset_done"),
    path("password-reset/<uidb64>/<token>/", email_views.RecoveryConfirmView.as_view(), name="password_reset_confirm"),
    path("password-reset/complete/", email_views.RecoveryCompleteView.as_view(), name="password_reset_complete"),
    path("register/", views.register, name="register"),
    path("login/", views.UserLoginView.as_view(), name="login"),
    path("logout/", views.UserLogoutView.as_view(), name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("profile/", profile_views.profile_detail, name="profile"),
    path("profile/edit/", profile_views.profile_edit, name="profile_edit"),
    path("profile/photo/<path:name>", profile_views.profile_photo, name="profile_photo"),
]
