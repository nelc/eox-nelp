"""Push completed trainings to the MOE (Ministry of Education) training records API.

tasks:
    push_moe_training_record: Send one learner's completed course as a training record.
"""
import json
import logging
import re
from datetime import timedelta

from celery import current_task, shared_task
from django.contrib.auth import get_user_model
from django.db.models import F, Q
from django.utils import timezone
from nelc_api_clients.clients.moe_training import MOETrainingApiClient
from opaque_keys.edx.keys import CourseKey

from eox_nelp.edxapp_wrapper.learner_emails import get_downloadable_certificate
from eox_nelp.edxapp_wrapper.site_configuration import configuration_helpers
from eox_nelp.moe.exceptions import MOETrainingRecordError
from eox_nelp.moe.models import MOETrainingRecordDelivery
from eox_nelp.moe.payload import build_training_record, get_national_id, mask_national_id

logger = logging.getLogger(__name__)
User = get_user_model()

ENABLED_KEY = "MOE_TRAINING_RECORDS_ENABLED"
# Tenant keys of the gateway connection, read for the course's org: key -> client argument.
CONNECTION_KEYS = {
    "MOE_TRAINING_API_BASE_URL": "base_url",
    "MOE_TRAINING_CLIENT_ID": "client_id",
    "MOE_TRAINING_CLIENT_SECRET": "client_secret",
}
ACKNOWLEDGED = "acknowledged"
REJECTED = "rejected"
RETRY = "retry"
# 4xx answers that say nothing about the record itself (token, timeout, throttling).
RETRYABLE_CLIENT_ERRORS = frozenset({401, 408, 429})
STATUS_IN_MESSAGE = re.compile(r"status (\d{3})")
# A non-retry send of an unacknowledged record waits this long after the last claim,
# so parallel certificate events within it collapse into one send.
CLAIM_WINDOW = timedelta(minutes=10)
LAST_RESPONSE_MAX_LENGTH = 1000


def get_moe_connection(org):
    """Return the client arguments of the org's tenant, or None when it must not send.

    Everything is read per org (`get_value_for_org`), not from `settings`, so a Celery
    worker or a management command needs no bound tenant.
    """
    if configuration_helpers.get_value_for_org(org, ENABLED_KEY, False) is not True:
        logger.info("moe_training skipped org=%s reason=%s is not true", org, ENABLED_KEY)
        return None

    connection = {
        argument: configuration_helpers.get_value_for_org(org, key, None)
        for key, argument in CONNECTION_KEYS.items()
    }
    missing = [key for key, argument in CONNECTION_KEYS.items() if not connection[argument]]

    if missing:
        logger.error("moe_training not sent org=%s reason=missing %s", org, ",".join(missing))
        return None

    return connection


def classify_response(response):
    """Map a client answer to (outcome, HTTP status code or None).

    The client returns the JSON body on 2xx and `{"error": True, "message": "Invalid
    response with status <code>"}` otherwise. This is the only place an answer is
    mapped to an outcome:
        ACKNOWLEDGED: `data.submitted` is true, or `status` is "true".
        REJECTED: a 4xx about the record itself, or `status` "false"; retrying the same
            body cannot succeed (a duplicate is answered this way too).
        RETRY: 5xx, 401/408/429, or anything not understood.
    """
    if not isinstance(response, dict):
        return RETRY, None

    if response.get("error") is True:
        match = STATUS_IN_MESSAGE.search(str(response.get("message", "")))
        code = int(match.group(1)) if match else None

        if code and 400 <= code < 500 and code not in RETRYABLE_CLIENT_ERRORS:
            return REJECTED, code

        return RETRY, code

    data = response.get("data")
    status = str(response.get("status", "")).lower()

    if (isinstance(data, dict) and data.get("submitted") is True) or status == "true":
        return ACKNOWLEDGED, None

    if status == "false":
        return REJECTED, None

    return RETRY, None


def _get_delivery(national_id, course_id, user):
    """Return the ledger row of a record, creating it when new.

    Bookkeeping must never stop a delivery, so a database failure is logged and None
    returned, which makes the caller send unconditionally (MOE rejects duplicates).
    """
    try:
        delivery, _ = MOETrainingRecordDelivery.objects.get_or_create(  # pylint: disable=no-member
            national_id=national_id,
            course_id=course_id,
            defaults={"user": user},
        )

        return delivery
    except Exception:  # pylint: disable=broad-except
        logger.exception(
            "Could not read the MOE delivery record for course_id=%s, national_id=%s.",
            course_id,
            mask_national_id(national_id),
        )

        return None


