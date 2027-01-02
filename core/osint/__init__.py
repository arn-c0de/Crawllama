"""OSINT (Open Source Intelligence) Module for CrawlLama.

This module provides advanced search operators, email intelligence,
phone number analysis, and AI-powered query enhancement.

⚖️ IMPORTANT - Legal & Ethical Use Only:
- ✅ Security Research
- ✅ Threat Intelligence
- ✅ Investigative Journalism
- ✅ Compliance & Due Diligence
- ✅ Academic Research
- ❌ NO Stalking, Harassment, or Illegal Activities

All OSINT operations are logged for compliance.
"""
from core._exports import lazy_exports

__version__ = "1.2.0"
_EXPORTS = {
    "OSINTQueryParser": ".query_parser",
    "SearchQuery": ".query_parser",
    "EmailIntelligence": ".email_intel",
    "PhoneIntelligence": ".phone_intel",
    "QueryEnhancer": ".query_enhancer",
    "OSINTCompliance": ".compliance",
    "SocialIntelligence": ".social_intel",
    "DomainIntelligence": ".domain_intel",
    "IPIntelligence": ".ip_intel",
    "CompanyIntelligence": ".company_intel",
    "CompanyHistoryIntelligence": ".company_history",
    "BreachManager": ".sources",
}
__all__ = list(_EXPORTS)
__getattr__ = lazy_exports(__name__, _EXPORTS)
