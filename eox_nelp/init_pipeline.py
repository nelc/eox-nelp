"""
This file contains all the processes that must run after app registration.

Functions:

    run_lms_init_pipeline:
        Executes all initialization processes required before the Django application starts.
        Acts as an entry point to trigger the patching and setup routines defined below.

    patch_user_gender_choices:
        Updates the default Open edX gender field options to include only "Male" and "Female"
        for compatibility with specific business rules.

    set_mako_templates:
        Adds plugin template directories to the Mako configuration to ensure that
        the custom templates are properly discovered at runtime.

    register_xapi_transformers:
        Imports and registers all available xAPI event transformers to enable event tracking.

    update_permissions:
        Adjusts and extends Open edX permission rules to support additional business roles
        and use cases (e.g., data researcher, staff, instructor).

    patch_generate_password:
        Replaces the default `generate_password` implementation from `edx_django_utils`
        with a custom NELP version for improved tenant-specific logic.

    patch_registration_form_factory:
        Overrides the default `RegistrationFormFactory` used in user authentication
        with the custom NELP implementation to support extended registration logic.

    take_over_core_enrollment_route:
        Points eox-core's `edxapp-enrollment` URL pattern at the eox-nelp enrollment view
        (decision a2-url-takeover) and raises if eox-core no longer looks the way we expect.

    take_over_core_user_route:
        Points eox-core's `edxapp-user` URL pattern at `NelpEdxappUser`, which answers 400 instead
        of 500 when account creation rejects a field. Same mechanism as the enrollment takeover.

    take_over_course_discovery_route:
        Points edx-search's `course_discovery` URL pattern at the eox-nelp view, which lists a course on
        /courses while enrollment is open OR the course has not ended. See `eox_nelp.course_discovery`.

    make_course_end_filterable:
        Adds `end` to edx-search's Meilisearch filterable attributes of the course_info index, so
        `create_indexes()` makes it filterable.

    register_moe_training_tasks:
        Imports the MOE training record Celery task so the LMS workers register it.

    patch_form_fields_getattr:
        Dynamically patches the `form_fields` module to include a custom `__getattr__`
        method, enabling runtime generation of field handlers based on configuration.

    patch_scorm_get_file_path:
        Fixes SCORM package uploads on Google Cloud Storage (openedx-scorm-xblock 19.0.5).
        See `eox_nelp.scorm_patches`.

    patch_profile_image_throttle:
        Gives the edx-platform profile image views a per-user rate limit.
        See `eox_nelp.profile_image_patches`.
"""

import os

from django.utils.translation import gettext_noop

from eox_nelp.profile_image_patches import patch_profile_image_throttle
from eox_nelp.scorm_patches import patch_scorm_get_file_path

CORE_ENROLLMENT_ROUTE = "edxapp-enrollment"  # name of eox-core's enrollment URLPattern
CORE_USER_ROUTE = "edxapp-user"  # name of eox-core's create-user URLPattern
COURSE_DISCOVERY_ROUTE = "course_discovery"  # name of edx-search's course discovery URLPattern
COURSE_END_FIELD = "end"  # course end date in the course_info search documents


def run_lms_init_pipeline():
    """
    Executes multiple processes that must run before starting the django application.
    """
    patch_user_gender_choices()
    set_mako_templates()
    register_xapi_transformers()
    update_permissions()
    patch_generate_password()
    patch_registration_form_factory()
    patch_form_fields_getattr()
    disconnect_update_last_login_signal()
    take_over_core_enrollment_route()
    take_over_core_user_route()
    take_over_course_discovery_route()
    make_course_end_filterable()
    register_learner_email_tasks()
    register_moe_training_tasks()
    patch_scorm_get_file_path()
    patch_profile_image_throttle()


def register_learner_email_tasks():
    """Load the learner-email Celery tasks in the LMS so its workers register them.

    Celery only auto-discovers `<app>.tasks` modules, and the signal receivers import these tasks
    lazily (Studio must not load them), so nothing else imports the module in an LMS worker: the
    workers then reject `send_certificate_ready_email` as an unregistered task.
    """
    import eox_nelp.learner_emails.tasks  # noqa: F401  pylint: disable=import-outside-toplevel,unused-import


def register_moe_training_tasks():
    """Load the MOE training record Celery task in the LMS so its workers register it.

    Same reason as `register_learner_email_tasks`: the task lives in `eox_nelp.moe.tasks`, which
    Celery does not auto-discover, and its receiver imports it lazily (Studio must not load it), so
    the workers rejected `push_moe_training_record` as an unregistered task.
    """
    import eox_nelp.moe.tasks  # noqa: F401  pylint: disable=import-outside-toplevel,unused-import


