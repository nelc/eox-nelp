"""Tests for the replay_moe_training_records command."""
from datetime import datetime
from io import StringIO
from types import SimpleNamespace

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone
from mock import MagicMock, patch

from eox_nelp.moe.models import MOETrainingRecordDelivery
from eox_nelp.moe.payload import training_record_or_reason

MODULE = "eox_nelp.management.commands.replay_moe_training_records"
PAYLOAD = "eox_nelp.moe.payload"
COURSE_ID = "course-v1:MOE+T101+2026"


def _certificate(user_id, national_id, modified_date=None):
    """Certificate stand-in whose user carries an ExtraInfo national ID."""
    return SimpleNamespace(
        user_id=user_id,
        course_id=COURSE_ID,
        modified_date=modified_date,
        user=SimpleNamespace(id=user_id, extrainfo=SimpleNamespace(national_id=national_id)),
    )


CERTIFICATES = [
    _certificate(1, "1063590648"),  # acknowledged in the ledger
    _certificate(2, "1000000008"),  # sent before, not acknowledged
    _certificate(3, "1000000016"),  # never sent
    _certificate(4, "123"),  # invalid national ID
    _certificate(5, "1000000024"),  # course data incomplete (see _record_or_reason)
]


def _record_or_reason(user, course_key, certificate, course_cache):  # pylint: disable=unused-argument
    """Builder stand-in: user 4 has a bad ID, user 5 a missing duration, the rest are complete."""
    if user.id == 4:
        return None, "invalid national_id"
    if user.id == 5:
        return None, "missing duration"
    return {"code": str(course_key)}, None


