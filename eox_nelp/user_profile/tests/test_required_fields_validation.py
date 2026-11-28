"""
This file contains unit tests for the user field validation functions in the required_fields_validation module.

The tests ensure that:
- The validation functions correctly apply the rules defined in the REQUIRED_USER_FIELDS setting.
- The correct validators are called for each field type.
- The functions return the expected validation errors for incorrect field values.
- Logging warnings are properly generated for invalid configurations.

Test Classes:
    - ValidateRequiredUserFieldsTestCase: Tests validate_required_user_fields function.
    - ValidateAccountFieldsTestCase: Tests validate_account_fields function.
    - ValidateProfileFieldsTestCase: Tests validate_profile_fields function.
    - ValidateExtraInfoFieldsTestCase: Tests validate_extra_info_fields function.
    - ValidateExtendedProfileFieldsTestCase: Tests validate_extended_profile_fields function.
    - GetExtendedProfileFieldDefinitionsTestCase: Tests get_extended_profile_field_definitions function.
    - ValidateUserFieldsTestCase: Tests validate_user_fields function.
    - ValidateFieldTestCase: Tests validate_field function.
    - ValidateDependentFieldTestCase : Tests validate_dependent_field function.
"""
from unittest.mock import patch

from custom_reg_form.models import ExtraInfo
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from eox_nelp.user_profile import required_fields_validation
from eox_nelp.user_profile.required_fields_validation import (
    get_extended_profile_field_definitions,
    validate_account_fields,
    validate_dependent_field,
    validate_extended_profile_fields,
    validate_extra_info_fields,
    validate_field,
    validate_profile_fields,
    validate_required_user_fields,
    validate_user_fields,
)

User = get_user_model()

TENANT_CONFIG = {
    "extended_profile_fields": ["sport", "hobby", "movie", "pet"],
    "REGISTRATION_EXTRA_FIELDS": {"sport": "required", "hobby": "required", "movie": "optional", "city": "required"},
    "EXTRA_FIELD_OPTIONS": {"sport": ["Soccer", "Tennis"], "movie": ["Karate kid"]},
    "extended_profile_fields_translations": {"ar": {"sport": "رياضة", "hobby": "هواية"}, "en": {"sport": "Sport"}},
}


def patch_tenant_config(config):
    """Patch the site configuration helpers so get_value answers from the given dict."""
    return patch(
        "eox_nelp.user_profile.required_fields_validation.configuration_helpers.get_value",
        side_effect=lambda name, default=None: config.get(name, default),
    )


class ValidateRequiredUserFieldsTestCase(TestCase):
    """Test case for validate_required_user_fields function."""

    @patch("eox_nelp.user_profile.required_fields_validation.validate_account_fields")
    @patch("eox_nelp.user_profile.required_fields_validation.validate_profile_fields")
    @patch("eox_nelp.user_profile.required_fields_validation.validate_extra_info_fields")
    def test_validate_required_user_fields(self, mock_validate_extrainfo, mock_validate_profile, mock_validate_account):
        """
        Test that the function correctly validates user fields.

        Expected behavior:
            - The function should call validate_account_fields with the correct arguments.
            - The function should call validate_profile_fields with the correct arguments.
            - The function should call validate_extra_info_fields with the correct arguments.
            - The function should return the expected dictionary structure.
        """
        user = User.objects.create(username="testuser")
        mock_validate_account.return_value = {"username": ["max_length exceeded"]}
        mock_validate_profile.return_value = {"first_name": ["invalid char_type"]}
        mock_validate_extrainfo.return_value = {}

        with override_settings(
            REQUIRED_USER_FIELDS={
                "account": {"username": {"max_length": 10}},
                "profile": {"first_name": {"char_type": "latin"}},
                "extra_info": {},
            }
        ):
            result = validate_required_user_fields(user)

        mock_validate_account.assert_called_once_with(user, {"username": {"max_length": 10}})
        mock_validate_profile.assert_called_once_with(user, {"first_name": {"char_type": "latin"}})
        mock_validate_extrainfo.assert_called_once_with(user, {})
        self.assertEqual(
            result,
            {
                "account": {"username": ["max_length exceeded"]},
                "profile": {"first_name": ["invalid char_type"]},
                "extra_info": {},
                "extended_profile": {},
            }
        )


