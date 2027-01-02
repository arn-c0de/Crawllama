"""Pydantic request/response models for the CrawlLama API.

Moved out of ``app.py`` so the endpoint module stays focused on wiring. The
query-bearing models share the same ``sanitize_query`` based validation.
"""
import re
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from api.constants import MAX_QUERY_LENGTH
from core.robustness import normalize_query_text
from utils.validators import sanitize_query

MAX_COMPANY_NAME_LENGTH = 200
_COMPLEXITY_LEVELS = frozenset({"low", "mid", "high"})
_ROLE_NAMES = frozenset({"admin", "user", "read_only"})


def _sanitize_query_input(value: str) -> str:
    """Reject empty queries and strip injection attempts (shared by all query models)."""
    if not value or not value.strip():
        raise ValueError("Query cannot be empty")
    sanitized = sanitize_query(value)
    if len(sanitized) > MAX_QUERY_LENGTH:
        raise ValueError(f"Query too long (max {MAX_QUERY_LENGTH} characters)")
    return sanitized


SanitizedQuery = Annotated[str, AfterValidator(_sanitize_query_input)]


def _optional_code(value: str | None, normalize, pattern: str, error: str) -> str | None:
    """Sanitize and normalize an optional short code; raise *error* unless it matches."""
    if value is None:
        return value
    sanitized = normalize(sanitize_query(value))
    if not re.fullmatch(pattern, sanitized):
        raise ValueError(error)
    return sanitized


class _QueryOptions(BaseModel):
    """Input shared by standard and adaptive queries."""
    query: SanitizedQuery = Field(..., description="Search query", min_length=1, max_length=MAX_QUERY_LENGTH)
    use_tools: bool = Field(True, description="Allow search tools, page retrieval and multi-hop reasoning")

    @field_validator("query", mode="before")
    @classmethod
    def normalize_query(cls, value):
        # Normalize before markup validation and routing, without allowing
        # oversized input to pass the field length check by collapsing spaces.
        if isinstance(value, str) and len(value) <= MAX_QUERY_LENGTH:
            return normalize_query_text(value)
        return value


class QueryRequest(_QueryOptions):
    """Query request model."""
    use_multihop: bool = Field(False, description="Use multi-hop reasoning")
    max_hops: int | None = Field(3, description="Maximum reasoning hops", ge=1, le=5)
    stream: bool = Field(False, description="Stream response (not yet implemented, reserved for future use)")


class QueryResponse(BaseModel):
    """Query response model."""
    answer: str
    confidence: float | None = None
    steps: int | None = None
    search_queries: list[str] | None = None
    reasoning_path: list[str] | None = None
    elapsed_time: float
    cached: bool = False


class AdaptiveQueryRequest(_QueryOptions):
    """Adaptive query request model."""
    force_complexity: str | None = Field(None, description="Force complexity level: low, mid, high")
    enable_escalation: bool = Field(True, description="Enable confidence-based escalation")

    @field_validator('force_complexity')
    @classmethod
    def validate_complexity(cls, v):
        """Validate complexity level."""
        if v is not None and v.lower() not in _COMPLEXITY_LEVELS:
            raise ValueError("force_complexity must be 'low', 'mid', or 'high'")
        return v.lower() if v else None


class AdaptiveQueryResponse(BaseModel):
    """Adaptive query response model."""
    answer: str
    confidence: float | None = None
    strategy: dict[str, Any]
    metadata: dict[str, Any]
    steps: int | None = None
    search_queries: list[str] | None = None
    reasoning_path: list[str] | None = None


class HealthResponse(BaseModel):
    """Health check response."""
    status: str
    timestamp: str
    version: str
    components: dict[str, str]


class StatsResponse(BaseModel):
    """Statistics response."""
    agent_stats: dict[str, Any]
    resource_stats: dict[str, Any]
    uptime: float


class RoleAssignmentRequest(BaseModel):
    """Role assignment request model."""
    api_key_to_manage: SecretStr = Field(..., description="API key identifying the account, active or retired", min_length=8)
    role: str = Field(..., description="Role to assign: admin, user, or read_only")

    @field_validator('role')
    @classmethod
    def validate_role(cls, v):
        """Validate role value."""
        if v.lower() not in _ROLE_NAMES:
            raise ValueError("Role must be one of: admin, user, read_only")
        return v.lower()


