"""Text cleaning and processing utilities."""
import logging
import os
import re
import warnings

from bs4 import BeautifulSoup, CData, NavigableString, Tag

from utils.patterns import EMAIL_RE, HTML_PARSER, has_min_phone_digits
from utils.tokens import CHARS_PER_TOKEN, rough_token_count
from utils.units import mb_to_bytes

logger = logging.getLogger("crawllama")

# "Text ." -> "Text." after joining inline strings with spaces.
# SECURITY (ReDoS): the lookbehind lets a match start only at the beginning of a
# whitespace run; without it a long run not followed by punctuation was
# rescanned from every position (40k newlines in one <p> took ~6 s).
_SPACE_BEFORE_PUNCT = re.compile(r"(?<!\s)\s+([.,;:!?])")
# Dates ("15.01.2024", "2024-01-15") also match the loose phone patterns
_DATE_LIKE = re.compile(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{4}-\d{1,2}-\d{1,2}")

_URL_RE = re.compile(r'https?://[^\s<>"{}|\\^`\[\]]+')

# Default size limit for PDF/DOCX text extraction
_MAX_DOCUMENT_SIZE_MB = 20

_BLOCK_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "p", "li",
                         "article", "footer", "header", "address", "div"})


def _block_text(soup: BeautifulSoup) -> list[str]:
    """Collect consecutive text runs in document order, filtering by enclosing block size."""
    runs: list[tuple[int, list[str]]] = []
    stack = [(soup, -1)]
    lengths: list[int] = []
    while stack:
        node, block = stack.pop()
        if isinstance(node, NavigableString):
            if block >= 0 and type(node) in (NavigableString, CData):
                text = node.strip()
                if text:
                    if not runs or runs[-1][0] != block:
                        runs.append((block, []))
                    runs[-1][1].append(text)
            continue
        if isinstance(node, Tag) and node.name in _BLOCK_TAGS:
            block = len(lengths)
            lengths.append(0)
        stack.extend((child, block) for child in reversed(node.contents))

    # A nested block can split its parent's text into several short runs.
    # Apply the minimum length to the parent as a whole.
    ordered = []
    for block, parts in runs:
        text = _SPACE_BEFORE_PUNCT.sub(r"\1", " ".join(parts))
        lengths[block] += len(text) + bool(lengths[block])
        ordered.append((block, text))
    return [text for block, text in ordered if lengths[block] > 15]


def _cut_at_word_boundary(text: str, max_chars: int, min_keep: int = 0) -> str:
    """Cut ``text`` to ``max_chars``, backing up to the last space.

    The cut only moves back to a space beyond index ``min_keep``; otherwise
    the hard cut at ``max_chars`` stands.
    """
    truncated = text[:max_chars]
    last_space = truncated.rfind(' ')
    return truncated[:last_space] if last_space > min_keep else truncated


# Try to import tiktoken for accurate token counting
try:
    import tiktoken
    TIKTOKEN_AVAILABLE = True
except ImportError:
    TIKTOKEN_AVAILABLE = False
    logger.debug("tiktoken not available, using approximate token counting")