class ValidateAccountFieldsTestCase(TestCase):
    """Test case for validate_account_fields function."""

    @patch("eox_nelp.user_profile.required_fields_validation.validate_user_fields")
    def test_validate_account_fields(self, mock_validate_user_fields):
        """
        Test that the function correctly validates account fields.

        Expected behavior:
            - The function should call validate_user_fields with the correct arguments.
            - The function should return the result from validate_user_fields.
        """
        user = User.objects.create(username="testuser")
        mock_validate_user_fields.return_value = {"username": ["max_length exceeded"]}
        result = validate_account_fields(user, {"username": {"max_length": 10}})

        mock_validate_user_fields.assert_called_once_with(
            user=user,
            instance=user,
            fields={"username": {"max_length": 10}},
        )
        self.assertEqual(result, {"username": ["max_length exceeded"]})


class ValidateProfileFieldsTestCase(TestCase):
    """Test case for validate_profile_fields function."""

    @patch("eox_nelp.user_profile.required_fields_validation.validate_user_fields")
    def test_validate_profile_fields(self, mock_validate_user_fields):
        """
        Test that the function correctly validates profile fields.

        Expected behavior:
            - The function should call validate_user_fields with the correct arguments.
            - The function should return the result from validate_user_fields.
        """
        user = User.objects.create(username="testuser")
        user.profile = type("ProfileMock", (), {"first_name": "invalid_name"})()
        mock_validate_user_fields.return_value = {"first_name": ["invalid char_type"]}

        result = validate_profile_fields(user, {"first_name": {"char_type": "latin"}})

        mock_validate_user_fields.assert_called_once_with(user, user.profile, {"first_name": {"char_type": "latin"}})
        self.assertEqual(result, {"first_name": ["invalid char_type"]})


class ValidateExtraInfoFieldsTestCase(TestCase):
    """Test case for validate_extra_info_fields function."""

    @patch("eox_nelp.user_profile.required_fields_validation.validate_user_fields")
    def test_validate_extra_info_fields(self, mock_validate_user_fields):
        """
        Test that the function correctly validates extra_info fields.

        Expected behavior:
            - The function should call validate_user_fields with the correct arguments.
            - The function should return the result from validate_user_fields.
        """
        user = User.objects.create(username="testuser")
        ExtraInfo.objects.create(user=user, arabic_first_name="invalid-arabic-name")  # pylint: disable=no-member
        mock_validate_user_fields.return_value = {"arabic_first_name": ["invalid char_type"]}

        result = validate_extra_info_fields(user, {"arabic_first_name": {"char_type": "arabic"}})

        mock_validate_user_fields.assert_called_once_with(
            user,
            user.extrainfo,
            {"arabic_first_name": {"char_type": "arabic"}},
        )
        self.assertEqual(result, {"arabic_first_name": ["invalid char_type"]})

    @patch("eox_nelp.user_profile.required_fields_validation.validate_user_fields")
    def test_validate_without_extrainfo(self, mock_validate_user_fields):
        """
        Test that the function return all the model fields as empty when the user doesn't have
        the extrainfo attribute.

        Expected behavior:
            - The function shouldn't call validate_user_fields.
            - The function should return all required fields with empty field message.
        """
        user = User.objects.create(username="testuser")
        expected_result = {
            "arabic_name": ["Empty field"],
            "arabic_first_name": ["Empty field"],
            "arabic_last_name": ["Empty field"],
            "national_id": ["Empty field"],
        }

        result = validate_extra_info_fields(
            user,
            {
                "arabic_name": {"max_length": 20, "char_type": "arabic"},
                "arabic_first_name": {"max_length": 20, "char_type": "arabic"},
                "arabic_last_name": {"max_length": 50, "char_type": "arabic"},
                "national_id": {"max_length": 50, "char_type": "latin", "format": "numeric"},
            },
        )

        mock_validate_user_fields.assert_not_called()
        self.assertEqual(result, expected_result)


