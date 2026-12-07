"""Exceptions for the MOE training records module.

Classes:
    MOETrainingRecordError: Raised when a training record was not delivered and may be retried.
"""


class MOETrainingRecordError(Exception):
    """Raised when the MOE gateway did not accept a record for a reason that may pass on a retry."""
