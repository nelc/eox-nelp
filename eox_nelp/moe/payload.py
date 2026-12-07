"""Build the training record body pushed to the MOE training records API.

The values come from the course overview, the course's `program_metadata_v1`, the
learner's national ID and the certificate. A record missing any of them is not sent:
MOE keeps one record per (national ID, program name) and has no delete, so an
incomplete record cannot be fixed later.

Functions:
    mask_national_id: Masked national ID for logs.
    get_national_id: The learner's normalized national ID.
    training_record_or_reason: The body, or why it cannot be built.
    build_training_record: The body, or None after logging why.
"""
import logging

from eox_nelp.edxapp_wrapper.enrollment_api import get_course_overview
from eox_nelp.programs.api.v1.constants import TYPES_OF_ACTIVITY_MAPPING
from eox_nelp.programs.api.v1.utils import convert_to_isoformat, get_program_metadata, hms_to_int
from eox_nelp.utils import is_valid_national_id, normalize_national_id

logger = logging.getLogger(__name__)

# The gateway validates snake_case (verified 2026-12-07: a camelCase body is answered
# 400 "'emp_type' is required") and maps to MOE's camelCase itself. Set this to
# "camelCase" to send MOE's own names instead; nothing else changes.
PAYLOAD_KEY_STYLE = "snake_case"

EMP_TYPE = "Teachers"
TRAINING_LOCATION = "FutureX"
TRAINER_TYPE = "10"
DURATION_TYPE = "hour"
DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"


def mask_national_id(national_id):
    """Keep only the last 4 digits of a national ID, for logs."""
    return f"******{str(national_id or '')[-4:]}"


def _wire_key(name):
    """Return the body key of a snake_case field name in PAYLOAD_KEY_STYLE."""
    if PAYLOAD_KEY_STYLE != "camelCase":
        return name

    head, *rest = name.split("_")

    return head + "".join(part.capitalize() for part in rest)


def _date(value):
    """`YYYY-MM-DD` of a datetime, or None."""
    return convert_to_isoformat(value.strftime(DATE_FORMAT)) if value else None


def _activity_label(type_of_activity):
    """Arabic label of a type_of_activity id (stored as int or numeric string), or None."""
    try:
        return TYPES_OF_ACTIVITY_MAPPING.get(int(type_of_activity))
    except (TypeError, ValueError):
        return None


def get_national_id(user):
    """The learner's normalized national ID from ExtraInfo, or "" when there is none."""
    extra_info = getattr(user, "extrainfo", None)

    return normalize_national_id(getattr(extra_info, "national_id", None))


def _course_values(course_key, course_cache):
    """Course-level fields, read once per course when a cache dict is given."""
    course_id = str(course_key)

    if course_cache is not None and course_id in course_cache:
        return course_cache[course_id]

    try:
        overview = get_course_overview(course_key)
    except Exception:  # pylint: disable=broad-except
        overview = None

    try:
        metadata = get_program_metadata(course_id) or {}
    except Exception:  # pylint: disable=broad-except
        metadata = {}

    values = {
        "program_name": getattr(overview, "display_name", None),
        "program_code": metadata.get("program_code"),
        "date_start": _date(getattr(overview, "start", None)),
        "date_end": _date(getattr(overview, "end", None)),
        "type_of_activity": _activity_label(metadata.get("type_of_activity")),
        # A zero-hour duration (e.g. "0:20" rounds to 0) is not a usable value.
        "duration": hms_to_int(getattr(overview, "effort", None)) or None,
        "mandatory": metadata.get("mandatory"),
        "program_approve": metadata.get("program_approve"),
    }

    if course_cache is not None:
        course_cache[course_id] = values

    return values


def training_record_or_reason(user, course_key, certificate, course_cache=None):
    """Build the record body, or explain why it cannot be built.

    Args:
        user (User): The certified learner.
        course_key (CourseKey): The course.
        certificate (GeneratedCertificate): The learner's downloadable certificate.
        course_cache (dict): Optional, reuses course-level values across learners.

    Returns:
        tuple: (body, None) when complete, else (None, reason).
    """
    national_id = get_national_id(user)

    if not is_valid_national_id(national_id):
        return None, "invalid national_id"

    course = _course_values(course_key, course_cache)
    values = {
        "emp_type": EMP_TYPE,
        "identity_number": national_id,
        "program_name": course["program_name"],
        "program_code": course["program_code"],
        "training_location": TRAINING_LOCATION,
        "date_start": course["date_start"],
        "date_end": course["date_end"],
        "trainer_type": TRAINER_TYPE,
        "type_of_activity": course["type_of_activity"],
        "duration": course["duration"],
        "duration_type": DURATION_TYPE,
        "mandatory": course["mandatory"],
        "program_approve": course["program_approve"],
        "code": str(course_key),
        "completion_date": _date(getattr(certificate, "modified_date", None)),
    }
    # `mandatory` may legitimately be "0", so only None and "" count as missing.
    missing = [name for name, value in values.items() if value is None or value == ""]

    if missing:
        return None, f"missing {','.join(missing)}"

    return {_wire_key(name): value for name, value in values.items()}, None


def build_training_record(user, course_key, certificate):
    """Build the record body, or log one line saying why not and return None."""
    record, reason = training_record_or_reason(user, course_key, certificate)

    if record is None:
        logger.info("moe_training skipped course=%s user=%s reason=%s", course_key, user.id, reason)

    return record