class ValidateExtendedProfileFieldsTestCase(TestCase):
    """Test case for validate_extended_profile_fields function."""

    def get_user(self, meta):
        """Return a user whose profile meta is the given dict."""
        user = User.objects.create(username="testuser")
        user.profile = type("ProfileMock", (), {"get_meta": lambda self: meta})()

        return user

    def test_tenant_without_extended_profile_fields(self):
        """
        Test a tenant that has no custom registration fields.

        Expected behavior:
            - The function returns an empty dictionary.
        """
        user = self.get_user({"sport": "soccer"})

        with patch_tenant_config({}):
            result = validate_extended_profile_fields(user)

        self.assertEqual(result, {})

    def test_invalid_tenant_configuration(self):
        """
        Test that settings of an unexpected type are ignored.

        Expected behavior:
            - The function returns an empty dictionary.
        """
        user = self.get_user({})

        with patch_tenant_config({"extended_profile_fields": "sport", "REGISTRATION_EXTRA_FIELDS": ["sport"]}):
            result = validate_extended_profile_fields(user)

        self.assertEqual(result, {})

    def test_valid_values(self):
        """
        Test that stored values are valid, options are compared case-insensitively.

        Expected behavior:
            - Only the fields that are extended profile fields and required are returned.
            - Every returned field has no errors.
        """
        user = self.get_user({"sport": "soccer", "hobby": "Reading"})

        with patch_tenant_config(TENANT_CONFIG):
            result = validate_extended_profile_fields(user)

        self.assertEqual(result, {"sport": [], "hobby": []})

    def test_empty_and_invalid_values(self):
        """
        Test missing values and values out of the options.

        Expected behavior:
            - A missing or empty value is reported as empty field.
            - A value that is not one of the options is reported.
        """
        user = self.get_user({"sport": "chess", "hobby": ""})

        with patch_tenant_config(TENANT_CONFIG):
            result = validate_extended_profile_fields(user)

        self.assertEqual(
            result,
            {"sport": ["chess is not a valid option from ['Soccer', 'Tennis']"], "hobby": ["Empty field"]},
        )

    @override_settings(REGISTRATION_EXTRA_FIELDS={"pet": "required"})
    def test_registration_extra_fields_fallback(self):
        """
        Test that REGISTRATION_EXTRA_FIELDS falls back to the setting when the tenant doesn't define it,
        like the stock registration form.

        Expected behavior:
            - The field marked required by the setting is returned.
        """
        user = self.get_user({})

        with patch_tenant_config({"extended_profile_fields": ["sport", "pet"]}):
            result = validate_extended_profile_fields(user)

        self.assertEqual(result, {"pet": ["Empty field"]})

    def test_user_without_profile(self):
        """
        Test that a user without profile doesn't break the validation.

        Expected behavior:
            - Every required field is reported as empty field.
        """
        user = User.objects.create(username="testuser")

        with patch_tenant_config(TENANT_CONFIG):
            result = validate_extended_profile_fields(user)

        self.assertEqual(result, {"sport": ["Empty field"], "hobby": ["Empty field"]})

    def test_value_in_profile_column(self):
        """
        Test a required field the profile model has its own column for.

        Expected behavior:
            - A field with no value in the meta is valid when the profile column of that name has text.
            - The meta value is used when both exist.
            - A profile attribute that is not text does not count as a value.
        """
        user = self.get_user({"hobby": "reading"})
        user.profile.sport = "tennis"
        user.profile.hobby = ""
        config = {
            "extended_profile_fields": ["sport", "hobby", "get_meta"],
            "REGISTRATION_EXTRA_FIELDS": {"sport": "required", "hobby": "required", "get_meta": "required"},
        }

        with patch_tenant_config(config):
            result = validate_extended_profile_fields(user)

        self.assertEqual(result, {"sport": [], "hobby": [], "get_meta": ["Empty field"]})


class GetExtendedProfileFieldDefinitionsTestCase(TestCase):
    """Test case for get_extended_profile_field_definitions function."""

    def test_field_definitions(self):
        """
        Test the definitions of a field with options and a free text field.

        Expected behavior:
            - Labels come from the translations and fall back to the field name.
            - Options carry the lower-cased value and the original label, None for free text.
        """
        with patch_tenant_config(TENANT_CONFIG):
            result = get_extended_profile_field_definitions(["sport", "hobby"])

        self.assertEqual(
            result,
            {
                "sport": {
                    "label": {"ar": "رياضة", "en": "Sport"},
                    "options": [{"value": "soccer", "label": "Soccer"}, {"value": "tennis", "label": "Tennis"}],
                },
                "hobby": {"label": {"ar": "هواية", "en": "hobby"}, "options": None},
            },
        )

    def test_no_fields(self):
        """
        Test that no fields produce no definitions.

        Expected behavior:
            - The function returns an empty dictionary.
        """
        with patch_tenant_config(TENANT_CONFIG):
            result = get_extended_profile_field_definitions({})

        self.assertEqual(result, {})


