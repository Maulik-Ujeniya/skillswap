from django.urls import path

from . import chat_views, scheduling_views, views

app_name = "barters"
urlpatterns = [
    path("", views.my_requests, name="my_requests"),
    path("request/<int:skill_id>/", views.request_create, name="create"),
    path("<int:pk>/chat/", chat_views.chat, name="chat"),
    path("<int:pk>/sessions/", scheduling_views.sessions, name="sessions"),
    path("sessions/<int:pk>/confirm/", scheduling_views.session_action, {"action": "confirm"}, name="session_confirm"),
    path("sessions/<int:pk>/decline/", scheduling_views.session_action, {"action": "decline"}, name="session_decline"),
    path("<int:pk>/accept/", views.request_action, {"action": "accept"}, name="accept"),
    path("<int:pk>/reject/", views.request_action, {"action": "reject"}, name="reject"),
    path("<int:pk>/cancel/", views.request_action, {"action": "cancel"}, name="cancel"),
]