class RoleRevocationRequest(BaseModel):
    """Request the removal of the role assigned to a key's principal."""
    api_key_to_revoke: SecretStr = Field(..., description="API key identifying the account, active or retired")


class APIKeyGenerateRequest(BaseModel):
    """API key generation request."""
    user_id: str | None = Field(None, description="User ID (defaults to current user)")
    expiry_days: int | None = Field(90, description="Days until expiration (0 = no expiry)", ge=0, le=365)


class ConfigUpdateRequest(BaseModel):
    """Configuration update request model."""
    category: str = Field(..., description="Config category (llm, search, rag, cache, osint, etc.)")
    key: str = Field(..., description="Configuration key to update")
    value: Any = Field(..., description="New value")


class MemoryRequest(BaseModel):
    """Memory operation request model."""
    category: str = Field(..., max_length=50, description="Memory category (email, phone, ip, username, domain, note)")
    value: str = Field(..., max_length=MAX_QUERY_LENGTH, description="Value to remember")


class ForgetRequest(BaseModel):
    """Forget operation request model."""
    model_config = ConfigDict(extra="forbid")
    category: str = Field(..., min_length=1, description="Category to forget or 'all' for everything")
    value: str | None = Field(None, min_length=1, description="Specific value to forget")

    @model_validator(mode="after")
    def validate_scope(self):
        if self.value is not None and (not self.value.strip() or self.category == "all"):
            raise ValueError("A specific value requires a single category and a nonblank value")
        return self



class OSINTRequest(BaseModel):
    """OSINT query request model."""
    query: SanitizedQuery = Field(..., description="OSINT query with operators (email:, phone:, ip:, etc.)", min_length=1, max_length=MAX_QUERY_LENGTH)


def _company_name(value: str) -> str:
    """Sanitized company name, never empty or too long."""
    if not value or not value.strip():
        raise ValueError("Company name cannot be empty")
    sanitized = sanitize_query(value)
    if len(sanitized) > MAX_COMPANY_NAME_LENGTH:
        raise ValueError(f"Company name too long (max {MAX_COMPANY_NAME_LENGTH} characters)")
    return sanitized


class ArchiveCoverageRequest(BaseModel):
    """Which website the archive is asked about."""
    company_name: str = Field(..., description="Company name or its domain", min_length=1, max_length=MAX_COMPANY_NAME_LENGTH)
    domain: str | None = Field(None, description="Website of the company, e.g. example.com; searched for if missing", max_length=253)

    @field_validator('company_name')
    @classmethod
    def sanitize_company_name(cls, v):
        """Sanitize company name input."""
        return _company_name(v)


class CompanyHistoryRequest(ArchiveCoverageRequest):
    """Company history request model."""
    from_year: int | None = Field(None, description="First year to compare", ge=1996, le=9999)
    to_year: int | None = Field(None, description="Last year to compare", ge=1996, le=9999)

    @model_validator(mode="after")
    def validate_years(self):
        if self.from_year and self.to_year and self.from_year > self.to_year:
            raise ValueError("from_year must not be after to_year")
        return self


class CompanyOSINTRequest(BaseModel):
    """Company OSINT request model."""
    company_name: str = Field(..., description="Company name to investigate", min_length=1, max_length=MAX_COMPANY_NAME_LENGTH)
    country: str | None = Field(None, description="Optional country hint (e.g., DE, US)")
    region: str | None = Field(None, description="Optional search region hint (e.g., de-de, us-en)")
    language: str | None = Field(None, description="Optional language hint (e.g., de, en)")

    @field_validator('company_name')
    @classmethod
    def sanitize_company_name(cls, v):
        """Sanitize company name input."""
        return _company_name(v)

    @field_validator('country')
    @classmethod
    def sanitize_country(cls, v):
        """Validate optional country code (ISO-2)."""
        return _optional_code(
            v, str.upper, r"[A-Z]{2}", "country must be ISO-2 format, e.g. DE or US"
        )

    @field_validator('region')
    @classmethod
    def sanitize_region(cls, v):
        """Validate optional region hint (xx-xx)."""
        return _optional_code(
            v, str.lower, r"[a-z]{2}-[a-z]{2}", "region must be format xx-xx, e.g. de-de or us-en"
        )

    @field_validator('language')
    @classmethod
    def sanitize_language(cls, v):
        """Validate optional language code (ISO-2)."""
        return _optional_code(
            v, str.lower, r"[a-z]{2}", "language must be ISO-2 format, e.g. de or en"
        )
