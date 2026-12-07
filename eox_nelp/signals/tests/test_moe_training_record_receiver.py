"""Tests for the receiver that queues the MOE training record push."""
from django.test import TestCase
from mock import patch

from eox_nelp.signals.receivers import moe_training_record_publisher
from eox_nelp.signals.tests.test_certificate_ready_receiver import _certificate

MODULE = "eox_nelp.signals.receivers"
FLAG = "MOE_TRAINING_RECORDS_ENABLED"
COURSE_ID = "course-v1:MOE+T101+2026"


@patch("eox_nelp.moe.tasks.push_moe_training_record")
@patch(f"{MODULE}.configuration_helpers")
class MoeTrainingRecordReceiverTestCase(TestCase):
    """Only downloadable certificates of tenants with the flag exactly true are queued, after commit."""

    def _publish(self, status="downloadable", course=COURSE_ID):
        """Fire the receiver and run the on-commit callbacks."""
        with self.captureOnCommitCallbacks(execute=True):
            moe_training_record_publisher(certificate=_certificate(status=status, course=course), metadata=None)

    def test_queues_when_enabled(self, helpers_mock, task_mock):
        """Flag true for the org -> one task carrying ids only."""
        helpers_mock.get_value_for_org.return_value = True

        self._publish()

        helpers_mock.get_value_for_org.assert_called_once_with("MOE", FLAG, False)
        task_mock.delay.assert_called_once_with(user_id=7, course_id=COURSE_ID)

    def test_non_downloadable_statuses_are_ignored(self, helpers_mock, task_mock):
        """Every status but `downloadable` returns before reading the flag."""
        helpers_mock.get_value_for_org.return_value = True

        for status in ("generating", "notpassing", "unavailable", "unverified", "invalidated"):
            self._publish(status=status)

        helpers_mock.get_value_for_org.assert_not_called()
        task_mock.delay.assert_not_called()

    def test_flag_values_other_than_true(self, helpers_mock, task_mock):
        """False, unset, the string "true" or 1 enable nothing."""
        for value in (False, None, "true", 1, ""):
            helpers_mock.get_value_for_org.return_value = value
            self._publish()

        task_mock.delay.assert_not_called()

    def test_other_org_is_not_queued(self, helpers_mock, task_mock):
        """The flag is read for the certificate's own org."""
        helpers_mock.get_value_for_org.side_effect = lambda org, key, default: org == "MOE"

        self._publish(course="course-v1:OTHER+T101+2026")
        self._publish()

        task_mock.delay.assert_called_once_with(user_id=7, course_id=COURSE_ID)

    def test_waits_for_commit(self, helpers_mock, task_mock):
        """Inside an open transaction nothing is queued until it commits."""
        helpers_mock.get_value_for_org.return_value = True

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            moe_training_record_publisher(certificate=_certificate(course=COURSE_ID), metadata=None)

        task_mock.delay.assert_not_called()
        self.assertEqual(len(callbacks), 1)
