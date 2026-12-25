"""App templates: publish a project's app and verbs, install them into another project.

See ``docs/architecture/app-templates.md``. ``catalog`` publishes and lists templates,
``plan`` validates bindings and decides fit, and ``install`` creates what fits
through each kind's normal create path in one transaction. ``update_plan`` and
``update`` bring an install to a newer version with a three-way merge.
"""

from backend.modules.app_templates.bindings import InstallBindings, SocketChoice
from backend.modules.app_templates.catalog import (
    active_template,
    installable_template,
    list_installable,
    publish_template,
    template_card,
    unpublish_template,
)
from backend.modules.app_templates.errors import (
    AppTemplateConflict,
    AppTemplateError,
    AppTemplateForbidden,
    AppTemplateNotFound,
)
from backend.modules.app_templates.install import execute_install
from backend.modules.app_templates.installs import list_installs
from backend.modules.app_templates.plan import InstallPlan, plan_install
from backend.modules.app_templates.update import execute_update, load_install
from backend.modules.app_templates.update_plan import UpdatePlan, UpdateResolutions, plan_update

__all__ = [
    "AppTemplateConflict",
    "AppTemplateError",
    "AppTemplateForbidden",
    "AppTemplateNotFound",
    "InstallBindings",
    "InstallPlan",
    "SocketChoice",
    "UpdatePlan",
    "UpdateResolutions",
    "active_template",
    "execute_install",
    "execute_update",
    "installable_template",
    "list_installable",
    "list_installs",
    "load_install",
    "plan_install",
    "plan_update",
    "publish_template",
    "template_card",
    "unpublish_template",
]
