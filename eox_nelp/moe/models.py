"""
Models file for the MOE (Ministry of Education) training record delivery.
"""
from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone

User = get_user_model()


class MOETrainingRecordDelivery(models.Model):
    """Record of a completed training pushed to the MOE training records API.

    One row per (national ID, course) we have tried to deliver. The trigger is the
    certificate event, which fires on every save of a passing certificate, so this row
    is what makes repeats harmless: an acknowledged record is never sent again, and a
    send already in flight is not doubled by a parallel event.

    Attributes:
        national_id (str): The normalized identifier actually sent.
        course_id (str): Unique course identifier, sent as the record `code`.
        user (User): The account the record belongs to, for reporting. Nullable because
            the delivery is identified by what was sent, not by the account.
        attempts (int): How many times this record has been claimed for a send.
        last_status_code (str): HTTP status of the most recent answer, when known.
        last_response (str): The most recent answer, truncated.
        acknowledged (bool): Whether the gateway has ever accepted this record.
        acknowledged_at (datetime): When it was first accepted.
    """
    national_id = models.CharField(
        max_length=20,
        help_text="The normalized national ID that was sent.",
    )
    course_id = models.CharField(
        max_length=255,
        help_text="The course the record belongs to.",
    )
    user = models.ForeignKey(
        User,
        null=True,
        on_delete=models.SET_NULL,
        related_name="moe_training_record_deliveries",
        help_text="The account this record belongs to, for reporting only.",
    )
    attempts = models.PositiveIntegerField(
        default=0,
        help_text="How many times this record has been claimed for a send.",
    )
    last_status_code = models.CharField(
        max_length=16,
        null=True,
        blank=True,
        help_text="HTTP status of the most recent answer, when known.",
    )
    last_response = models.TextField(
        blank=True,
        default="",
        help_text="The most recent answer, truncated.",
    )
    acknowledged = models.BooleanField(
        default=False,
        help_text="Whether the gateway has ever accepted this record.",
    )
    acknowledged_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the gateway first accepted this record.",
    )
    created_at = models.DateTimeField(
        default=timezone.now,
        help_text="When this record was first seen.",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        help_text="When this record was last sent.",
    )

    class Meta:  # pylint: disable=too-few-public-methods
        """Set model constraints."""
        verbose_name = "MOE Training Record Delivery"
        verbose_name_plural = "MOE Training Record Deliveries"
        # Keyed on what was SENT, not on the account: a corrected national ID is a
        # different identity to MOE and must be delivered again.
        unique_together = [["national_id", "course_id"]]

    def __str__(self):
        return (
            f"MOE delivery national_id=******{str(self.national_id)[-4:]} course_id={self.course_id} "
            f"acknowledged={self.acknowledged}"
        )