class TextCleaner:
    """Unified text cleaning and processing with both char and token-based operations."""
    
    def __init__(self, model_name: str = "gpt-3.5-turbo"):
        """
        Initialize text cleaner.
        
        Args:
            model_name: Model name for tokenizer selection (for token-based operations)
        """
        self.model_name = model_name
        
        # Initialize tokenizer if tiktoken is available
        if TIKTOKEN_AVAILABLE:
            try:
                self.encoding = tiktoken.encoding_for_model(model_name)
                logger.debug(f"TextCleaner initialized with tiktoken: model={model_name}")
            except Exception as primary_error:
                try:
                    self.encoding = tiktoken.get_encoding("cl100k_base")
                    logger.debug("TextCleaner initialized with cl100k_base encoding")
                except Exception as e:
                    self.encoding = None
                    logger.warning(
                        "tiktoken encoding unavailable, using approximate token counting: "
                        f"{primary_error}; fallback error: {e}"
                    )
        else:
            self.encoding = None
    
    def estimate_tokens(self, text: str) -> int:
        """
        Estimate token count for text.
        
        Args:
            text: Input text
            
        Returns:
            Token count (accurate if tiktoken available, approximate otherwise)
        """
        if not text:
            return 0
        
        if self.encoding is not None:
            try:
                return len(self.encoding.encode(text))
            except Exception as e:
                logger.warning(f"tiktoken encoding failed: {e}")
                return rough_token_count(text)
        else:
            return rough_token_count(text)
    
    def truncate_by_tokens(self, text: str, max_tokens: int, ellipsis: str = "...") -> str:
        """
        Truncate text to fit within token limit (token-aware).
        
        Args:
            text: Text to truncate
            max_tokens: Maximum tokens allowed
            ellipsis: String to append if truncated
            
        Returns:
            Truncated text
        """
        if not text:
            return text
        
        estimated_tokens = self.estimate_tokens(text)
        
        if estimated_tokens <= max_tokens:
            return text
        
        # Use tiktoken for accurate truncation if available
        if self.encoding is not None:
            try:
                tokens = self.encoding.encode(text)
                truncated_tokens = tokens[:max_tokens]
                truncated = self.encoding.decode(truncated_tokens)
                logger.debug(f"Truncated by tokens: {estimated_tokens} -> {len(truncated_tokens)} tokens")
                return truncated + ellipsis
            except Exception as e:
                logger.warning(f"tiktoken truncation failed: {e}")
                # Fall through to approximate method
        
        # Fallback: approximate truncation
        max_chars = max_tokens * CHARS_PER_TOKEN
        truncated = _cut_at_word_boundary(text, max_chars, min_keep=max_chars // 2)

        logger.debug(f"Truncated by tokens (approximate): {estimated_tokens} -> ~{max_tokens} tokens")
        return truncated + ellipsis
    
    def truncate_by_chars(self, text: str, max_chars: int, ellipsis: str = "...") -> str:
        """
        Truncate text to maximum character length, breaking at word boundaries.
        
        Args:
            text: Text to truncate
            max_chars: Maximum number of characters
            ellipsis: String to append if truncated
            
        Returns:
            Truncated text
        """
        if len(text) <= max_chars:
            return text
        
        return _cut_at_word_boundary(text, max_chars) + ellipsis
    
    def clean_html(self, html: str, max_length: int | None = 8000) -> str:
        """
        Extract clean text from HTML, removing scripts and styles.
        
        Args:
            html: Raw HTML content
            max_length: Maximum length of output text (default 8000)
            
        Returns:
            Cleaned text content
        """
        # SECURITY: see HTML_PARSER (no XXE, linear-time on hostile markup)
        soup = BeautifulSoup(html, HTML_PARSER)
        
        # Remove scripts, styles, nav, aside
        for tag in soup(["script", "style", "nav", "aside"]):
            tag.decompose()
        
        combined = " ".join(_block_text(soup))

        # Clean up whitespace
        combined = re.sub(r'\s+', ' ', combined)
        combined = combined.strip()
        
        # Truncate if needed
        if max_length and len(combined) > max_length:
            combined = combined[:max_length] + "..."
        
        return combined
    
    def clean_whitespace(self, text: str) -> str:
        """
        Normalize whitespace in text.
        
        Args:
            text: Text to clean
            
        Returns:
            Cleaned text
        """
        # Replace multiple spaces with single space
        text = re.sub(r' +', ' ', text)
        
        # Replace multiple newlines with double newline
        text = re.sub(r'\n\s*\n+', '\n\n', text)
        
        # Remove leading/trailing whitespace
        text = text.strip()
        
        return text
    
    def extract_contact_info(self, html: str) -> dict:
        """
        Extract contact information from HTML.
        
        Args:
            html: Raw HTML content
            
        Returns:
            Dictionary with contact info (emails, phones, addresses)
        """
        # SECURITY: see HTML_PARSER (no XXE, linear-time on hostile markup)
        soup = BeautifulSoup(html, HTML_PARSER)
        # Separator: adjacent elements must not merge ("info@firma.de" +
        # "Impressum" became the address "info@firma.deImpressum").
        text = soup.get_text(" ")
        
        contact_info = {
            "emails": [],
            "phones": [],
            "addresses": []
        }
        
        # Extract emails
        emails = EMAIL_RE.findall(text)
        contact_info["emails"] = list(set(emails))
        
        # Extract phone numbers
        phone_patterns = [
            r'\+?\d{1,4}[-.\s]?\(?\d{1,4}\)?[-.\s]?\d{1,4}[-.\s]?\d{1,9}',
            r'\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}',
            r'\d{4,5}[-.\s]?\d{4,}'
        ]
        phones = []
        for pattern in phone_patterns:
            phones.extend(re.findall(pattern, text))
        contact_info["phones"] = [
            p for p in set(phones)
            if has_min_phone_digits(p) and not _DATE_LIKE.fullmatch(p.strip())
        ]
        
        return contact_info
    
    def extract_urls(self, text: str) -> list:
        """
        Extract URLs from text.
        
        Args:
            text: Text containing URLs
            
        Returns:
            List of extracted URLs
        """
        return _URL_RE.findall(text)
    
    def remove_urls(self, text: str) -> str:
        """
        Remove URLs from text.
        
        Args:
            text: Text containing URLs
            
        Returns:
            Text with URLs removed
        """
        return _URL_RE.sub('', text)


# Global instance for convenient access
_text_cleaner_instance = None

def get_text_cleaner(model_name: str = "gpt-3.5-turbo") -> TextCleaner:
    """
    Get or create global TextCleaner instance.
    
    Args:
        model_name: Model name for tokenizer
        
    Returns:
        TextCleaner instance
    """
    global _text_cleaner_instance
    if _text_cleaner_instance is None:
        _text_cleaner_instance = TextCleaner(model_name)
    return _text_cleaner_instance


# ============================================================================
# DEPRECATED: Legacy standalone functions (for backwards compatibility)
# ============================================================================


def _warn_deprecated(old_name: str, method_name: str) -> None:
    """Emit the DeprecationWarning of a legacy wrapper, attributed to its caller."""
    warnings.warn(
        f"{old_name}() is deprecated. Use get_text_cleaner().{method_name}() instead.",
        DeprecationWarning,
        stacklevel=3,
    )


def extract_contact_info(html: str) -> dict:
    """
    DEPRECATED: Use TextCleaner.extract_contact_info() instead.
    Extract contact information from HTML.
    """
    _warn_deprecated("extract_contact_info", "extract_contact_info")
    return get_text_cleaner().extract_contact_info(html)


def clean_html(html: str, max_length: int | None = 8000) -> str:
    """
    DEPRECATED: Use TextCleaner.clean_html() instead.
    Extract clean text from HTML.
    """
    _warn_deprecated("clean_html", "clean_html")
    return get_text_cleaner().clean_html(html, max_length)


def truncate_text(text: str, max_chars: int = 1000, ellipsis: str = "...") -> str:
    """
    DEPRECATED: Use TextCleaner.truncate_by_chars() instead.
    Truncate text to maximum length, breaking at word boundaries.
    """
    _warn_deprecated("truncate_text", "truncate_by_chars")
    return get_text_cleaner().truncate_by_chars(text, max_chars, ellipsis)


def clean_whitespace(text: str) -> str:
    """
    DEPRECATED: Use TextCleaner.clean_whitespace() instead.
    Normalize whitespace in text.
    """
    _warn_deprecated("clean_whitespace", "clean_whitespace")
    return get_text_cleaner().clean_whitespace(text)


def extract_urls(text: str) -> list:
    """
    DEPRECATED: Use TextCleaner.extract_urls() instead.
    Extract URLs from text.
    """
    _warn_deprecated("extract_urls", "extract_urls")
    return get_text_cleaner().extract_urls(text)


def remove_urls(text: str) -> str:
    """
    DEPRECATED: Use TextCleaner.remove_urls() instead.
    Remove URLs from text.
    """
    _warn_deprecated("remove_urls", "remove_urls")
    return get_text_cleaner().remove_urls(text)


# ============================================================================
# PDF and DOCX extraction (kept as standalone functions)
# ============================================================================


def extract_text_from_pdf(pdf_path: str, max_size_mb: int = _MAX_DOCUMENT_SIZE_MB, max_pages: int | None = None) -> str:
    """
    Extract text from a PDF file using PyPDF2.
    
    Args:
        pdf_path: Path to PDF file
        max_size_mb: Maximum file size in MB
        max_pages: Optional page limit
        
    Returns:
        Extracted text content
    """
    if os.path.getsize(pdf_path) > mb_to_bytes(max_size_mb):
        raise RuntimeError(f"PDF too large (>{max_size_mb}MB).")
    try:
        from PyPDF2 import PdfReader  # type: ignore
    except ImportError:
        raise RuntimeError("PyPDF2 not installed. Please add to requirements.txt.") from None
    reader = PdfReader(pdf_path)
    text = ""
    pages = reader.pages
    if max_pages is not None:
        pages = pages[:max_pages]
    for page in pages:
        text += page.extract_text() or ""
    return text


def extract_text_from_docx(docx_path: str, max_size_mb: int = _MAX_DOCUMENT_SIZE_MB) -> str:
    """
    Extract text from a DOCX file using python-docx.
    
    Args:
        docx_path: Path to DOCX file
        max_size_mb: Maximum file size in MB
        
    Returns:
        Extracted text content
    """
    if os.path.getsize(docx_path) > mb_to_bytes(max_size_mb):
        raise RuntimeError(f"DOCX too large (>{max_size_mb}MB).")
    try:
        import docx  # type: ignore
    except ImportError:
        raise RuntimeError("python-docx not installed. Please add to requirements.txt.") from None
    doc = docx.Document(docx_path)
    return "\n".join([para.text for para in doc.paragraphs])
