"""Tests for the MOE training record body builder."""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from ddt import data, ddt, unpack
from mock import patch
from opaque_keys.edx.keys import CourseKey

from eox_nelp.moe import payload
from eox_nelp.moe.payload import build_training_record, mask_national_id, training_record_or_reason

MODULE = "eox_nelp.moe.payload"
COURSE_ID = "course-v1:MOE+T101+2026"
NATIONAL_ID = "1063590648"
METADATA = {"program_code": "P-77", "type_of_activity": 155, "mandatory": "0", "program_approve": "1"}


def _user(national_id=NATIONAL_ID):
    """Learner stand-in with an ExtraInfo national ID."""
    return SimpleNamespace(id=7, extrainfo=SimpleNamespace(national_id=national_id))


def _overview(**overrides):
    """Course overview stand-in: the course starts before the learner enrolls and never ends."""
    values = {
        "display_name": "Digital Teaching",
        "start": datetime(2026, 11, 1, 6, 0, tzinfo=timezone.utc),
        "end": None,
        "effort": "12:40",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


ENROLLED = datetime(2026, 11, 10, 8, 30, tzinfo=timezone.utc)
CERTIFICATE = SimpleNamespace(modified_date=datetime(2026, 11, 25, 9, 15, tzinfo=timezone.utc))


@ddt
@patch(f"{MODULE}.get_program_metadata")
@patch(f"{MODULE}.get_course_overview")
class TrainingRecordTestCase(unittest.TestCase):
    """The body carries the owner's fixed values and the course/learner values, or is not built."""

    def setUp(self):
        """The learner enrolled on ENROLLED, unless a test says otherwise."""
        patcher = patch(f"{MODULE}.CourseEnrollment")
        self.enrollment_mock = patcher.start()
        self.addCleanup(patcher.stop)
        self._set_enrolled(ENROLLED)

    def _set_enrolled(self, created):
        """Make the enrollment lookup answer `created` (None: no enrollment row)."""
        self.enrollment_mock.objects.filter.return_value.values_list.return_value.first.return_value = created

    def _build(self, overview_mock, metadata_mock, user=None, overview=None, metadata=None):
        overview_mock.return_value = overview or _overview()
        metadata_mock.return_value = METADATA if metadata is None else metadata
        return training_record_or_reason(user or _user(), CourseKey.from_string(COURSE_ID), CERTIFICATE)

    def test_complete_record(self, overview_mock, metadata_mock):
        """Every field in snake_case with the decided values."""
        record, reason = self._build(overview_mock, metadata_mock)

        self.assertIsNone(reason)
        self.assertEqual(record, {
            "emp_type": "Teachers",
            "identity_number": NATIONAL_ID,
            "program_name": "Digital Teaching",
            "program_code": "P-77",
            "training_location": "FutureX",
            "date_start": "2026-11-10",
            "date_end": "2026-11-25",
            "trainer_type": "10",
            "type_of_activity": "التدريب - التدريب الإلكتروني",
            "duration": 13,
            "duration_type": "hour",
            "mandatory": "0",
            "program_approve": "1",
            "code": COURSE_ID,
            "completion_date": "2026-11-25",
        })
        metadata_mock.assert_called_once_with(COURSE_ID)

    def test_dates_are_the_learners_not_the_courses(self, overview_mock, metadata_mock):
        """date_start is the enrollment date and date_end the certificate date, whatever the course dates."""
        record, _ = self._build(overview_mock, metadata_mock, overview=_overview(
            start=datetime(2020, 1, 1, tzinfo=timezone.utc),
            end=datetime(2030, 1, 1, tzinfo=timezone.utc),
        ))

        self.assertEqual(record["date_start"], "2026-11-10")
        self.assertEqual(record["date_end"], "2026-11-25")
        self.assertEqual(record["date_end"], record["completion_date"])
        self.enrollment_mock.objects.filter.assert_called_once_with(
            user_id=7, course_id=CourseKey.from_string(COURSE_ID),
        )
        self.enrollment_mock.objects.filter.return_value.values_list.assert_called_once_with("created", flat=True)

    def test_course_without_dates_is_sent(self, overview_mock, metadata_mock):
        """A course with no start and no end date still sends: the dates are the learner's."""
        record, reason = self._build(overview_mock, metadata_mock, overview=_overview(start=None, end=None))

        self.assertIsNone(reason)
        self.assertEqual((record["date_start"], record["date_end"]), ("2026-11-10", "2026-11-25"))

    def test_no_enrollment(self, overview_mock, metadata_mock):
        """No enrollment row -> no date_start, and the course start is not used in its place."""
        self._set_enrolled(None)

        record, reason = self._build(overview_mock, metadata_mock)

        self.assertIsNone(record)
        self.assertEqual(reason, "missing date_start")

    def test_enrollment_after_certificate_is_clamped(self, overview_mock, metadata_mock):
        """A learner enrolled (again) after the certificate date starts on the certificate date."""
        self._set_enrolled(datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc))

        record, reason = self._build(overview_mock, metadata_mock)

        self.assertIsNone(reason)
        self.assertEqual(record["date_start"], "2026-11-25")
        self.assertEqual(record["date_end"], "2026-11-25")

    def test_camel_case_is_one_switch(self, overview_mock, metadata_mock):
        """Flipping PAYLOAD_KEY_STYLE renames every key to MOE's camelCase, values unchanged."""
        with patch.object(payload, "PAYLOAD_KEY_STYLE", "camelCase"):
            record, _ = self._build(overview_mock, metadata_mock)

        self.assertEqual(sorted(record), sorted([
            "empType", "identityNumber", "programName", "programCode", "trainingLocation", "dateStart",
            "dateEnd", "trainerType", "typeOfActivity", "duration", "durationType", "mandatory",
            "programApprove", "code", "completionDate",
        ]))
        self.assertEqual(record["identityNumber"], NATIONAL_ID)

    def test_arabic_indic_national_id_is_normalized(self, overview_mock, metadata_mock):
        """Arabic-Indic digits are sent as ASCII."""
        record, _ = self._build(overview_mock, metadata_mock, user=_user("١٠٦٣٥٩٠٦٤٨"))

        self.assertEqual(record["identity_number"], NATIONAL_ID)

    @data(None, "", "123456789", "3063590648", "abc")
    def test_invalid_national_id(self, national_id, overview_mock, metadata_mock):
        """No valid national ID, no record, and the course is not even read."""
        record, reason = self._build(overview_mock, metadata_mock, user=_user(national_id))

        self.assertIsNone(record)
        self.assertEqual(reason, "invalid national_id")
        overview_mock.assert_not_called()

    def test_no_extrainfo(self, overview_mock, metadata_mock):
        """A learner without ExtraInfo is skipped."""
        record, reason = self._build(overview_mock, metadata_mock, user=SimpleNamespace(id=7))

        self.assertIsNone(record)
        self.assertEqual(reason, "invalid national_id")

    @data(
        ({"effort": None}, {}, "missing duration"),
        ({"effort": "0:20"}, {}, "missing duration"),
        ({"effort": "about a week"}, {}, "missing duration"),
        ({"display_name": ""}, {}, "missing program_name"),
        ({}, {"program_code": ""}, "missing program_code"),
        ({}, {"type_of_activity": 999}, "missing type_of_activity"),
        ({}, {"type_of_activity": "x"}, "missing type_of_activity"),
        ({}, {"mandatory": None}, "missing mandatory"),
        ({}, {"program_approve": None}, "missing program_approve"),
    )
    @unpack
    def test_missing_value(self, overview_changes, metadata_changes, expected, overview_mock, metadata_mock):
        """Any required value missing -> no record, with the field named."""
        record, reason = self._build(
            overview_mock,
            metadata_mock,
            overview=_overview(**overview_changes),
            metadata={**METADATA, **metadata_changes},
        )

        self.assertIsNone(record)
        self.assertEqual(reason, expected)

    def test_type_of_activity_as_string(self, overview_mock, metadata_mock):
        """A numeric string id maps like the int."""
        record, _ = self._build(overview_mock, metadata_mock, metadata={**METADATA, "type_of_activity": "135"})

        self.assertEqual(record["type_of_activity"], "التدريب - التدريب المباشر")

    def test_no_metadata_lists_every_missing_field(self, overview_mock, metadata_mock):
        """A course with no program_metadata_v1 names all four metadata fields and the activity."""
        _, reason = self._build(overview_mock, metadata_mock, metadata={})

        self.assertEqual(reason, "missing program_code,type_of_activity,mandatory,program_approve")

    def test_unreadable_course(self, overview_mock, metadata_mock):
        """Overview or metadata lookups that raise are treated as missing values, not crashes."""
        overview_mock.side_effect = Exception("not found")
        metadata_mock.side_effect = AttributeError("no course")

        record, reason = training_record_or_reason(_user(), CourseKey.from_string(COURSE_ID), CERTIFICATE)

        self.assertIsNone(record)
        self.assertEqual(
            reason, "missing program_name,program_code,type_of_activity,duration,mandatory,program_approve",
        )

    def test_no_certificate_date(self, overview_mock, metadata_mock):
        """A certificate without a date has no end of learning and is skipped."""
        overview_mock.return_value = _overview()
        metadata_mock.return_value = METADATA

        record, reason = training_record_or_reason(
            _user(), CourseKey.from_string(COURSE_ID), SimpleNamespace(modified_date=None),
        )

        self.assertIsNone(record)
        self.assertEqual(reason, "missing date_end,completion_date")

    def test_course_cache_reads_course_once(self, overview_mock, metadata_mock):
        """With a cache, course values are read once for many learners; the enrollment is read per learner."""
        overview_mock.return_value = _overview()
        metadata_mock.return_value = METADATA
        cache = {}

        for _ in range(3):
            training_record_or_reason(_user(), CourseKey.from_string(COURSE_ID), CERTIFICATE, cache)

        overview_mock.assert_called_once()
        metadata_mock.assert_called_once()
        self.assertEqual(self.enrollment_mock.objects.filter.call_count, 3)

    def test_build_logs_one_line_on_skip(self, overview_mock, metadata_mock):
        """build_training_record returns None and logs course, user id and reason, never the ID."""
        overview_mock.return_value = _overview(effort=None)
        metadata_mock.return_value = METADATA

        with self.assertLogs(MODULE, level="INFO") as logs:
            record = build_training_record(_user(), CourseKey.from_string(COURSE_ID), CERTIFICATE)

        self.assertIsNone(record)
        self.assertEqual(logs.output, [
            f"INFO:{MODULE}:moe_training skipped course={COURSE_ID} user=7 reason=missing duration",
        ])

    def test_build_returns_record(self, overview_mock, metadata_mock):
        """build_training_record returns the body when complete."""
        overview_mock.return_value = _overview()
        metadata_mock.return_value = METADATA

        record = build_training_record(_user(), CourseKey.from_string(COURSE_ID), CERTIFICATE)

        self.assertEqual(record["code"], COURSE_ID)


class MaskNationalIdTestCase(unittest.TestCase):
    """Logs keep the last 4 digits only."""

    def test_mask(self):
        """Only the last 4 digits are kept."""
        self.assertEqual(mask_national_id(NATIONAL_ID), "******0648")
        self.assertEqual(mask_national_id(None), "******")