class ValidateUserFieldsTestCase(TestCase):
    """Test case for validate_user_fields function."""

    @patch("eox_nelp.user_profile.required_fields_validation.validate_field")
    def test_validate_user_fields(self, mock_validate_field):
        """
        Test that the function correctly validates fields for a given user instance.

        Expected behavior:
            - The function should call validate_field for each field in fields.
            - The function should return a dictionary with invalid fields and their errors.
        """
        user = User.objects.create(username="testuser")
        instance = type("UserMock", (), {"username": "testuser", "email": "invalid_email"})()
        fields = {
            "username": {"max_length": 10},
            "email": {"format": "email"},
        }
        mock_validate_field.side_effect = [[], ["invalid format"]]

        result = validate_user_fields(user, instance, fields)

        self.assertEqual(mock_validate_field.call_count, 2)
        self.assertEqual(result, {"username": [], "email": ["invalid format"]})

    def test_validate_user_fields_with_no_instance(self):
        """
        Test that the function returns an empty dictionary when the instance is None.

        Expected behavior:
            - The function should return an empty dictionary.
        """
        user = User.objects.create(username="testuser")

        result = validate_user_fields(user, None, {"username": {"max_length": 10}})

        self.assertEqual(result, {})

    def test_validate_user_fields_with_invalid_field(self):
        """
        Test that the function returns an empty dictionary when an invlaid field has been set.

        Expected behavior:
            - A warning is logged with the right message.
            - The function should return an empty dictionary.
        """
        user = User.objects.create(username="testuser")
        instance = type("UserMock", (), {"username": ""})()

        with self.assertLogs(required_fields_validation.__name__, level="WARNING") as logs:
            result = validate_user_fields(user, instance, {"invalid": {"max_length": 10}})

        self.assertEqual(logs.output, [
            f"WARNING:{required_fields_validation.__name__}:Invalid configuration for invalid field",
        ])
        self.assertEqual(result, {})


class ValidateFieldTestCase(TestCase):
    """Test case for validate_field function."""

    @patch("eox_nelp.user_profile.required_fields_validation.validate_max_length")
    @patch("eox_nelp.user_profile.required_fields_validation.validate_char_type")
    @patch("eox_nelp.user_profile.required_fields_validation.validate_format")
    @patch("eox_nelp.user_profile.required_fields_validation.validate_optional_values")
    def test_validate_field_calls_validators(
        self,
        mock_validate_optional_values,
        mock_validate_format,
        mock_validate_char_type,
        mock_validate_max_length,
    ):
        """
        Test that the function calls the corresponding validator for each rule.

        Expected behavior:
            - The function should call validate_max_length with the correct arguments.
            - The function should call validate_char_type with the correct arguments.
            - The function should call validate_format with the correct arguments.
            - The function should call validate_optional_values with the correct arguments.
        """
        value = "testvalue"
        rules = {
            "max_length": 10,
            "char_type": "latin",
            "format": "email",
            "optional_values": ["test", "value"],
        }

        validate_field(value, rules)

        mock_validate_max_length.assert_called_once_with(value, 10)
        mock_validate_char_type.assert_called_once_with(value, "latin")
        mock_validate_format.assert_called_once_with(value, "email")
        mock_validate_optional_values.assert_called_once_with(value, ["test", "value"])

    @patch("eox_nelp.user_profile.required_fields_validation.validate_max_length", return_value=True)
    @patch("eox_nelp.user_profile.required_fields_validation.validate_char_type", return_value=True)
    @patch("eox_nelp.user_profile.required_fields_validation.validate_format", return_value=True)
    @patch("eox_nelp.user_profile.required_fields_validation.validate_optional_values", return_value=True)
    def test_validate_field_returns_empty_list_if_valid(self, *_):
        """
        Test that the function returns an empty list if the field is valid.

        Expected behavior:
            - The function should return an empty list when all validations pass.
        """
        value = "validvalue"
        rules = {
            "max_length": 10,
            "char_type": "latin",
            "format": "email",
            "optional_values": ["validvalue"],
        }

        result = validate_field(value, rules)

        self.assertEqual(result, [])

    @patch("eox_nelp.user_profile.required_fields_validation.validate_max_length", return_value=False)
    @patch("eox_nelp.user_profile.required_fields_validation.validate_char_type", return_value=True)
    @patch("eox_nelp.user_profile.required_fields_validation.validate_format", return_value=False)
    @patch("eox_nelp.user_profile.required_fields_validation.validate_optional_values", return_value=True)
    def test_validate_field_returns_errors_if_invalid(self, *_):
        """
        Test that the function returns a list of error messages if the field is invalid.

        Expected behavior:
            - The function should return a list containing error messages for each failed validation.
        """
        value = "invalidvalue"
        rules = {
            "max_length": 10,
            "char_type": "latin",
            "format": "email",
            "optional_values": ["validvalue"],
        }

        result = validate_field(value, rules)

        self.assertEqual(result, ["max_length with argument 10 failed", "format with argument email failed"])

    def test_validate_field_with_empty_value(self):
        """
        Test that the function returns the right message when the attribute is empty.

        Expected behavior:
            - The function should return the expected error.
        """
        result = validate_field("", {"max_length": 10, "allow_empty": False})

        self.assertEqual(result, ["Empty field"])

    def test_validate_field_with_allow_empty(self):
        """
        Test that the function returns the expected validation error when the value is None and the allow_empty is True.

        Expected behavior:
            - The function should return the expected error.
        """
        result = validate_field(None, {"max_length": 10, "allow_empty": True, "format": "email"})

        self.assertEqual(result, ["format with argument email failed"])


