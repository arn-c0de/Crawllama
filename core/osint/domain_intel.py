"""Domain Intelligence Module for OSINT.

Provides:
- Domain DNS resolution (A, AAAA, MX, TXT, NS records)
- IP geolocation with coordinates
- ASN information
- Reverse DNS lookup
- SSL/TLS certificate info hints
- Links to mapping services
- Domain age estimation via DNS records
"""

import logging
import re
import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any
from urllib.parse import quote

import requests

from core.osint._common import (
    DNS_ATTEMPT_TIMEOUT,
    DNS_TIMEOUT,
    IPWHOIS_URL,
    ipwhois_network,
    reverse_dns,
    tor_blocks_local_lookup,
    weighted_confidence,
)
from utils.http_response import request_provider
from utils.parallel_search import parallel_map
from utils.tor_mode import is_tor_enabled
from utils.validators import ascii_hostname, ip_block_reason, sanitize_for_logging, validate_url_ssrf_safe_pinned

logger = logging.getLogger("crawllama")

_DOMAIN_SYNTAX_RE = re.compile(
    r'^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$',
    re.IGNORECASE
)

_GEO_API_TIMEOUT = 5
_DNS_TIMEOUT = DNS_TIMEOUT
_SSL_PORT = 443
_SSL_CONNECT_TIMEOUT = 2

# Mapping services: (name, URL template with {lat}, {lon} and URL-quoted {label})
_MAP_SERVICES = (
    ('Google Maps', "https://www.google.com/maps?q={lat},{lon}"),
    ('OpenStreetMap', "https://www.openstreetmap.org/?mlat={lat}&mlon={lon}&zoom=12"),
    ('Bing Maps', "https://www.bing.com/maps?cp={lat}~{lon}&lvl=12"),
    # works on iOS/macOS
    ('Apple Maps', "http://maps.apple.com/?ll={lat},{lon}&q={label}"),
)

# Optional geolocation report lines: (result key, label)
_GEO_DETAIL_LABELS = (
    ('timezone', 'Timezone'),
    ('isp', 'ISP'),
    ('org', 'Organization'),
    ('as', 'ASN'),
)
_GEO_KEYS = (
    'country', 'country_code', 'region', 'city', 'latitude', 'longitude',
    'timezone', 'isp', 'org', 'as', 'source',
)
_MAX_TXT_DISPLAY_CHARS = 100