def run_cms_init_pipeline():
    """
    Executes multiple processes that must run before starting the cms django application.
    """
    disconnect_update_last_login_signal()
    patch_scorm_get_file_path()


def patch_user_gender_choices():
    """
    This overwrites the available gender choices in order to allow the Male and Female options.
    """
    # pylint: disable=import-outside-toplevel
    # This cannot be at the top of the file since this file is imported the plugin initialization
    # and therefore the settings has not been set yet
    from eox_nelp.edxapp_wrapper.student import UserProfile

    UserProfile.GENDER_CHOICES = (
        ('m', gettext_noop('Male')),
        ('f', gettext_noop('Female')),
    )


def set_mako_templates():
    """This method adds the plugin templates to mako configuration."""
    # pylint: disable=import-outside-toplevel
    # This cannot be at the top of the file since this file is imported on the plugin initialization
    # and therefore the settings has not been set yet
    from eox_nelp import static as static_module
    from eox_nelp.edxapp_wrapper.edxmako import edxmako
    from eox_nelp.payment_notifications import templates as payment_notifications_templates

    module_templates_to_include = [
        static_module,
        payment_notifications_templates,
    ]

    for module in module_templates_to_include:
        path_to_templates = os.path.dirname(module.__file__)

        if path_to_templates not in edxmako.LOOKUP['main'].directories:
            edxmako.paths.add_lookup('main', path_to_templates)


def register_xapi_transformers():
    """This method just import the event transformers in order to register all of them."""
    # pylint: disable=import-outside-toplevel, unused-import
    from eox_nelp.processors.xapi import event_transformers as xapi_event_transformers  # noqa: F401


def update_permissions():
    """This method just change permissions for bussiness cases"""
    # pylint: disable=import-outside-toplevel
    from bridgekeeper import perms
    from bridgekeeper.rules import is_staff

    from eox_nelp.edxapp_wrapper.courseware import rules
    from eox_nelp.edxapp_wrapper.instructor import permissions

    perms.pop(permissions.CAN_RESEARCH, None)
    perms[permissions.CAN_RESEARCH] = (
        is_staff  # pylint: disable=unsupported-binary-operation, useless-suppression
        | rules.HasRolesRule("data_researcher")
        | rules.HasAccessRule("staff")
        | rules.HasAccessRule("instructor")
    )


def patch_generate_password():
    """This method patch `generate_password` of edx_django_util package,
    with custom nelp `generate_password`.
    """
    # pylint: disable=import-outside-toplevel
    from eox_tenant.tenant_wise import set_as_proxy

    from eox_nelp.user_authn.utils import generate_password

    set_as_proxy(
        modules=[
            "lms.djangoapps.support.views.manage_user",
            "openedx.core.djangoapps.user_api.accounts.utils",
            "openedx.core.djangoapps.user_authn.views.auto_auth",
            "openedx.core.djangoapps.user_authn.views.register",
        ],
        model="generate_password",
        proxy=generate_password
    )


def patch_registration_form_factory():
    """This method patches `RegistrationFormFactory` of user_auth.view.registration_form ,
    with custom nelp `NelpRegistrationFormFactory`.
    """
    # pylint: disable=import-outside-toplevel
    from eox_nelp.edxapp_wrapper.user_authn import views
    from eox_nelp.user_authn.views.registration_form import NelpRegistrationFormFactory
    views.registration_form.RegistrationFormFactory = NelpRegistrationFormFactory


def patch_form_fields_getattr():
    """
    Patches the `form_fields` module within the Open edX user authentication app by dynamically
    injecting a custom `__getattr__` method. This enables on-the-fly resolution of field handlers
    (e.g., `add_<field>_field`) based on runtime configuration, allowing flexible field definition
    without directly modifying the upstream module.
    """
    # pylint: disable=import-outside-toplevel
    from eox_nelp.edxapp_wrapper.user_authn import form_fields
    from eox_nelp.user_authn.api.patches import form_field_getattr_patch
    setattr(form_fields, "__getattr__", form_field_getattr_patch)


