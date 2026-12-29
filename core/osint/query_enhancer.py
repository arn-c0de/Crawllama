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
_MAX_SUGGESTED_SOURCES = 5

# Entity type -> guidance block of the expand_context() prompt
_CONTEXT_PROMPTS = {
    "person": """This person should be investigated. What additional information would be helpful?
- Professional information (title, company, industry)
- Social media (LinkedIn, Twitter, GitHub)
- Publications or contributions
- Geographic information (city, country)
""",
    "company": """This company should be investigated. What information is relevant?
- Official website
- Social media
- Press releases
- Employee profiles
- Registry data
""",
    "email": """This email address should be investigated. What is interesting?
- Associated social media profiles
- Associated domains/websites
- Publications with this email
- Professional profiles
""",
    "phone": """This phone number should be investigated. Which sources are useful?
- Phone directories
- Business listings
- Social media profiles
- Online reviews/ratings
""",
}
_DEFAULT_CONTEXT_PROMPT = "What should be investigated about this topic?"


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

    def expand_context(self, query: str, entity_type: str | None = None) -> str:
        """
        Expand query with additional context.

        Args:
            query: Original query
            entity_type: Type hint (person, company, email, phone)

        Returns:
            Expanded query with context

        Example:
            >>> enhancer = QueryEnhancer(llm_client)
            >>> expanded = enhancer.expand_context("John Doe", entity_type="person")
            >>> len(expanded) > len("John Doe")
            True
        """
        logger.info("Expanding search context")

        context_prompt = _CONTEXT_PROMPTS.get(entity_type, _DEFAULT_CONTEXT_PROMPT)

        prompt = f"""Query: "{query}"

{context_prompt}

Expand the search query with relevant context.
Respond with ONE expanded search query (max 15 words):"""

        try:
            expanded = self.llm.generate(
                prompt=prompt,
                system_prompt="You expand search queries with relevant context keywords."
            ).strip().strip('"')

            logger.info("Expanded search query")
            return expanded

        except Exception as e:
            logger.error(f"Failed to expand context: {e}")
            return query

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

        if _DOMAIN_QUERY_RE.match(stripped) and ' ' not in query:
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

    def suggest_sources(self, query: str, entity_type: str | None = None) -> list[str]:
        """
        Suggest relevant sources for research.

        Args:
            query: Search query
            entity_type: Entity type hint

        Returns:
            List of suggested sources

        Example:
            >>> enhancer = QueryEnhancer(llm_client)
            >>> sources = enhancer.suggest_sources("John Doe developer", "person")
            >>> 'linkedin.com' in sources or 'github.com' in sources
            True
        """
        if not entity_type:
            entity_type = self.identify_entity_type(query)

        logger.info("Suggesting sources")

        prompt = f"""For this OSINT investigation:
Query: "{query}"
Type: {entity_type}

Which online sources are most relevant?

Return 5 relevant domains/sources (one per line, domain only):

Example:
linkedin.com
github.com
twitter.com

Now for the investigation:
"""

        try:
            response = self.llm.generate(
                prompt=prompt,
                system_prompt="You recommend investigation sources. Respond only with domains, one per line."
            )

            # Parse sources
            sources = []
            for line in response.split('\n'):
                line = line.strip().lower()
                # Remove http://, https://, www.
                line = line.replace('http://', '').replace('https://', '').replace('www.', '')
                # Remove trailing slash
                line = line.rstrip('/')

                if line and '.' in line and ' ' not in line:
                    sources.append(line)

            sources = sources[:_MAX_SUGGESTED_SOURCES]
            logger.info(f"Suggested {len(sources)} sources")

            return sources

        except Exception as e:
            logger.error(f"Failed to suggest sources: {e}")
            return []
