"""Tests for the activate_trusted_sso_registration receiver.

Classes:
    ActivateTrustedSsoRegistrationTestCase: Test activate_trusted_sso_registration receiver.
"""
import unittest
from unittest.mock import MagicMock, patch

from eox_nelp.signals.receivers import activate_trusted_sso_registration


@patch("eox_nelp.signals.receivers.Registry")
@patch("eox_nelp.signals.receivers.tpa_pipeline")
@patch("eox_nelp.signals.receivers.get_current_request")
class ActivateTrustedSsoRegistrationTestCase(unittest.TestCase):
    """Test class for activate_trusted_sso_registration."""

    def setUp(self):
        """Set up an inactive user, its registration and a trusted provider."""
        self.user = MagicMock(id=7, is_active=False)
        self.registration = MagicMock()
        self.provider = MagicMock(skip_email_verification=True, provider_id="saml-mc-futurex-lms-sso")
        self.running_pipeline = {"kwargs": {"details": {"email": None, "first_name": "Ali"}}}

    def _arrange(self, request_mock, pipeline_mock, registry_mock):
        """Make the request carry a running SSO pipeline from the trusted provider."""
        request_mock.return_value = MagicMock()
        pipeline_mock.running.return_value = True
        pipeline_mock.get.return_value = self.running_pipeline
        registry_mock.get_from_pipeline.return_value = self.provider

    def test_activates_when_trusted_provider_asserted_no_email(self, request_mock, pipeline_mock, registry_mock):
        """Inactive SSO signup, provider skips verification, no email asserted.

        Expected behavior:
            - The registration is activated once.
            - The provider is resolved from the running pipeline.
        """
        self._arrange(request_mock, pipeline_mock, registry_mock)

        activate_trusted_sso_registration(user=self.user, registration=self.registration)

        self.registration.activate.assert_called_once_with()
        registry_mock.get_from_pipeline.assert_called_once_with(self.running_pipeline)

    def test_activates_when_details_are_missing(self, request_mock, pipeline_mock, registry_mock):
        """A pipeline without a details dict counts as no asserted email.

        Expected behavior:
            - The registration is activated once.
        """
        self._arrange(request_mock, pipeline_mock, registry_mock)
        pipeline_mock.get.return_value = {"kwargs": {}}

        activate_trusted_sso_registration(user=self.user, registration=self.registration)

        self.registration.activate.assert_called_once_with()

    def test_skips_active_user(self, request_mock, pipeline_mock, registry_mock):
        """An account upstream already activated is left alone.

        Expected behavior:
            - The request is not inspected and nothing is activated.
        """
        self._arrange(request_mock, pipeline_mock, registry_mock)
        self.user.is_active = True

        activate_trusted_sso_registration(user=self.user, registration=self.registration)

        request_mock.assert_not_called()
        self.registration.activate.assert_not_called()

    def test_skips_without_request(self, request_mock, pipeline_mock, registry_mock):
        """Registration outside a request (management command, task) is left alone.

        Expected behavior:
            - The pipeline is not inspected and nothing is activated.
        """
        self._arrange(request_mock, pipeline_mock, registry_mock)
        request_mock.return_value = None

        activate_trusted_sso_registration(user=self.user, registration=self.registration)

        pipeline_mock.running.assert_not_called()
        self.registration.activate.assert_not_called()

    def test_skips_without_running_pipeline(self, request_mock, pipeline_mock, registry_mock):
        """A plain email/password signup is left alone.

        Expected behavior:
            - The provider is not looked up and nothing is activated.
        """
        self._arrange(request_mock, pipeline_mock, registry_mock)
        pipeline_mock.running.return_value = False

        activate_trusted_sso_registration(user=self.user, registration=self.registration)

        registry_mock.get_from_pipeline.assert_not_called()
        self.registration.activate.assert_not_called()

    def test_skips_unknown_provider(self, request_mock, pipeline_mock, registry_mock):
        """A pipeline whose provider is not resolvable is left alone.

        Expected behavior:
            - Nothing is activated.
        """
        self._arrange(request_mock, pipeline_mock, registry_mock)
        registry_mock.get_from_pipeline.return_value = None

        activate_trusted_sso_registration(user=self.user, registration=self.registration)

        self.registration.activate.assert_not_called()

    def test_skips_untrusted_provider(self, request_mock, pipeline_mock, registry_mock):
        """A provider without skip_email_verification keeps the activation email.

        Expected behavior:
            - Nothing is activated.
        """
        self._arrange(request_mock, pipeline_mock, registry_mock)
        self.provider.skip_email_verification = False

        activate_trusted_sso_registration(user=self.user, registration=self.registration)

        self.registration.activate.assert_not_called()

    def test_skips_when_provider_asserted_an_email(self, request_mock, pipeline_mock, registry_mock):
        """A provider that asserted an email keeps upstream behaviour.

        Upstream already activates when that email equals the account email, so
        reaching here means the learner changed it and must confirm the new one.

        Expected behavior:
            - Nothing is activated.
        """
        self._arrange(request_mock, pipeline_mock, registry_mock)
        self.running_pipeline["kwargs"]["details"]["email"] = "learner@example.com"

        activate_trusted_sso_registration(user=self.user, registration=self.registration)

        self.registration.activate.assert_not_called()
