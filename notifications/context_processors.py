from django.utils.functional import SimpleLazyObject

from .models import Notification


def unread_notifications(request):
    # Anonymous pages require no notification query; render once per request.
    return {"notification_unread_count": SimpleLazyObject(lambda: (
        Notification.objects.filter(recipient=request.user, is_read=False).count()
        if request.user.is_authenticated else 0
    ))}
