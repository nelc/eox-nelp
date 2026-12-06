"""Backend for accessing third_party_auth modules.

This file provides access to necessary dependencies from
https://github.com/nelc/edx-platform/tree/open-release/redwood.nelp/common/djangoapps/third_party_auth.
"""

from common.djangoapps.third_party_auth import pipeline  # pylint: disable=import-error
from common.djangoapps.third_party_auth.provider import Registry  # pylint: disable=import-error


def get_pipeline():
    """Provides access to the third_party_auth pipeline module.

    Returns:
        module: common.djangoapps.third_party_auth.pipeline (running/get helpers).
    """
    return pipeline


def get_registry():
    """Provides access to the Registry class from third_party_auth.

    This function imports and returns the Registry class, which is used for managing
    third-party authentication providers.

    Returns:
        Registry: The Registry class for third-party authentication providers.
    """
    return Registry
