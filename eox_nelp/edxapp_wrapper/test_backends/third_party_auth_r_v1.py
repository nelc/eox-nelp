"""Backend abstraction for third_party_auth."""
from mock import Mock


def get_pipeline():
    """Return the third_party_auth pipeline module.

    Returns:
        Mock object.
    """
    return Mock()


def get_registry():
    """Return Registry class for third-party authentication providers.

    Returns:
        Mock class.
    """
    return Mock()