class ValidateDependentFieldTestCase(TestCase):
    """Test case for validate_dependent_field function."""

    def test_validate_dependent_field_valid_values(self):
        """
        Test that the function returns an empty list if the dependent field has a valid value.

        Expected behavior:
            - The function should return an empty list when the value matches the expected conditions.
        """
        user_mock = type("UserMock", (), {"gender": "Male"})()
        value = "Google"
        rules = {"gender": {"Male": ["Google", "Microsoft"]}}

        result = validate_dependent_field(user_mock, value, rules)

        self.assertEqual(result, [])

    def test_validate_dependent_field_invalid_value_list(self):
        """
        Test that the function returns an error if the value is not in the allowed list.

        Expected behavior:
            - The function should return an error message indicating the invalid value.
        """
        user_mock = type("UserMock", (), {"gender": "Male"})()
        value = "Facebook"
        rules = {"gender": {"Male": ["Google", "Microsoft"]}}

        result = validate_dependent_field(user_mock, value, rules)

        self.assertEqual(result, ["Facebook is not a valid option from ['Google', 'Microsoft']"])

    def test_validate_dependent_field_invalid_value_str(self):
        """
        Test that the function returns an error if the value does not match the expected string.

        Expected behavior:
            - The function should return an error message indicating the mismatch.
        """
        user_mock = type("UserMock", (), {"gender": "Other"})()
        value = "Freelancer"
        rules = {"gender": {"Other": "Self-Employed"}}

        result = validate_dependent_field(user_mock, value, rules)

        self.assertEqual(result, ["Freelancer is different from Self-Employed"])

    def test_validate_dependent_field_nested_attribute(self):
        """
        Test that the function correctly retrieves nested attributes.

        Expected behavior:
            - The function should correctly access nested attributes and validate the value accordingly.
        """
        profile_mock = type("ProfileMock", (), {"country": "CO"})()
        user_mock = type("UserMock", (), {"profile": profile_mock})()
        value = "Bogota"
        rules = {"profile.country": {"CO": ["Bogota", "Medellin"]}}

        result = validate_dependent_field(user_mock, value, rules)

        self.assertEqual(result, [])

    def test_validate_dependent_field_no_matching_condition(self):
        """
        Test that the function returns an empty list if there is no matching condition.

        Expected behavior:
            - The function should return an empty list when no rule applies.
        """
        user_mock = type("UserMock", (), {"gender": "Female"})()
        value = "Google"
        rules = {"gender": {"Male": ["Google", "Microsoft"]}}

        result = validate_dependent_field(user_mock, value, rules)

        self.assertEqual(result, [])
