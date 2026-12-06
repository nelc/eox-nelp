"""
Throttled replacement for Django's `update_last_login` receiver.

Django saves `User.last_login` on every sign-in. The platform turned that receiver off
(`DISABLE_UPDATE_LAST_LOGIN_SIGNAL`, 2026-04-16) because the write was too slow, which left
`last_login` frozen for every learner. This receiver writes it again, but at most once per user
per `LAST_LOGIN_UPDATE_INTERVAL_HOURS` (default 24): a sign-in inside the interval does no query,
and the first one after it runs a single-row UPDATE by primary key. Set the setting to 0 to keep
`last_login` frozen.
"""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in
from django.utils import timezone

DISPATCH_UID = "eox_nelp_update_last_login_throttled"
DEFAULT_INTERVAL_HOURS = 24


def get_interval_hours():
    """Return the configured interval in hours; 0 or None means the receiver is off."""
    return getattr(settings, "LAST_LOGIN_UPDATE_INTERVAL_HOURS", DEFAULT_INTERVAL_HOURS)


def update_last_login_throttled(user, **kwargs):  # pylint: disable=unused-argument
    """Save `user.last_login` unless it was already saved within the interval."""
    now = timezone.now()
    if user.last_login and now - user.last_login < timedelta(hours=get_interval_hours()):
        return
    get_user_model().objects.filter(pk=user.pk).update(last_login=now)
    user.last_login = now


def connect_throttled_last_login():
    """Connect the throttled receiver to `user_logged_in`, unless the interval is 0 or None."""
    if not get_interval_hours():
        return
    user_logged_in.connect(update_last_login_throttled, dispatch_uid=DISPATCH_UID)