def disconnect_update_last_login_signal():
    """
    Disconnects the `update_last_login` signal handler from the `user_logged_in` signal to prevent
    automatic updates to the user's last login timestamp upon authentication. This is necessary
    to maintain accurate tracking of user activity without interference from default signal behavior.
    https://github.com/django/django/blob/86cea4145dcd870231ea81f3cfe78fcbe02dbae4/django/contrib/auth/apps.py#L32
    A throttled receiver then takes its place: see `eox_nelp.last_login`.
    """
    # pylint: disable=import-outside-toplevel
    from django.conf import settings
    from django.contrib.auth.signals import user_logged_in

    from eox_nelp.last_login import connect_throttled_last_login
    if getattr(settings, "DISABLE_UPDATE_LAST_LOGIN_SIGNAL", False):
        user_logged_in.disconnect(dispatch_uid="update_last_login")
        connect_throttled_last_login()


def take_over_core_enrollment_route():
    """Make POST /eox-core/api/v1/enrollment/ run `NelpEdxappEnrollment` (decision a2-url-takeover)."""
    # pylint: disable=import-outside-toplevel
    # Imported here because eox-core's views need edx-platform settings that do not exist at plugin import.
    from eox_nelp.enrollment_api.views import NelpEdxappEnrollment

    take_over_core_route(CORE_ENROLLMENT_ROUTE, NelpEdxappEnrollment)


def take_over_core_user_route():
    """Make /eox-core/api/v1/user/ run `NelpEdxappUser` (rejected fields answer 400, not 500)."""
    # pylint: disable=import-outside-toplevel
    from eox_nelp.users.core_views import NelpEdxappUser

    take_over_core_route(CORE_USER_ROUTE, NelpEdxappUser)


def take_over_core_route(route_name, view_class):
    """Point eox-core's URLPattern named `route_name` at `view_class` (see `take_over_route`)."""
    # pylint: disable=import-outside-toplevel
    from eox_core.api.v1 import urls as core_urls

    take_over_route(core_urls, route_name, view_class.as_view(), "eox-core")


def take_over_course_discovery_route():
    """Make POST /search/course_discovery/ run the eox-nelp view (listed while enrolling OR not ended)."""
    # pylint: disable=import-outside-toplevel
    # edx-search reads the settings when its modules are imported.
    from eox_nelp.course_discovery.views import course_discovery
    from eox_nelp.edxapp_wrapper.edx_search import search_urls

    take_over_route(search_urls, COURSE_DISCOVERY_ROUTE, course_discovery, "edx-search")


def take_over_route(urls_module, route_name, callback, owner):
    """
    Point the URLPattern named `route_name` in `urls_module` at `callback`.

    Plugins (eox-core) and edx-platform (edx-search) build these routes at import time, and URL order is
    not a contract, so a second route for the same URL may lose. Instead we swap the `callback` of the
    owner's own URLPattern: the module is a singleton shared by every URL resolver, and Django reads
    `callback` at request time, so this holds whatever the plugin or app order. Fails loudly if the
    owner renames or removes the route.
    """
    # pylint: disable=import-outside-toplevel
    from django.core.exceptions import ImproperlyConfigured

    routes = [route for route in urls_module.urlpatterns if route.name == route_name]
    if len(routes) != 1:
        raise ImproperlyConfigured(
            f"eox-nelp takeover: expected exactly one {owner} route named "
            f"'{route_name}', found {len(routes)}. {owner} changed; review the override."
        )
    route = routes[0]
    route.callback = callback
    route.__dict__.pop("lookup_str", None)  # cached name of the old callback, only used for display


def make_course_end_filterable():
    """
    Add `end` to the Meilisearch filterable attributes edx-search sets on the course_info index.

    `search.meilisearch.create_indexes()` (run by the LMS init job) makes every attribute listed in
    `INDEX_FILTERABLES` filterable, keeping the ones the index already has. Without `end` there, the
    eox-nelp course discovery filter fails with `invalid_search_filter`.
    """
    # pylint: disable=import-outside-toplevel
    from django.core.exceptions import ImproperlyConfigured

    from eox_nelp.course_discovery.api import course_info_index_name
    from eox_nelp.edxapp_wrapper.edx_search import search_meilisearch

    filterables = search_meilisearch.INDEX_FILTERABLES.get(course_info_index_name())
    if filterables is None:
        raise ImproperlyConfigured(
            f"eox-nelp: edx-search has no filterable attributes for the '{course_info_index_name()}' "
            "index. edx-search changed; review make_course_end_filterable."
        )
    if COURSE_END_FIELD not in filterables:
        filterables.append(COURSE_END_FIELD)
