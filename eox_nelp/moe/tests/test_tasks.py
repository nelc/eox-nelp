"""Tests for the MOE training record push task.

Classes:
    ClassifyResponseTestCase: Answer -> outcome mapping.
    GetMoeConnectionTestCase: Tenant gating and connection keys.
    PushMoeTrainingRecordTestCase: The task end to end with a mocked client.
    MoeDeliveryClaimTestCase: Parallel sends and the acknowledgement invariant.
"""
from datetime import timedelta

from custom_reg_form.models import ExtraInfo
from ddt import data, ddt, unpack
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from mock import Mock, patch
from requests.exceptions import ConnectionError as RequestsConnectionError

from eox_nelp.moe import tasks
from eox_nelp.moe.exceptions import MOETrainingRecordError
from eox_nelp.moe.models import MOETrainingRecordDelivery
from eox_nelp.moe.tasks import (
    ACKNOWLEDGED,
    REJECTED,
    RETRY,
    _claim_delivery,
    _get_delivery,
    _record_delivery,
    classify_response,
    get_moe_connection,
    push_moe_training_record,
)

User = get_user_model()
MODULE = "eox_nelp.moe.tasks"
COURSE_ID = "course-v1:MOE+T101+2026"
NATIONAL_ID = "1063590648"
TENANT = {
    "MOE_TRAINING_RECORDS_ENABLED": True,
    "MOE_TRAINING_API_BASE_URL": "https://api.example.test",
    "MOE_TRAINING_CLIENT_ID": "client-id",
    "MOE_TRAINING_CLIENT_SECRET": "client-secret",
}
SUBMITTED = {"status": "true", "data": {"submitted": True}}


def _tenant(values=None):
    """`get_value_for_org` side effect serving the given tenant values."""
    values = TENANT if values is None else values
    return lambda org, key, default=None: values.get(key, default)


def _error(code):
    """The client's answer to a non-2xx response."""
    return {"error": True, "message": f"Invalid response with status {code}"}


@ddt
class ClassifyResponseTestCase(TestCase):
    """Every answer shape maps to exactly one outcome."""

    @data(
        (SUBMITTED, ACKNOWLEDGED, None),
        ({"data": {"submitted": True}}, ACKNOWLEDGED, None),
        ({"status": "true"}, ACKNOWLEDGED, None),
        ({"status": True}, ACKNOWLEDGED, None),
        ({"status": "false", "error": "duplicate"}, REJECTED, None),
        (_error(400), REJECTED, 400),
        (_error(404), REJECTED, 404),
        (_error(409), REJECTED, 409),
        (_error(422), REJECTED, 422),
        (_error(401), RETRY, 401),
        (_error(408), RETRY, 408),
        (_error(429), RETRY, 429),
        (_error(500), RETRY, 500),
        (_error(503), RETRY, 503),
        ({"error": True, "message": "something else"}, RETRY, None),
        ({"data": {"submitted": False}}, RETRY, None),
        ({"data": {"submitted": "true"}}, RETRY, None),
        ({}, RETRY, None),
        (None, RETRY, None),
        ("text", RETRY, None),
    )
    @unpack
    def test_classify(self, response, outcome, status_code):
        """The documented mapping."""
        self.assertEqual(classify_response(response), (outcome, status_code))


@ddt
@patch(f"{MODULE}.configuration_helpers")
class GetMoeConnectionTestCase(TestCase):
    """Only an org whose tenant sets the flag to exactly True, with all keys, may send."""

    def test_connection(self, helpers_mock):
        """All keys present -> the client arguments, read for the org."""
        helpers_mock.get_value_for_org.side_effect = _tenant()

        self.assertEqual(get_moe_connection("MOE"), {
            "base_url": "https://api.example.test",
            "client_id": "client-id",
            "client_secret": "client-secret",
        })
        helpers_mock.get_value_for_org.assert_any_call("MOE", "MOE_TRAINING_RECORDS_ENABLED", False)

    @data(False, None, "true", 1)
    def test_only_a_real_true_enables(self, value, helpers_mock):
        """A string "true" or 1 is not enabled."""
        helpers_mock.get_value_for_org.side_effect = _tenant({**TENANT, "MOE_TRAINING_RECORDS_ENABLED": value})

        self.assertIsNone(get_moe_connection("MOE"))

    @data("MOE_TRAINING_API_BASE_URL", "MOE_TRAINING_CLIENT_ID", "MOE_TRAINING_CLIENT_SECRET")
    def test_missing_key_is_logged_without_values(self, key, helpers_mock):
        """A missing key stops the send and names the key, never a value."""
        helpers_mock.get_value_for_org.side_effect = _tenant({**TENANT, key: ""})

        with self.assertLogs(MODULE, level="ERROR") as logs:
            self.assertIsNone(get_moe_connection("MOE"))

        self.assertIn(key, logs.output[0])
        self.assertNotIn("client-secret", logs.output[0])


