"""Common interface of the OSINT intel modules.

The modules grew separate entry points (``analyze_email``, ``lookup_ip``,
``analyze_username``, ...) and report methods (``format_results``,
``format_report``, ``generate_social_report``). Each keeps those names and adds
the two methods below, so a caller can treat every module alike.
"""
from importlib import import_module
from typing import Protocol, runtime_checkable


@runtime_checkable
class IntelModule(Protocol):
    """An intel module: analyze one target, render the result as text."""

    def analyze(self, target: str) -> dict:
        """Analyze *target*. Synchronous in every module: the asynchronous
        lookups (IP, social) run to completion inside."""
        ...

    def format(self, result: dict) -> str:
        """Render a result of :meth:`analyze` as a report."""
        ...


# Query type -> (module, class). Imported on demand like the package exports:
# some modules pull in optional or expensive dependencies.
INTEL_MODULES: dict[str, tuple[str, str]] = {
    'email_intelligence': ('.email_intel', 'EmailIntelligence'),
    'phone_intelligence': ('.phone_intel', 'PhoneIntelligence'),
    'domain_intelligence': ('.domain_intel', 'DomainIntelligence'),
    'ip_intelligence': ('.ip_intel', 'IPIntelligence'),
    'social_intelligence': ('.social_intel', 'SocialIntelligence'),
    'company_intelligence': ('.company_intel', 'CompanyIntelligence'),
}


def intel_module_class(query_type: str) -> type[IntelModule]:
    """The module class registered for *query_type* (KeyError if there is none)."""
    module, name = INTEL_MODULES[query_type]
    return getattr(import_module(module, __package__), name)


def intel_module(query_type: str, **options) -> IntelModule:
    """A new module instance for *query_type*; *options* go to its constructor."""
    return intel_module_class(query_type)(**options)
