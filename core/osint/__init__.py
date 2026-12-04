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

from .company_intel import CompanyIntelligence
from .compliance import OSINTCompliance
from .domain_intel import DomainIntelligence
from .email_intel import EmailIntelligence
from .ip_intel import IPIntelligence
from .phone_intel import PhoneIntelligence
from .query_enhancer import QueryEnhancer
from .query_parser import OSINTQueryParser, SearchQuery
from .social_intel import SocialIntelligence
from .sources import BreachManager

__version__ = "1.2.0"
__all__ = [
    "OSINTQueryParser",
    "SearchQuery",
    "EmailIntelligence",
    "PhoneIntelligence",
    "QueryEnhancer",
    "OSINTCompliance",
    "SocialIntelligence",
    "DomainIntelligence",
    "IPIntelligence",
    "CompanyIntelligence",
    "BreachManager"
]