def _claim_delivery(delivery, is_retry):
    """Take the right to send a record, so only one of several parallel sends proceeds.

    One conditional UPDATE: the database lets exactly one copy change the row. An
    acknowledged record can never be claimed. A Celery retry of the copy holding the
    claim skips the window check, since it is the same send.

    Returns:
        bool: Whether this call may send the record.
    """
    if delivery is None:
        return True

    now = timezone.now()
    due = Q() if is_retry else Q(attempts=0) | Q(updated_at__lte=now - CLAIM_WINDOW)

    try:
        return bool(
            MOETrainingRecordDelivery.objects.filter(  # pylint: disable=no-member
                due,
                pk=delivery.pk,
                acknowledged=False,
            ).update(attempts=F("attempts") + 1, updated_at=now)
        )
    except Exception:  # pylint: disable=broad-except
        logger.exception(
            "Could not claim the MOE delivery record for course_id=%s, national_id=%s.",
            delivery.course_id,
            mask_national_id(delivery.national_id),
        )

        return True


def _describe(response, national_id):
    """The answer as stored and logged: the client message on errors, else the JSON, never the full ID."""
    if isinstance(response, dict) and response.get("error") is True:
        text = str(response.get("message", ""))
    else:
        text = json.dumps(response, ensure_ascii=False, default=str)

    return text.replace(national_id, mask_national_id(national_id))[:LAST_RESPONSE_MAX_LENGTH]


def _record_delivery(delivery, outcome, status_code, description):
    """Store the outcome of a send; `acknowledged` only ever goes from False to True."""
    if delivery is None:
        return

    values = {
        "last_status_code": None if status_code is None else str(status_code),
        "last_response": description,
    }

    if outcome == ACKNOWLEDGED:
        values.update(acknowledged=True, acknowledged_at=timezone.now())

    try:
        MOETrainingRecordDelivery.objects.filter(  # pylint: disable=no-member
            pk=delivery.pk,
            acknowledged=False,
        ).update(**values)
    except Exception:  # pylint: disable=broad-except
        logger.exception(
            "Could not record the MOE delivery outcome for course_id=%s, national_id=%s.",
            delivery.course_id,
            mask_national_id(delivery.national_id),
        )


def _prepare(user_id, course_id):
    """Return (connection, user, record) when there is something to send, else None (reason logged)."""
    course_key = CourseKey.from_string(course_id)
    connection = get_moe_connection(course_key.org)

    if connection is None:
        return None

    user = User.objects.get(id=user_id)
    certificate = get_downloadable_certificate(user_id, course_key)

    if certificate is None:
        logger.info("moe_training skipped course=%s user=%s reason=no downloadable certificate", course_id, user_id)
        return None

    record = build_training_record(user, course_key, certificate)

    return None if record is None else (connection, user, record)


def _send(connection, record, national_id):
    """Call the gateway; returns (outcome, status_code, description)."""
    response = MOETrainingApiClient(**connection).push_training_record(record)
    outcome, status_code = classify_response(response)

    return outcome, status_code, _describe(response, national_id)


@shared_task(autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, max_retries=3)
def push_moe_training_record(user_id, course_id):
    """Push one learner's completed course to the MOE training records API.

    Gated per org by MOE_TRAINING_RECORDS_ENABLED. A record that cannot be built is
    skipped. Each send first claims its ledger row, so an acknowledged record is never
    sent again and parallel copies send once. A rejection is recorded and not retried;
    a transient failure raises, so Celery retries it.

    Arguments:
        user_id (int): The certified learner.
        course_id (str): Unique course identifier.

    Raises:
        MOETrainingRecordError: When the answer may change on a retry.
    """
    prepared = _prepare(user_id, course_id)

    if prepared is None:
        return

    connection, user, record = prepared
    national_id = get_national_id(user)
    masked = mask_national_id(national_id)
    delivery = _get_delivery(national_id, course_id, user)
    is_retry = bool(getattr(getattr(current_task, "request", None), "retries", 0))

    if not _claim_delivery(delivery, is_retry):
        logger.info("moe_training skipped course=%s national_id=%s reason=acknowledged or in flight", course_id, masked)
        return

    try:
        outcome, status_code, description = _send(connection, record, national_id)
    except Exception as error:
        _record_delivery(delivery, RETRY, None, repr(error)[:LAST_RESPONSE_MAX_LENGTH])
        raise

    _record_delivery(delivery, outcome, status_code, description)

    if outcome == ACKNOWLEDGED:
        logger.info("moe_training acknowledged course=%s national_id=%s", course_id, masked)
        return

    if outcome == REJECTED:
        logger.error(
            "moe_training rejected course=%s national_id=%s status=%s response=%s",
            course_id, masked, status_code, description,
        )
        return

    logger.error(
        "moe_training failed course=%s national_id=%s status=%s response=%s",
        course_id, masked, status_code, description,
    )

    raise MOETrainingRecordError(
        f"The training record was not accepted for course_id={course_id}, national_id={masked}."
    )