@patch(f"{MODULE}.MOETrainingApiClient")
@patch(f"{MODULE}.build_training_record")
@patch(f"{MODULE}.get_downloadable_certificate")
@patch(f"{MODULE}.configuration_helpers")
class PushMoeTrainingRecordTestCase(TestCase):
    """The task sends once, records the outcome, and retries only transient failures."""

    def setUp(self):
        """A learner with a valid national ID."""
        self.user = User.objects.create(username="teacher")
        ExtraInfo.objects.create(user=self.user, national_id=NATIONAL_ID)  # pylint: disable=no-member
        self.record = {"identity_number": NATIONAL_ID, "code": COURSE_ID}

    def _arrange(self, helpers_mock, certificate_mock, build_mock, client_mock, response=None):
        helpers_mock.get_value_for_org.side_effect = _tenant()
        certificate_mock.return_value = Mock()
        build_mock.return_value = self.record
        client_mock.return_value.push_training_record.return_value = (
            SUBMITTED if response is None else response
        )
        return client_mock.return_value.push_training_record

    def _delivery(self):
        return MOETrainingRecordDelivery.objects.get(  # pylint: disable=no-member
            national_id=NATIONAL_ID, course_id=COURSE_ID,
        )

    def test_acknowledged(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A submitted answer acknowledges the ledger row; the client gets the tenant's keys."""
        push = self._arrange(helpers_mock, certificate_mock, build_mock, client_mock)

        with self.assertLogs(MODULE, level="INFO") as logs:
            push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        client_mock.assert_called_once_with(
            base_url="https://api.example.test", client_id="client-id", client_secret="client-secret",
        )
        push.assert_called_once_with(self.record)
        delivery = self._delivery()
        self.assertTrue(delivery.acknowledged)
        self.assertIsNotNone(delivery.acknowledged_at)
        self.assertEqual(delivery.attempts, 1)
        self.assertEqual(delivery.user, self.user)
        self.assertNotIn(NATIONAL_ID, "".join(logs.output))
        self.assertIn("******0648", "".join(logs.output))

    def test_acknowledged_record_is_never_sent_again(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A second event for the same learner and course sends nothing."""
        push = self._arrange(helpers_mock, certificate_mock, build_mock, client_mock)

        push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)
        MOETrainingRecordDelivery.objects.update(  # pylint: disable=no-member
            updated_at=timezone.now() - timedelta(days=1),
        )
        push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        push.assert_called_once()

    def test_rejection_is_recorded_and_not_retried(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A 400 is stored with the client's message and does not raise."""
        self._arrange(helpers_mock, certificate_mock, build_mock, client_mock, response=_error(400))

        with self.assertLogs(MODULE, level="ERROR"):
            push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        delivery = self._delivery()
        self.assertFalse(delivery.acknowledged)
        self.assertEqual(delivery.last_status_code, "400")
        self.assertEqual(delivery.last_response, "Invalid response with status 400")

    def test_transient_failure_raises_for_retry(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A 503 is recorded and raised, so Celery retries it."""
        self._arrange(helpers_mock, certificate_mock, build_mock, client_mock, response=_error(503))

        with self.assertLogs(MODULE, level="ERROR"):
            with self.assertRaises(MOETrainingRecordError):
                push_moe_training_record.run(user_id=self.user.id, course_id=COURSE_ID)

        self.assertEqual(self._delivery().last_status_code, "503")

    def test_network_error_is_recorded_and_raised(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A client exception is stored on the row and re-raised for the retry."""
        push = self._arrange(helpers_mock, certificate_mock, build_mock, client_mock)
        push.side_effect = RequestsConnectionError("boom")

        with self.assertRaises(RequestsConnectionError):
            push_moe_training_record.run(user_id=self.user.id, course_id=COURSE_ID)

        delivery = self._delivery()
        self.assertFalse(delivery.acknowledged)
        self.assertIn("boom", delivery.last_response)

    def test_response_echoing_the_id_is_masked(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A body that echoes the national ID is stored and logged masked."""
        self._arrange(
            helpers_mock, certificate_mock, build_mock, client_mock,
            response={"status": "false", "error": f"duplicate {NATIONAL_ID}"},
        )

        with self.assertLogs(MODULE, level="ERROR") as logs:
            push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        self.assertNotIn(NATIONAL_ID, self._delivery().last_response)
        self.assertNotIn(NATIONAL_ID, "".join(logs.output))

    def test_retry_skips_the_claim_window(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A Celery retry of a send just claimed is still sent."""
        push = self._arrange(helpers_mock, certificate_mock, build_mock, client_mock)
        MOETrainingRecordDelivery.objects.create(  # pylint: disable=no-member
            national_id=NATIONAL_ID, course_id=COURSE_ID, attempts=1,
        )

        with patch(f"{MODULE}.current_task") as current_task_mock:
            current_task_mock.request.retries = 1
            push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        push.assert_called_once()

    def test_send_in_flight_is_not_doubled(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A fresh event inside the claim window of an unacknowledged send skips."""
        push = self._arrange(helpers_mock, certificate_mock, build_mock, client_mock)
        MOETrainingRecordDelivery.objects.create(  # pylint: disable=no-member
            national_id=NATIONAL_ID, course_id=COURSE_ID, attempts=1,
        )

        push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        push.assert_not_called()

    def test_disabled_tenant_sends_nothing(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """Flag off -> no certificate lookup, no row, no call."""
        self._arrange(helpers_mock, certificate_mock, build_mock, client_mock)
        helpers_mock.get_value_for_org.side_effect = _tenant({})

        push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        certificate_mock.assert_not_called()
        client_mock.assert_not_called()
        self.assertFalse(MOETrainingRecordDelivery.objects.exists())  # pylint: disable=no-member

    def test_no_certificate_sends_nothing(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """A revoked or missing certificate is skipped with a log line."""
        self._arrange(helpers_mock, certificate_mock, build_mock, client_mock)
        certificate_mock.return_value = None

        with self.assertLogs(MODULE, level="INFO") as logs:
            push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        build_mock.assert_not_called()
        client_mock.assert_not_called()
        self.assertIn("no downloadable certificate", logs.output[0])

    def test_incomplete_record_sends_nothing(self, helpers_mock, certificate_mock, build_mock, client_mock):
        """The builder's None (reason already logged) means no row and no call."""
        self._arrange(helpers_mock, certificate_mock, build_mock, client_mock)
        build_mock.return_value = None

        push_moe_training_record(user_id=self.user.id, course_id=COURSE_ID)

        client_mock.assert_not_called()
        self.assertFalse(MOETrainingRecordDelivery.objects.exists())  # pylint: disable=no-member


class MoeDeliveryClaimTestCase(TestCase):
    """Parallel sends claim once, and an acknowledgement is never undone."""

    def setUp(self):
        """One fresh ledger row."""
        self.delivery = _get_delivery(NATIONAL_ID, COURSE_ID, None)

    def test_only_one_parallel_send_claims(self):
        """Two copies of the same event: the first claims, the second does not."""
        self.assertTrue(_claim_delivery(self.delivery, is_retry=False))
        self.assertFalse(_claim_delivery(self.delivery, is_retry=False))

    def test_unacknowledged_row_is_claimable_after_the_window(self):
        """A replay after the window sends an unacknowledged record again."""
        _claim_delivery(self.delivery, is_retry=False)
        MOETrainingRecordDelivery.objects.update(  # pylint: disable=no-member
            updated_at=timezone.now() - tasks.CLAIM_WINDOW - timedelta(seconds=1),
        )

        self.assertTrue(_claim_delivery(self.delivery, is_retry=False))

    def test_acknowledged_row_cannot_be_claimed_by_a_retry(self):
        """Even a retry cannot claim an acknowledged record."""
        _record_delivery(self.delivery, ACKNOWLEDGED, None, "{}")

        self.assertFalse(_claim_delivery(self.delivery, is_retry=True))

    def test_rejection_after_acknowledgement_does_not_undo_it(self):
        """A later rejection leaves the acknowledgement and its response in place."""
        _record_delivery(self.delivery, ACKNOWLEDGED, None, "ok")
        _record_delivery(self.delivery, REJECTED, 400, "duplicate")

        self.delivery.refresh_from_db()
        self.assertTrue(self.delivery.acknowledged)
        self.assertEqual(self.delivery.last_response, "ok")

    def test_missing_row_still_sends(self):
        """Without a ledger row (bookkeeping failed) the send goes ahead."""
        self.assertTrue(_claim_delivery(None, is_retry=False))
        _record_delivery(None, ACKNOWLEDGED, None, "ok")

    def test_bookkeeping_failures_are_swallowed(self):
        """Database errors in the ledger are logged and never stop a delivery."""
        broken = Mock(side_effect=Exception("db down"))

        with patch.object(MOETrainingRecordDelivery.objects, "get_or_create", broken):  # pylint: disable=no-member
            with self.assertLogs(MODULE, level="ERROR"):
                self.assertIsNone(_get_delivery(NATIONAL_ID, COURSE_ID, None))

        with patch.object(MOETrainingRecordDelivery.objects, "filter", broken):  # pylint: disable=no-member
            with self.assertLogs(MODULE, level="ERROR"):
                self.assertTrue(_claim_delivery(self.delivery, is_retry=False))
                _record_delivery(self.delivery, ACKNOWLEDGED, None, "ok")


class MoeDeliveryModelTestCase(TestCase):
    """The row prints without the full national ID."""

    def test_str_masks_the_national_id(self):
        """Only the last 4 digits show."""
        delivery = MOETrainingRecordDelivery(national_id=NATIONAL_ID, course_id=COURSE_ID)

        self.assertEqual(
            str(delivery),
            f"MOE delivery national_id=******0648 course_id={COURSE_ID} acknowledged=False",
        )
