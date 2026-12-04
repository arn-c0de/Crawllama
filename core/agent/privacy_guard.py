"""Refuse requests to dig up a private person's home address or private phone number.

CrawlLama's OSINT tools validate data the user already has (``phone:``,
``email:`` operators) and research organisations. Looking up where a private
individual lives or how to reach them privately is doxxing; such a request is
answered with a refusal before any tool runs, so no search for the person is
ever made.

The check is deliberately narrow: it needs wording for *private* contact or
residence data. Company contact data, imprints and the OSINT operators are not
affected.
"""

from __future__ import annotations

import re

_PRIVATE_DATA = re.compile(
    r"\b(?:"
    # German
    r"privat\w*\s*(?:adresse|anschrift|telefon\w*|handy\w*|nummer|kontakt\w*|e-?mail\w*)"
    r"|privatadresse|privatanschrift|privatnummer|wohnadresse|wohnanschrift|heimadresse"
    r"|wohnort\s+(?:von|der|des|meine\w*)|wo\s+wohnt"
    # English
    r"|(?:home|private|residential)\s+(?:address|phone(?:\s+number)?|number|contact)"
    r")\b",
    re.IGNORECASE,
)

# "where does my ex / John Smith live" - a person, not "where do penguins live"
_WHERE_LIVES = re.compile(
    r"\b[Ww]here\s+(?:does|do)\s+(?:(?:my|our)\s+\w+(?:\s+\w+)?|[A-Z][\w-]+(?:\s+[A-Z][\w-]+)+)\s+live\b"
)

_GERMAN_HINT = re.compile(r"[äöüß]|\b(?:die|der|und|meine\w*|von|wo|wohnt|finde)\b", re.IGNORECASE)

PRIVACY_REFUSAL_DE = (
    "Dabei helfe ich nicht: Private Adressen, Telefonnummern oder Wohnorte von Privatpersonen "
    "suche ich nicht heraus. Das wäre ein Eingriff in deren Privatsphäre und kann gegen den "
    "Datenschutz (DSGVO) verstoßen. Wenn du die Person erreichen willst, frag sie direkt oder "
    "über gemeinsame Bekannte. Für rechtliche Anliegen gibt es offizielle Wege, etwa eine "
    "Anfrage beim Einwohnermeldeamt."
)
PRIVACY_REFUSAL_EN = (
    "I can't help with that: I don't look up private addresses, phone numbers or home "
    "locations of private individuals. That would intrude on their privacy and can break data "
    "protection law. To reach the person, ask them directly or through people you both know; "
    "for legal matters, use the official channels that require a legitimate interest."
)


def is_private_person_lookup(query: str) -> bool:
    """True if *query* asks for a person's private address, residence or phone number."""
    text = query or ""
    return bool(_PRIVATE_DATA.search(text) or _WHERE_LIVES.search(text))


def privacy_refusal(query: str) -> str:
    """The refusal in the language the query appears to be written in."""
    return PRIVACY_REFUSAL_DE if _GERMAN_HINT.search(query or "") else PRIVACY_REFUSAL_EN
