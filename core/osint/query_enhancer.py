"""AI-Powered Query Enhancement for OSINT.

Uses LLM to:
- Generate query variations and synonyms
- Suggest appropriate search operators
- Expand search context
- Identify relevant sources
"""

import logging
import re

from core.llm_client import OllamaClient
from core.osint._common import EMAIL_SYNTAX_RE

logger = logging.getLogger("crawllama")

_PHONE_QUERY_RE = re.compile(r'^\+?\d[\d\s\-\(\)]{7,}$')
_DOMAIN_QUERY_RE = re.compile(r'^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')

_SUGGESTABLE_OPERATORS = frozenset({'site', 'inurl', 'intext', 'intitle', 'filetype'})
_ENTITY_TYPES = frozenset({'person', 'company', 'email', 'phone', 'domain', 'topic'})


class QueryEnhancer:
    """Use AI to enhance and expand OSINT queries."""

    def __init__(self, llm_client: OllamaClient):
        """
        Initialize query enhancer.

        Args:
            llm_client: Ollama LLM client
        """
        self.llm = llm_client
        logger.info("Query Enhancer initialized")

    def generate_variations(self, query: str, max_variations: int = 5) -> list[str]:
        """
        Generate query variations for better coverage.

        Args:
            query: Original query
            max_variations: Maximum variations to generate

        Returns:
            List of query variations

        Example:
            >>> enhancer = QueryEnhancer(llm_client)
            >>> variations = enhancer.generate_variations("John Doe security researcher")
            >>> len(variations) > 0
            True
        """
        logger.info("Generating query variations")

        prompt = f"""Generate {max_variations} alternative search queries for the OSINT investigation of:
"{query}"

Use:
- Synonyms and related terms
- Alternative formulations
- Extended contexts (e.g. professional titles, organizations)
- More specific or broader terms

Respond ONLY with the variants, one per line. No numbering or explanations.

Example for input "Max Mustermann Software Engineer":
Max Mustermann Entwickler
Max Mustermann Programmierer
Max Mustermann Tech Lead
Max Mustermann Software Developer
Mustermann Software Engineering

Now for: "{query}"
"""

        try:
            response = self.llm.generate(
                prompt=prompt,
                system_prompt="You are an OSINT expert who optimizes search strategies."
            )

            # Parse variations
            variations = []
            for line in response.split('\n'):
                line = line.strip()
                # Remove numbering (1., 2., -, etc.)
                # only a list marker ("1.", "2)", "-"), not leading digits that
                # belong to the query ("3M company history", "2024 earnings")
                line = re.sub(r'^\s*(?:\d+[.)]|[-*•])\s+', '', line)
                if line and line != query:
                    variations.append(line)

            variations = variations[:max_variations]
            logger.info(f"Generated {len(variations)} query variations")

            return variations

        except Exception as e:
            logger.error(f"Failed to generate variations: {e}")
            return []

    def suggest_operators(self, query: str) -> dict[str, str]:
        """
        Suggest appropriate search operators for query.

        Args:
            query: Search query

        Returns:
            Dictionary with operator suggestions and reasoning

        Example:
            >>> enhancer = QueryEnhancer(llm_client)
            >>> ops = enhancer.suggest_operators("find John Doe LinkedIn")
            >>> 'site' in ops
            True
        """
        logger.info("Suggesting search operators")

        prompt = f"""Analyze this OSINT search query: "{query}"

Which search operators would improve the search?

Available operators:
- site: (specific domain, e.g. site:linkedin.com)
- inurl: (text in URL, e.g. inurl:profile)
- intext: (text in page content, e.g. intext:"email")
- intitle: (text in page title, e.g. intitle:"about")
- filetype: (file type, e.g. filetype:pdf)

Respond in format (WITHOUT additional text):
operator: value

Examples:
site: linkedin.com
inurl: profile
intext: "contact"

Now for: "{query}"
"""

        try:
            response = self.llm.generate(
                prompt=prompt,
                system_prompt="You are an OSINT expert. Respond only with operator: value, nothing else."
            )

            # Parse suggestions
            suggestions = {}
            for line in response.split('\n'):
                line = line.strip()
                if ':' in line and not line.startswith('#'):
                    operator, value = line.split(':', 1)
                    operator = operator.strip()
                    if operator in _SUGGESTABLE_OPERATORS:
                        suggestions[operator] = value.strip().strip('"')

            logger.info(f"Suggested {len(suggestions)} operators")
            return suggestions

        except Exception as e:
            logger.error(f"Failed to suggest operators: {e}")
            return {}

    def identify_entity_type(self, query: str) -> str:
        """
        Identify what type of entity is being searched.

        Args:
            query: Search query

        Returns:
            Entity type (person, company, email, phone, domain, topic)

        Example:
            >>> enhancer = QueryEnhancer(llm_client)
            >>> entity_type = enhancer.identify_entity_type("test@example.com")
            >>> entity_type
            'email'
        """
        # Simple pattern matching first
        stripped = query.strip()

        if EMAIL_SYNTAX_RE.match(stripped):
            return 'email'

        if _PHONE_QUERY_RE.match(stripped):
            return 'phone'

        if _DOMAIN_QUERY_RE.match(stripped) and ' ' not in stripped:
            return 'domain'

        # Use LLM for more complex detection
        prompt = f"""Analyze this OSINT search query: "{query}"

What type of entity is this?

Possible types:
- person (name of a person)
- company (company name)
- email (email address)
- phone (phone number)
- domain (website/domain)
- topic (topic or general question)

Respond ONLY with the type (one word):"""

        try:
            entity_type = self.llm.generate(
                prompt=prompt,
                system_prompt="You classify OSINT search queries. Respond only with the type."
            ).strip().lower()

            if entity_type in _ENTITY_TYPES:
                logger.info(f"Identified entity type: {entity_type}")
                return entity_type
            logger.warning(f"Invalid entity type: {entity_type}, defaulting to 'topic'")
            return 'topic'

        except Exception as e:
            logger.error(f"Failed to identify entity type: {e}")
            return 'topic'