@patch(f"{MODULE}.push_moe_training_record")
@patch(f"{MODULE}.configuration_helpers")
@patch(f"{MODULE}.training_record_or_reason", side_effect=_record_or_reason)
@patch(f"{MODULE}.certificates_models")
class ReplayMoeTrainingRecordsTestCase(TestCase):
    """Report by default; --send queues only what is owed, and only for an enabled org."""

    def setUp(self):
        """Ledger: one acknowledged, one sent without acknowledgement, one of another org."""
        MOETrainingRecordDelivery.objects.create(  # pylint: disable=no-member
            national_id="1063590648", course_id=COURSE_ID, acknowledged=True,
        )
        MOETrainingRecordDelivery.objects.create(  # pylint: disable=no-member
            national_id="1000000008", course_id=COURSE_ID, attempts=1,
        )

    @staticmethod
    def _queryset(models_mock, certificates=None):
        queryset = MagicMock()
        queryset.select_related.return_value = queryset
        queryset.order_by.return_value = queryset
        queryset.filter.return_value = queryset
        queryset.iterator.return_value = iter(CERTIFICATES if certificates is None else certificates)
        models_mock.GeneratedCertificate.objects.filter.return_value = queryset
        return queryset

    @staticmethod
    def _run(*args):
        out = StringIO()
        call_command("replay_moe_training_records", *args, stdout=out)
        return out.getvalue()

    def test_report_counts(self, models_mock, _builder_mock, helpers_mock, task_mock):
        """Dry run: to send, acknowledged and skipped by reason; nothing queued."""
        queryset = self._queryset(models_mock)

        output = self._run("--org", "MOE", "--since", "2026-11-20")

        self.assertIn("2 to send (1 of them sent before without acknowledgement).", output)
        self.assertIn("1 already acknowledged.", output)
        self.assertIn("1 skipped: invalid national_id", output)
        self.assertIn("1 skipped: missing duration", output)
        self.assertIn("Dry run.", output)
        task_mock.delay.assert_not_called()
        helpers_mock.get_value_for_org.assert_not_called()
        models_mock.GeneratedCertificate.objects.filter.assert_called_once_with(status="downloadable")
        queryset.filter.assert_any_call(course_id__startswith="course-v1:MOE+")
        queryset.filter.assert_any_call(modified_date__gte=timezone.make_aware(datetime(2026, 11, 20)))

    def test_send_queues_the_owed_records(self, models_mock, _builder_mock, helpers_mock, task_mock):
        """--send queues one task per record to send, by user and course."""
        self._queryset(models_mock)
        helpers_mock.get_value_for_org.return_value = True

        output = self._run("--org", "MOE", "--send")

        self.assertEqual(
            [call.kwargs for call in task_mock.delay.call_args_list],
            [{"user_id": 2, "course_id": COURSE_ID}, {"user_id": 3, "course_id": COURSE_ID}],
        )
        self.assertIn("Queued 2 records.", output)
        helpers_mock.get_value_for_org.assert_called_once_with("MOE", "MOE_TRAINING_RECORDS_ENABLED", False)

    def test_send_refuses_a_disabled_org(self, models_mock, _builder_mock, helpers_mock, task_mock):
        """--send on an org whose flag is not true queues nothing."""
        self._queryset(models_mock)
        helpers_mock.get_value_for_org.return_value = "true"

        with self.assertRaises(CommandError):
            self._run("--org", "MOE", "--send")

        task_mock.delay.assert_not_called()

    def test_limit_and_course(self, models_mock, _builder_mock, helpers_mock, task_mock):
        """--limit stops after N to send; --course filters by the exact course."""
        queryset = self._queryset(models_mock)
        helpers_mock.get_value_for_org.return_value = True

        self._run("--org", "MOE", "--course", COURSE_ID, "--limit", "1", "--send")

        task_mock.delay.assert_called_once_with(user_id=2, course_id=COURSE_ID)
        queryset.filter.assert_any_call(course_id=COURSE_ID)

    def test_long_report_is_truncated(self, models_mock, _builder_mock, helpers_mock, task_mock):
        """The dry run lists the first rows only."""
        self._queryset(models_mock, [_certificate(10 + n, "1000000016") for n in range(25)])

        output = self._run("--org", "MOE")

        self.assertIn("25 to send", output)
        self.assertIn("... and 5 more", output)
        task_mock.delay.assert_not_called()
        helpers_mock.get_value_for_org.assert_not_called()

    def test_dates_come_from_the_learner(self, models_mock, builder_mock, helpers_mock, task_mock):
        """With the real builder: the enrollment date is the start, the certificate date the end.

        The course has no end date. User 21 enrolled before the certificate, user 22 after it
        (clamped to the certificate date), user 23 has no enrollment row.
        """
        certified = timezone.make_aware(datetime(2026, 11, 25, 9, 15))
        enrolled = {
            21: timezone.make_aware(datetime(2026, 11, 10, 8, 30)),
            22: timezone.make_aware(datetime(2026, 12, 2, 10, 0)),
            23: None,
        }
        self._queryset(models_mock, [
            _certificate(21, "1000000016", certified),
            _certificate(22, "1000000024", certified),
            _certificate(23, "1000000032", certified),
        ])
        records = {}

        def build(user, *args):
            records[user.id] = training_record_or_reason(user, *args)
            return records[user.id]

        def enrollments(user_id, course_id):  # pylint: disable=unused-argument
            queryset = MagicMock()
            queryset.values_list.return_value.first.return_value = enrolled[user_id]
            return queryset

        builder_mock.side_effect = build
        overview = SimpleNamespace(display_name="Digital Teaching", start=None, end=None, effort="12:40")
        metadata = {"program_code": "P-77", "type_of_activity": 155, "mandatory": "0", "program_approve": "1"}

        with patch(f"{PAYLOAD}.get_course_overview", return_value=overview) as overview_mock, \
                patch(f"{PAYLOAD}.get_program_metadata", return_value=metadata), \
                patch(f"{PAYLOAD}.CourseEnrollment") as enrollment_mock:
            enrollment_mock.objects.filter.side_effect = enrollments
            output = self._run("--org", "MOE")

        self.assertIn("2 to send", output)
        self.assertIn("1 skipped: missing date_start", output)
        self.assertEqual((records[21][0]["date_start"], records[21][0]["date_end"]), ("2026-11-10", "2026-11-25"))
        self.assertEqual((records[22][0]["date_start"], records[22][0]["date_end"]), ("2026-11-25", "2026-11-25"))
        self.assertEqual(records[23], (None, "missing date_start"))
        overview_mock.assert_called_once()
        self.assertEqual(enrollment_mock.objects.filter.call_count, 3)
        task_mock.delay.assert_not_called()
        helpers_mock.get_value_for_org.assert_not_called()

    def test_bad_since(self, models_mock, _builder_mock, helpers_mock, task_mock):
        """A malformed date is an error, not "everything"."""
        self._queryset(models_mock)

        with self.assertRaises(CommandError):
            self._run("--org", "MOE", "--since", "20-11-2026")

        task_mock.delay.assert_not_called()
        helpers_mock.get_value_for_org.assert_not_called()
