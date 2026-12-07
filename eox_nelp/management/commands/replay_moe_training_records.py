"""Management command to find certificates whose training record MOE has never
acknowledged, and optionally send them.

It is the backfill for certificates issued before the push existed, and the replay
for any send lost since. Certificates are the durable evidence that a learner
completed a course, so they are the source, not the delivery ledger.

The default is a report. `--send` is required to put any traffic on the MOE API, and
then only when the org's tenant has MOE_TRAINING_RECORDS_ENABLED set to true.

To run it use:
`./manage lms replay_moe_training_records --org <org> [--since YYYY-MM-DD] [--course <id>] [--limit N] [--send]`.
"""
import logging
from collections import Counter
from datetime import datetime

from django.core.management import BaseCommand, CommandError
from django.utils import timezone
from opaque_keys.edx.keys import CourseKey

from eox_nelp.edxapp_wrapper.certificates import models as certificates_models
from eox_nelp.edxapp_wrapper.site_configuration import configuration_helpers
from eox_nelp.moe.models import MOETrainingRecordDelivery
from eox_nelp.moe.payload import get_national_id, training_record_or_reason
from eox_nelp.moe.tasks import ENABLED_KEY, push_moe_training_record

logger = logging.getLogger(__name__)
SHOWN_ROWS = 20


def _since(value):
    """Parse `YYYY-MM-DD` into an aware datetime at the start of that day."""
    try:
        return timezone.make_aware(datetime.strptime(value, "%Y-%m-%d"))
    except ValueError as error:
        raise CommandError(f"--since must be YYYY-MM-DD, got {value!r}") from error


class Command(BaseCommand):
    """Report, and optionally send, MOE training records never acknowledged."""
    help = "Find downloadable certificates with no acknowledged MOE training record and optionally send them."

    def add_arguments(self, parser):
        """Add the command arguments."""
        parser.add_argument("--org", required=True, help="Course organization to scope the replay to.")
        parser.add_argument(
            "--since",
            type=_since,
            help="Only certificates last modified on or after YYYY-MM-DD (the completion_date sent).",
        )
        parser.add_argument("--course", help="Restrict to a single course id.")
        parser.add_argument("--limit", type=int, help="Stop after this many records to send.")
        parser.add_argument("--send", action="store_true", help="Actually send. Without it the command only reports.")

    def handle(self, *args, **options):
        """Report the backlog and, with --send, queue it."""
        org = options["org"]
        report = self.collect(org, options["since"], options["course"], options["limit"])
        pending = report["to_send"]

        self.stdout.write(f"{len(pending)} to send ({report['retried']} of them sent before without acknowledgement).")
        self.stdout.write(f"{report['acknowledged']} already acknowledged.")

        for reason, count in sorted(report["skipped"].items()):
            self.stdout.write(f"{count} skipped: {reason}")

        if not options["send"]:
            for row in pending[:SHOWN_ROWS]:
                self.stdout.write(f"  user_id={row['user_id']}  {row['course_id']}")

            if len(pending) > SHOWN_ROWS:
                self.stdout.write(f"  ... and {len(pending) - SHOWN_ROWS} more")

            self.stdout.write("Dry run. Re-run with --send to deliver these.")

            return

        if configuration_helpers.get_value_for_org(org, ENABLED_KEY, False) is not True:
            raise CommandError(f"{ENABLED_KEY} is not true for org {org}, so nothing was queued.")

        for row in pending:
            push_moe_training_record.delay(user_id=row["user_id"], course_id=row["course_id"])

        logger.info("MOE replay queued %s records for org %s.", len(pending), org)
        self.stdout.write(f"Queued {len(pending)} records.")

    def collect(self, org, since, course_id, limit):
        """Sort every downloadable certificate of the org into to-send, acknowledged and skipped.

        Returns:
            dict: `to_send` rows ({user_id, course_id}), `retried` (to-send rows with an
                unacknowledged ledger row), `acknowledged` count and `skipped` reason counts.
        """
        ledger = _ledger(org, course_id)
        report = {"to_send": [], "retried": 0, "acknowledged": 0, "skipped": Counter()}
        course_cache = {}

        for certificate in _certificates(org, since, course_id).iterator():
            course = str(certificate.course_id)
            acknowledged = ledger.get((get_national_id(certificate.user), course))

            if acknowledged:
                report["acknowledged"] += 1
                continue

            record, reason = training_record_or_reason(
                certificate.user, CourseKey.from_string(course), certificate, course_cache,
            )

            if record is None:
                report["skipped"][reason] += 1
                continue

            if acknowledged is False:
                report["retried"] += 1

            report["to_send"].append({"user_id": certificate.user_id, "course_id": course})

            if limit and len(report["to_send"]) >= limit:
                break

        return report


def _certificates(org, since, course_id):
    """Downloadable certificates of the org (or one course), optionally modified since a date.

    `modified_date` is the date sent as `completion_date`, so a certificate created earlier
    (e.g. as notpassing) and issued after the date is included.
    """
    certificates = certificates_models.GeneratedCertificate.objects.filter(
        status="downloadable",
    ).select_related("user", "user__extrainfo").order_by("id")

    if course_id:
        certificates = certificates.filter(course_id=course_id)
    else:
        certificates = certificates.filter(course_id__startswith=f"course-v1:{org}+")

    if since:
        certificates = certificates.filter(modified_date__gte=since)

    return certificates


def _ledger(org, course_id):
    """{(national_id, course_id): acknowledged} of the org's (or one course's) ledger rows."""
    deliveries = MOETrainingRecordDelivery.objects.all()  # pylint: disable=no-member

    if course_id:
        deliveries = deliveries.filter(course_id=course_id)
    else:
        deliveries = deliveries.filter(course_id__startswith=f"course-v1:{org}+")

    return {
        (national_id, course): acknowledged
        for national_id, course, acknowledged in deliveries.values_list("national_id", "course_id", "acknowledged")
    }