class DomainIntelligence:
    """Domain OSINT capabilities with IP geolocation."""

    def __init__(self):
        """Initialize domain intelligence."""
        logger.info("Domain Intelligence initialized")

    def analyze_domain(self, domain: str) -> dict:
        """
        Comprehensive domain analysis with geolocation.

        Args:
            domain: Domain name to analyze (e.g., 'example.com' or 'www.example.com')

        Returns:
            Dictionary with analysis results:
            {
                'domain': str,
                'valid': bool,
                'ips': List[str],
                'ipv6': List[str],
                'mx_records': List[str],
                'txt_records': List[str],
                'ns_records': List[str],
                'geolocation': Dict,
                'reverse_dns': List[str],
                'map_links': List[str],
                'asn_info': Dict,
                'ssl_info': Dict,
                'confidence': float
            }

        Example:
            >>> intel = DomainIntelligence()
            >>> result = intel.analyze_domain('example.com')
            >>> result['ips']
            ['93.184.216.34']
        """
        logger.info(f"Analyzing domain: {sanitize_for_logging(domain, 'domain')}")

        # Clean and validate domain
        clean_domain = self._clean_domain(domain)
        results = self._empty_analysis_results(clean_domain)

        # Validate domain syntax
        if not self._validate_domain_syntax(clean_domain):
            results['errors'].append("Invalid domain syntax")
            logger.warning(f"Invalid domain syntax: {sanitize_for_logging(clean_domain, 'domain')}")
            return results

        # SECURITY (SSRF / internal recon): resolve the addresses first. A name
        # that points into this host's networks (IP literals such as
        # "10.0.0.15", internal zones, "127.0.0.1.nip.io") gets no further
        # lookups: no internal DNS records, reverse DNS or port probe go back
        # to the caller, and no internal address goes to the geolocation API.
        # Same policy as IPIntelligence for non-public IPs.
        results['ips'], results['ipv6'] = parallel_map(
            lambda resolve: resolve(clean_domain), [self._resolve_a_records, self._resolve_aaaa_records]
        )
        if any(ip_block_reason(ip, clean_domain) for ip in results['ips'] + results['ipv6']):
            results['ips'], results['ipv6'] = [], []
            results['errors'].append(
                "Domain resolves to a private or reserved address - analysis skipped"
            )
            logger.warning("Domain analysis skipped: resolves to a non-public address")
            return results

        # Syntactically valid; a domain that resolves to nothing (or Tor mode,
        # where local resolution is skipped) stays valid with no results.
        results['valid'] = True
        if not results['ips'] and not results['ipv6']:
            # No address checked: MX/TXT/NS lookups would still query the
            # local resolver for internal-only zones, so they are skipped too.
            if tor_blocks_local_lookup("local DNS analysis"):
                results['errors'].append("Outbound proxy configured - local DNS analysis skipped")
                results['ssl_info'] = self._get_ssl_hints_unavailable(
                    clean_domain, 'SSL port check skipped while using a proxy'
                )
            else:
                results['errors'].append("No public address available - DNS analysis skipped")
                results['ssl_info'] = self._get_ssl_hints_unavailable(clean_domain)
            return results

        self._collect_dns_records(results, clean_domain)
        self._collect_reverse_dns(results)
        self._collect_geolocation(results, clean_domain)

        # SSL/TLS info hints, connected to the address checked above (a second
        # resolution could be rebound to an internal address).
        if results['ips']:
            results['ssl_info'] = self._get_ssl_hints(clean_domain, results['ips'][0])
        else:
            results['ssl_info'] = self._get_ssl_hints_unavailable(clean_domain)

        # Calculate confidence score
        results['confidence'] = self._calculate_confidence(results)

        logger.info(f"Domain analysis complete for {sanitize_for_logging(clean_domain, 'domain')}: {len(results['ips'])} IPs found")
        return results

    def analyze(self, target: str) -> dict:
        """IntelModule entry point."""
        return self.analyze_domain(target)

    def format(self, result: dict) -> str:
        """IntelModule report."""
        return self.format_results(result)

    @staticmethod
    def _empty_analysis_results(domain: str) -> dict:
        """Build the initial (empty) analysis results dictionary."""
        return {
            'domain': domain,
            'valid': False,
            'ips': [],
            'ipv6': [],
            'mx_records': [],
            'txt_records': [],
            'ns_records': [],
            'cname_records': [],
            'geolocation': {},
            'reverse_dns': [],
            'map_links': [],
            'asn_info': {},
            'ssl_info': {},
            'confidence': 0.0,
            'errors': []
        }

    def _collect_dns_records(self, results: dict, domain: str) -> None:
        """Resolve MX, TXT, NS and CNAME records (A/AAAA are resolved and checked first)."""
        lookups = {
            'mx_records': self._resolve_mx_records,
            'txt_records': self._resolve_txt_records,
            'ns_records': self._resolve_ns_records,
            'cname_records': self._resolve_cname_records,
        }
        records = parallel_map(lambda resolve: resolve(domain), list(lookups.values()))
        results.update(zip(lookups, records, strict=True))

    def _collect_reverse_dns(self, results: dict) -> None:
        """Perform reverse DNS lookups for the first resolved IPs."""
        names = parallel_map(self._reverse_dns_lookup, results['ips'][:3])  # Limit to first 3 IPs
        results['reverse_dns'].extend(name for name in names if name)

    def _collect_geolocation(self, results: dict, domain: str) -> None:
        """Geolocate the primary IP and generate map links if coordinates exist."""
        if not results['ips']:
            return

        primary_ip = results['ips'][0]
        results['geolocation'] = self._geolocate_ip(primary_ip)
        results['asn_info'] = self._get_asn_info(primary_ip)

        # Generate map links
        if results['geolocation'].get('latitude') and results['geolocation'].get('longitude'):
            results['map_links'] = self._generate_map_links(
                results['geolocation']['latitude'],
                results['geolocation']['longitude'],
                domain
            )

    def _clean_domain(self, domain: str) -> str:
        """Clean and normalize domain name."""
        # Remove protocol if present
        # Scheme in any case ("HTTPS://"), path, port, userinfo, trailing dot
        domain = re.sub(r'^[a-z][a-z0-9+.-]*://', '', domain.strip(), flags=re.IGNORECASE)
        domain = domain.split('/')[0].split('?')[0].split('#')[0]
        domain = domain.rsplit('@', 1)[-1]
        domain = domain.split(':')[0]
        domain = domain.lower().rstrip('.')
        # IDN ("münchen.de") -> punycode, which DNS and the syntax check expect.
        # Same IDNA 2008/UTS-46 encoding as the fetcher: the stdlib 'idna'
        # codec (IDNA 2003) maps "straße.de" to the different "strasse.de".
        try:
            domain = ascii_hostname(domain)
        except UnicodeError:
            pass  # left as is: the syntax check rejects it
        return domain

    def _validate_domain_syntax(self, domain: str) -> bool:
        """Validate domain name syntax."""
        return bool(_DOMAIN_SYNTAX_RE.match(domain))

    @staticmethod
    def _getaddrinfo_bounded(domain: str, family: int, seconds: float = _DNS_TIMEOUT) -> list:
        """getaddrinfo with a time limit.

        socket.setdefaulttimeout() does not bound getaddrinfo and changes the
        default for every socket other threads open meanwhile (two overlapping
        lookups could even leave it changed for good), so the lookup runs in a
        worker thread instead. Raises TimeoutError when it takes too long.
        """
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dns-lookup")
        try:
            future = pool.submit(socket.getaddrinfo, domain, None, family)
            try:
                return future.result(timeout=seconds)
            except FutureTimeoutError:
                raise TimeoutError(f"DNS lookup exceeded {seconds}s") from None
        finally:
            # do not wait for a hung resolver call
            pool.shutdown(wait=False)

    def _resolve_address_records(self, domain: str, family: int, label: str) -> list[str]:
        """Resolve A (IPv4) or AAAA (IPv6) records via getaddrinfo."""
        # Tor mode: getaddrinfo would leak the investigated domain to the
        # local DNS resolver, so skip the lookup.
        if tor_blocks_local_lookup(f"local {label} record lookup"):
            return []
        try:
            result = self._getaddrinfo_bounded(domain, family)
            ips = list({r[4][0] for r in result})
            logger.debug(f"Resolved {label} records for {sanitize_for_logging(domain, 'domain')}: {len(ips)}")
            return ips
        except socket.gaierror as e:
            logger.debug(f"Failed to resolve {label} records for {sanitize_for_logging(domain, 'domain')}: {e}")
            return []
        except TimeoutError:
            logger.warning(f"Timeout resolving {label} records for {sanitize_for_logging(domain, 'domain')}")
            return []
        except Exception as e:
            logger.error(
                f"Error resolving {label} records for {sanitize_for_logging(domain, 'domain')}: {type(e).__name__}"
            )
            return []

    def _resolve_a_records(self, domain: str) -> list[str]:
        """Resolve A records (IPv4) for domain."""
        return self._resolve_address_records(domain, socket.AF_INET, "A")

    def _resolve_aaaa_records(self, domain: str) -> list[str]:
        """Resolve AAAA records (IPv6) for domain."""
        return self._resolve_address_records(domain, socket.AF_INET6, "AAAA")

    def _resolve_dns_records(
        self,
        domain: str,
        record_type: str,
        formatter: Callable[[Any], str],  # the rdata class depends on record_type
        unavailable: list[str] | None = None,
    ) -> list[str]:
        """Resolve a DNS record type via dnspython, formatting each answer.

        ``unavailable`` is returned when dnspython is not installed (MX/TXT/NS
        surface a hint string; CNAME passes an empty list).
        """
        # Tor mode: dnspython queries the local resolver directly (raw UDP),
        # leaking the investigated domain. Skip the lookup.
        if tor_blocks_local_lookup(f"local {record_type} record lookup"):
            return []
        try:
            import dns.resolver
            resolver = dns.resolver.Resolver()
            resolver.timeout = DNS_ATTEMPT_TIMEOUT
            resolver.lifetime = _DNS_TIMEOUT
            answers = resolver.resolve(domain, record_type)
            records = [formatter(rdata) for rdata in answers]
            logger.debug("Resolved %s %s records", len(records), record_type)
            return records
        except ImportError:
            logger.warning(f"dnspython not installed, {record_type} lookup unavailable")
            return list(unavailable) if unavailable else []
        except dns.resolver.Timeout:
            logger.warning(f"Timeout resolving {record_type} records for {sanitize_for_logging(domain, 'domain')}")
            return []
        except Exception as e:
            logger.debug("Failed to resolve %s records (%s)", record_type, type(e).__name__)
            return []

    def _resolve_mx_records(self, domain: str) -> list[str]:
        """Resolve MX records for domain."""
        return self._resolve_dns_records(
            domain, 'MX',
            lambda r: f"{r.preference} {r.exchange.to_text()}",
            unavailable=["[dnspython required for MX records]"],
        )

    def _resolve_txt_records(self, domain: str) -> list[str]:
        """Resolve TXT records for domain."""
        return self._resolve_dns_records(
            domain, 'TXT',
            lambda r: b''.join(r.strings).decode('utf-8', errors='ignore'),
            unavailable=["[dnspython required for TXT records]"],
        )

    def _resolve_ns_records(self, domain: str) -> list[str]:
        """Resolve NS records for domain."""
        return self._resolve_dns_records(
            domain, 'NS', lambda r: r.to_text(),
            unavailable=["[dnspython required for NS records]"],
        )

    def _resolve_cname_records(self, domain: str) -> list[str]:
        """Resolve CNAME records for domain."""
        return self._resolve_dns_records(domain, 'CNAME', lambda r: r.to_text())

    def _reverse_dns_lookup(self, ip: str) -> str | None:
        """Perform reverse DNS lookup for IP (None in Tor mode or on failure)."""
        result = reverse_dns(ip)
        return result[0] if result else None

    def _geolocate_ip(self, ip: str) -> dict:
        """Geolocate an IP address using the HTTPS lookup provider."""
        geolocation = {'ip': ip, **dict.fromkeys(_GEO_KEYS), 'source': 'unavailable'}

        try:
            response = request_provider("GET", IPWHOIS_URL.format(ip=ip), timeout=_GEO_API_TIMEOUT)
            response.raise_for_status()
            if response.status_code != 200:
                return geolocation
            data = response.json()
            if isinstance(data, dict) and data.get('success') is True:
                geolocation.update({key: data.get(key) for key in _GEO_KEYS})
                geolocation.update(ipwhois_network(data), source='ipwho.is')
        except requests.RequestException as e:
            logger.debug("Geolocation lookup failed (%s)", type(e).__name__)

        return geolocation

    def _get_asn_info(self, ip: str) -> dict:
        """Get ASN information for IP (from geolocation data)."""
        # ASN info is typically included in geolocation response
        return {
            'ip': ip,
            'asn': None,
            'org': None,
            'note': 'ASN info included in geolocation data'
        }

    def _generate_map_links(self, lat: float, lon: float, label: str = "") -> list[dict]:
        """Generate links to various mapping services."""
        maps = [
            {'service': service, 'url': template.format(lat=lat, lon=lon, label=quote(label))}
            for service, template in _MAP_SERVICES
        ]
        # Coordinates are not logged to protect privacy
        logger.debug(f"Generated {len(maps)} map links")
        return maps

    @staticmethod
    def _get_ssl_hints_unavailable(domain: str, note: str = 'No public IPv4 address to check') -> dict:
        """SSL hints when the domain has no (public) IPv4 address to probe."""
        return {
            'domain': domain,
            'port_443_open': False,
            'cert_available': False,
            'note': note,
        }

    def _get_ssl_hints(self, domain: str, ip: str | None = None) -> dict:
        """Get SSL/TLS certificate hints.

        ``ip`` is the already validated address to connect to. Without it the
        domain is resolved here and every address must be public.
        """
        ssl_info = self._get_ssl_hints_unavailable(
            domain, 'Full SSL inspection requires additional libraries (ssl, OpenSSL)'
        )

        # Tor mode: a raw TCP connect bypasses the SOCKS proxy entirely
        # (direct packets + local DNS resolution of the domain). Skip it.
        if tor_blocks_local_lookup("raw-socket SSL port check"):
            ssl_info['note'] = (
                'SSL port check skipped in Tor mode while using a proxy'
                if is_tor_enabled() else 'SSL port check skipped while using a proxy'
            )
            return ssl_info

        # Quick check if port 443 is open
        try:
            if ip is None:
                is_safe, _error, ip = validate_url_ssrf_safe_pinned(
                    f"https://{domain}/", check_dns_rebinding=False
                )
                if not is_safe or ip is None:
                    ssl_info['note'] = 'Port check skipped: domain does not resolve to a public address'
                    return ssl_info
            elif ip_block_reason(ip, domain):
                ssl_info['note'] = 'Port check skipped: address is not public'
                return ssl_info

            family = socket.AF_INET6 if ':' in ip else socket.AF_INET
            sock = socket.socket(family, socket.SOCK_STREAM)
            sock.settimeout(_SSL_CONNECT_TIMEOUT)
            result = sock.connect_ex((ip, _SSL_PORT))
            sock.close()

            if result == 0:
                ssl_info['port_443_open'] = True
                ssl_info['cert_available'] = True
                logger.debug("Port 443 open")
            else:
                logger.debug("Port 443 closed")

        except Exception as e:
            logger.debug("SSL port check failed (%s)", type(e).__name__)

        return ssl_info

    def _calculate_confidence(self, results: dict) -> float:
        """Calculate confidence score based on available data."""
        def found(records: list[str]) -> list[str]:
            # "[dnspython required ...]" hints are not records
            return [r for r in records if not r.startswith('[')]

        return weighted_confidence([
            (results['ips'], 0.3),
            (results['geolocation'].get('latitude'), 0.2),
            (found(results['mx_records']), 0.15),
            (found(results['ns_records']), 0.15),
            (found(results['txt_records']), 0.1),
            (results['reverse_dns'], 0.1),
        ])

    def format_results(self, results: dict) -> str:
        """Format domain analysis results for display."""
        if not results['valid']:
            return f"❌ Invalid domain: {results['domain']}\nErrors: {', '.join(results['errors'])}"

        output = [
            f"🌐 Domain Analysis: {results['domain']}",
            f"   Confidence: {results['confidence']:.1%}",
            "",
        ]
        output.extend(f"⚠️ {error}" for error in results['errors'])
        output.extend(self._format_ip_lines(results))
        output.extend(self._format_geolocation_lines(results['geolocation']))
        output.extend(self._format_map_link_lines(results['map_links']))
        output.extend(self._format_dns_record_lines(results))
        output.extend(self._format_reverse_dns_lines(results['reverse_dns']))
        output.extend(self._format_ssl_lines(results['ssl_info']))

        return "\n".join(output)

    @staticmethod
    def _format_bullet_section(title: str, items: list[str]) -> list[str]:
        """Format a section header plus bulleted items; empty list if no items."""
        if not items:
            return []
        return [title] + [f"   • {item}" for item in items] + [""]

    def _format_ip_lines(self, results: dict) -> list[str]:
        """Format IPv4 and IPv6 address sections."""
        lines = self._format_bullet_section("📍 IPv4 Addresses:", results['ips'])
        lines += self._format_bullet_section(
            "📍 IPv6 Addresses:", results['ipv6'][:3]  # Limit display
        )
        return lines

    @staticmethod
    def _format_geolocation_lines(geo: dict) -> list[str]:
        """Format the geolocation section."""
        if not geo.get('latitude'):
            return []

        lines = ["🗺️  Geolocation:"]
        if geo.get('city') and geo.get('country'):
            lines.append(f"   Location: {geo['city']}, {geo['country']} ({geo.get('country_code', '')})")
        lines.append(f"   Coordinates: {geo['latitude']}, {geo['longitude']}")
        lines.extend(f"   {label}: {geo[key]}" for key, label in _GEO_DETAIL_LABELS if geo.get(key))
        lines.append("")
        return lines

    def _format_map_link_lines(self, map_links: list[dict]) -> list[str]:
        """Format the map links section."""
        items = [f"{map_link['service']}: {map_link['url']}" for map_link in map_links]
        return self._format_bullet_section("🗺️  Map Links:", items)

    def _format_dns_record_lines(self, results: dict) -> list[str]:
        """Format MX, NS, TXT and CNAME record sections."""
        lines = self._format_bullet_section(
            "📧 MX Records (Mail Servers):", results['mx_records'][:5]
        )
        lines += self._format_bullet_section(
            "🔧 NS Records (Name Servers):", results['ns_records']
        )

        # Truncate long TXT records, limit to first 3
        txt_items = [
            txt[:_MAX_TXT_DISPLAY_CHARS] + "..." if len(txt) > _MAX_TXT_DISPLAY_CHARS else txt
            for txt in results['txt_records'][:3]
        ]
        lines += self._format_bullet_section("📝 TXT Records:", txt_items)
        lines += self._format_bullet_section("🔗 CNAME Records:", results['cname_records'])
        return lines

    def _format_reverse_dns_lines(self, reverse_dns: list[str]) -> list[str]:
        """Format the reverse DNS section."""
        return self._format_bullet_section("🔄 Reverse DNS:", reverse_dns)

    @staticmethod
    def _format_ssl_lines(ssl_info: dict) -> list[str]:
        """Format the SSL/TLS section."""
        if not ssl_info.get('port_443_open'):
            return []
        return ["🔒 SSL/TLS:", "   Port 443: Open ✓", ""]
