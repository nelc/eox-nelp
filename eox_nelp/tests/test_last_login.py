"""Tests for the throttled last_login receiver and its wiring in the init pipeline."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import update_last_login
from django.contrib.auth.signals import user_logged_in
from django.test import TestCase, override_settings
from django.utils import timezone

from eox_nelp.init_pipeline import disconnect_update_last_login_signal
from eox_nelp.last_login import DISPATCH_UID, connect_throttled_last_login, update_last_login_throttled

User = get_user_model()


def is_connected(dispatch_uid):
    """Return True when a receiver with this dispatch_uid is connected to user_logged_in."""
    return any(entry[0][0] == dispatch_uid for entry in user_logged_in.receivers)


class UpdateLastLoginThrottledTestCase(TestCase):
    """Tests for update_last_login_throttled."""

    def setUp(self):
        self.user = User.objects.create(username="learner", email="learner@example.com")

    def stored_last_login(self):
        """Return last_login as stored in the database."""
        return User.objects.get(pk=self.user.pk).last_login

    def test_first_login_is_saved(self):
        """A user who never had last_login gets it saved."""
        User.objects.filter(pk=self.user.pk).update(last_login=None)
        self.user.last_login = None

        update_last_login_throttled(user=self.user)

        self.assertIsNotNone(self.stored_last_login())
        self.assertEqual(self.user.last_login, self.stored_last_login())

    def test_login_inside_interval_runs_no_query(self):
        """A second sign-in within 24 hours writes nothing."""
        recent = timezone.now() - timedelta(hours=1)
        User.objects.filter(pk=self.user.pk).update(last_login=recent)
        self.user.last_login = recent

        with self.assertNumQueries(0):
            update_last_login_throttled(user=self.user)

        self.assertEqual(self.stored_last_login(), recent)

    def test_login_after_interval_is_saved(self):
        """A sign-in more than 24 hours after the stored one updates it."""
        old = timezone.now() - timedelta(hours=25)
        User.objects.filter(pk=self.user.pk).update(last_login=old)
        self.user.last_login = old

        with self.assertNumQueries(1):
            update_last_login_throttled(user=self.user)

        self.assertGreater(self.stored_last_login(), old)

    @override_settings(LAST_LOGIN_UPDATE_INTERVAL_HOURS=1)
    def test_interval_setting_is_used(self):
        """The interval comes from LAST_LOGIN_UPDATE_INTERVAL_HOURS."""
        two_hours_ago = timezone.now() - timedelta(hours=2)
        User.objects.filter(pk=self.user.pk).update(last_login=two_hours_ago)
        self.user.last_login = two_hours_ago

        update_last_login_throttled(user=self.user)

        self.assertGreater(self.stored_last_login(), two_hours_ago)

    def test_other_users_are_untouched(self):
        """Only the signing-in user's row is updated."""
        other = User.objects.create(username="other", email="other@example.com")
        User.objects.filter(pk=other.pk).update(last_login=None)
        self.user.last_login = None

        update_last_login_throttled(user=self.user)

        self.assertIsNone(User.objects.get(pk=other.pk).last_login)


class ConnectThrottledLastLoginTestCase(TestCase):
    """Tests for connecting the receiver, directly and through the init pipeline."""

    def setUp(self):
        user_logged_in.disconnect(dispatch_uid=DISPATCH_UID)
        self.addCleanup(user_logged_in.disconnect, dispatch_uid=DISPATCH_UID)

    def test_connected_by_default(self):
        """With no setting the receiver is connected and saves last_login on sign-in."""
        connect_throttled_last_login()
        user = User.objects.create(username="signal", email="signal@example.com")
        User.objects.filter(pk=user.pk).update(last_login=None)
        user.last_login = None

        user_logged_in.send(sender=User, request=None, user=user)

        self.assertTrue(is_connected(DISPATCH_UID))
        self.assertIsNotNone(User.objects.get(pk=user.pk).last_login)

    @override_settings(LAST_LOGIN_UPDATE_INTERVAL_HOURS=0)
    def test_not_connected_when_interval_is_zero(self):
        """Interval 0 keeps last_login frozen."""
        connect_throttled_last_login()

        self.assertFalse(is_connected(DISPATCH_UID))

    @override_settings(DISABLE_UPDATE_LAST_LOGIN_SIGNAL=True)
    def test_pipeline_replaces_the_stock_receiver(self):
        """When the stock receiver is disconnected, the throttled one takes its place."""
        if is_connected("update_last_login"):
            self.addCleanup(user_logged_in.connect, update_last_login, dispatch_uid="update_last_login")
        disconnect_update_last_login_signal()

        self.assertFalse(is_connected("update_last_login"))
        self.assertTrue(is_connected(DISPATCH_UID))

    @override_settings(DISABLE_UPDATE_LAST_LOGIN_SIGNAL=False)
    def test_pipeline_leaves_stock_receiver_alone(self):
        """When the stock receiver stays on, the throttled one is not added."""
        disconnect_update_last_login_signal()

        self.assertFalse(is_connected(DISPATCH_UID))
