"""IP Address Intelligence Module for OSINT.

Provides comprehensive IP address analysis without API keys:
- Geolocation information
- ISP and organization details
- Network range and routing info
- Security reputation checks
- Reverse DNS lookups
- Port scan detection
- VPN/Proxy detection
- Abuse database checks
"""

import asyncio
import ipaddress
import json
import logging
import re
import time
from collections.abc import Coroutine
from typing import Any

import aiohttp

from core.osint._common import (
    DEFAULT_USER_AGENTS,
    IPWHOIS_URL,
    ip_api_geo,
    ipwhois_network,
    reverse_dns,
    run_async,
)
from utils import tor_mode
from utils.http_response import PROVIDER_BODY_LIMIT, request_provider
from utils.privacy import redact_coordinates
from utils.proxy_validator import ProxyValidator
from utils.sanitize import sanitize_for_logging

logger = logging.getLogger(__name__)

# Networks (AS numbers) of common cloud and hosting providers. Address prefixes are
# no substitute: blocks such as 3.0.0.0/8 or 18.0.0.0/8 have several owners.
_CLOUD_HOSTING_ASNS = frozenset({
    16509, 14618,  # Amazon
    396982,  # Google Cloud
    8075,  # Microsoft
    31898,  # Oracle Cloud
    14061,  # DigitalOcean
    63949,  # Akamai (Linode)
    20473,  # Vultr
    24940,  # Hetzner
    16276,  # OVH
    12876,  # Scaleway
    51167,  # Contabo
    45102,  # Alibaba Cloud
    132203,  # Tencent Cloud
})
_AS_NUMBER_RE = re.compile(r'(?:AS)?(\d+)\b', re.IGNORECASE)

# Reverse-DNS hostname fragments that hint at an anonymizing service
_VPN_HOSTNAME_INDICATORS = ('vpn', 'proxy', 'tor', 'relay')
# Whole name parts only ("vpn3.example.net", "tor-exit.example.org"): a substring
# test also flags "storage-01", "monitor" or "operator".
_VPN_HOSTNAME_RE = re.compile(
    r'(?:^|[.\-_])(?:' + '|'.join(_VPN_HOSTNAME_INDICATORS) + r')\d*(?=$|[.\-_])'
)

# Our geolocation keys -> provider response fields
_SERVICE_GEO_FIELDS = {
    'ipinfo': {
        'city': 'city',
        'region': 'region',
        'country': 'country',
        'location': 'loc',
        'organization': 'org',
        'timezone': 'timezone',
    },
    'ipwhois': {
        'continent': 'continent',
        'country': 'country',
        'country_code': 'country_code',
        'region': 'region',
        'city': 'city',
        'latitude': 'latitude',
        'longitude': 'longitude',
        'postal_code': 'postal',
        'is_eu': 'is_eu',
    },
}

# (ipaddress attribute, classification label), in report order
_IP_CLASS_FLAGS = (
    ('is_private', 'private'),
    ('is_multicast', 'multicast'),
    ('is_reserved', 'reserved'),
    ('is_loopback', 'loopback'),
)


def _coordinates(geo: dict) -> tuple[float, float] | None:
    """Latitude and longitude of ``geo`` as numbers, or None if one is missing.

    0 is a coordinate (the equator, the prime meridian), and a provider may
    send the values as strings.
    """
    try:
        return float(geo['latitude']), float(geo['longitude'])
    except (KeyError, TypeError, ValueError):
        return None


# Reputation score (0-100) above which an address counts as good / suspicious
_REPUTATION_GOOD = 70
_REPUTATION_SUSPICIOUS = 30
_REPORT_RULE_WIDTH = 50
_SESSION_TIMEOUT_SECONDS = 30


async def _read_provider_body(response: aiohttp.ClientResponse) -> bytearray:
    body = bytearray()
    async for chunk in response.content.iter_chunked(8192):
        if len(body) + len(chunk) > PROVIDER_BODY_LIMIT:
            raise ValueError("Provider response exceeds size limit")
        body.extend(chunk)
    return body


def _service_geo(service: str, data: dict) -> dict:
    """Geolocation values of one lookup service under our key names."""
    if service == 'ip_api':
        return ip_api_geo(data, org_key='organization', as_key='as_number')
    geo = {key: data.get(field) for key, field in _SERVICE_GEO_FIELDS.get(service, {}).items()}
    if service == 'ipwhois':
        network = ipwhois_network(data)
        geo.update(organization=network['org'], as_number=network['as'], isp=network['isp'], timezone=network['timezone'])
    return geo


def _is_cloud_network(geo: dict) -> bool:
    """True if a service's AS number (16509, "AS16509 Amazon...") is a known cloud provider."""
    # ipinfo has no AS field; its organization reads "AS14618 Amazon.com, Inc."
    organization = str(geo.get('organization') or '')
    value = geo.get('as_number') or (organization if organization.upper().startswith('AS') else '')
    match = _AS_NUMBER_RE.match(str(value))
    return match is not None and int(match.group(1)) in _CLOUD_HOSTING_ASNS


def _service_succeeded(service: str, data: Any) -> bool:
    """True if a lookup service returned usable data, not just an error body.

    ip-api reports failures as {"status": "fail"}, ipwhois as {"success": false}:
    non-empty and without an "error" key, so they used to count as successes.
    """
    if not data or not isinstance(data, dict) or 'error' in data:
        return False
    if service == 'ip_api':
        return data.get('status') == 'success'
    if service == 'ipwhois':
        return data.get('success') is True
    return True


def _merge_known(target: dict, values: dict) -> None:
    """Update *target* with the non-empty *values* only.

    A plain update let a later service without e.g. a city (None) erase the
    city an earlier service had found.
    """
    target.update({k: v for k, v in values.items() if v not in (None, "")})


class IPIntelligence:
    """IP address intelligence without API requirements."""

    def __init__(self):
        """Initialize IP intelligence."""
        self.session: aiohttp.ClientSession | None = None

        # Free IP lookup services (no API key required)
        self.lookup_services = {
            'ipinfo': {
                'url': 'https://ipinfo.io/{ip}/json',  # without /json: an HTML page
                'type': 'json'
            },
            'ipwhois': {
                'url': IPWHOIS_URL,
                'type': 'json'
            },
        }

        # Common user agents for web scraping
        self.user_agents = DEFAULT_USER_AGENTS

    async def __aenter__(self):
        """Async context manager entry."""
        self.session = self._new_session()
        return self

    def _new_session(self) -> aiohttp.ClientSession:
        return aiohttp.ClientSession(
            connector=tor_mode.aiohttp_connector(),
            timeout=aiohttp.ClientTimeout(total=_SESSION_TIMEOUT_SECONDS),
            headers={'User-Agent': self.user_agents[0]}
        )

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        if self.session:
            await self.session.close()
            self.session = None

    def validate_ip(self, ip: str) -> tuple[bool, str, str]:
        """
        Validate IP address and determine type.
        
        Args:
            ip: IP address string
            
        Returns:
            Tuple of (is_valid, ip_type, normalized_ip)
        """
        try:
            if "%" in ip:
                return False, "Invalid", ip
            ip_obj = ipaddress.ip_address(ip.strip())
            ip_type = 'IPv6' if ip_obj.version == 6 else 'IPv4'

            # Check for special IP ranges
            # Loopback first: 127.0.0.0/8 and ::1 also count as private
            if ip_obj.is_loopback:
                return True, f'{ip_type}_Loopback', str(ip_obj)
            if ip_obj.is_private:
                return True, f'{ip_type}_Private', str(ip_obj)
            if ip_obj.is_multicast:
                return True, f'{ip_type}_Multicast', str(ip_obj)
            if ip_obj.is_reserved or not ip_obj.is_global:
                # Not routable on the internet (e.g. CGNAT 100.64.0.0/10)
                return True, f'{ip_type}_Reserved', str(ip_obj)
            return True, f'{ip_type}_Public', str(ip_obj)

        except ValueError:
            return False, 'Invalid', ip

    async def lookup_ip(self, ip: str) -> dict[str, Any]:
        """
        Comprehensive IP address lookup.
        
        Args:
            ip: IP address to analyze
            
        Returns:
            Dictionary with comprehensive IP information
        """
        logger.info(f"Starting IP intelligence lookup for: {sanitize_for_logging(ip)}")

        # Validate IP address
        is_valid, ip_type, normalized_ip = self.validate_ip(ip)
        if not is_valid:
            return {
                'ip': ip,
                'valid': False,
                'error': 'Invalid IP address format',
                'type': ip_type
            }

        result = {
            'ip': normalized_ip,
            'original_input': ip,
            'valid': True,
            'type': ip_type,
            'geolocation': {},
            'network_info': {},
            'security_info': {},
            'reputation': {},
            'reverse_dns': None,
            'service_results': {},
            'analysis_timestamp': int(time.time())
        }

        # Skip external lookups for private/special IPs
        # Only public addresses go to the external lookup services: multicast
        # used to be sent out too, though no service has data for it.
        if not ip_type.endswith('_Public'):
            result['geolocation'] = {'note': 'Private/Reserved IP - no external geolocation available'}
            result['network_info'] = {'type': 'Private/Reserved network'}
            return result

        if self.session is None:
            # Called without an active context: this lookup opens (and closes) a session
            # of its own. It is not stored on the instance, so that an overlapping
            # lookup on a shared instance cannot pick it up and lose it halfway.
            async with self._new_session() as session:
                lookup_results = await self._run_lookups(normalized_ip, session)
        else:
            # Already inside ``async with IPIntelligence()``: reuse its session
            lookup_results = await self._run_lookups(normalized_ip, self.session)
        self._merge_lookup_results(result, lookup_results)
        self._apply_reverse_dns_vpn_hint(result)
        result = self._aggregate_results(result)

        logger.info(f"IP lookup completed for {sanitize_for_logging(normalized_ip)}")
        return result

    def analyze(self, target: str) -> dict:
        """IntelModule entry point: the lookup itself is asynchronous."""
        return run_async(self.lookup_ip(target))

    def format(self, result: dict) -> str:
        """IntelModule report."""
        return self.format_results(result)

    async def _run_lookups(self, ip: str, session: aiohttp.ClientSession) -> list:
        """Run geolocation, reverse-DNS and security lookups concurrently."""
        tasks: list[Coroutine[Any, Any, dict]] = [
            self._lookup_service(service_name, config, ip, session)
            for service_name, config in self.lookup_services.items()
        ]
        tasks.append(self._reverse_dns_lookup(ip))
        tasks.append(self._security_checks(ip))
        return await asyncio.gather(*tasks, return_exceptions=True)

    def _merge_lookup_results(self, result: dict[str, Any], lookup_results: list) -> None:
        """Merge concurrent lookup outputs into the result dict in place."""
        for i, task_result in enumerate(lookup_results):
            if isinstance(task_result, Exception):
                logger.warning(f"Task {i} failed: {task_result}")
                continue
            if not isinstance(task_result, dict):
                continue
            if 'service' in task_result:
                result['service_results'][task_result['service']] = task_result.get('data', {})
            elif 'reverse_dns' in task_result:
                result['reverse_dns'] = task_result['reverse_dns']
            elif 'security' in task_result:
                result['security_info'] = task_result['security']

    async def _provider_response(
        self, url: str, session: aiohttp.ClientSession | None = None,
    ) -> tuple[int, bytes | bytearray, str | None]:
        """Fetch *url* through the proxy, *session*, or the session of the active context."""
        proxy_validator = ProxyValidator.load_from_env()
        if not tor_mode.is_tor_enabled() and proxy_validator.is_configured():
            proxied = await asyncio.to_thread(
                request_provider, "GET", url, timeout=_SESSION_TIMEOUT_SECONDS,
                headers={"User-Agent": self.user_agents[0]}, proxies=proxy_validator.proxies_for_url(url),
            )
            return proxied.status_code, proxied.content, proxied.encoding

        session = session or self.session
        if session is None:
            raise RuntimeError("IP lookup needs an open session")
        async with session.get(url, allow_redirects=False) as response:
            body = await _read_provider_body(response) if response.status == 200 else b""
            return response.status, body, response.charset

    async def _lookup_service(
        self, service_name: str, config: dict, ip: str, session: aiohttp.ClientSession | None = None,
    ) -> dict:
        """Lookup IP using specific service."""
        try:
            url = config['url'].format(ip=ip)

            status, body, encoding = await self._provider_response(url, session)
            if status != 200:
                logger.warning("Service %s returned status %d", service_name, status)
                return {'service': service_name, 'data': {}, 'error': f'HTTP {status}'}
            if config['type'] == 'json':
                return {'service': service_name, 'data': json.loads(body)}
            return {'service': service_name, 'data': {'raw': body.decode(encoding or "utf-8", errors="replace")}}

        except Exception as e:
            logger.error("Error querying %s (%s)", service_name, type(e).__name__)
            return {'service': service_name, 'data': {}, 'error': type(e).__name__}

    async def _reverse_dns_lookup(self, ip: str) -> dict:
        """Perform reverse DNS lookup (skipped in Tor mode, see reverse_dns)."""
        result = await asyncio.to_thread(reverse_dns, ip)
        if result is None:
            return {'reverse_dns': None}
        hostname, aliases = result
        return {'reverse_dns': {'hostname': hostname, 'aliases': aliases}}

    async def _security_checks(self, ip: str) -> dict:
        """Perform basic security reputation checks."""
        security_info: dict[str, Any] = {
            'reputation_score': None,  # 0-100 scale; None until a reputation source is wired in
            'threat_indicators': [],
            'classifications': [],
            'last_seen_malicious': None,
            'is_tor_exit': False,
            'is_vpn': False,
            'is_proxy': False,
            'abuse_reports': 0
        }

        try:
            # Check some basic indicators
            # This is a simplified version - could be expanded with more services

            # Check for common malicious IP patterns
            security_info['classifications'] = self._classify_ip_security(ip)

            # VPN/proxy hints come from reverse DNS, which runs concurrently;
            # they are applied afterwards in _apply_reverse_dns_vpn_hint().

            return {'security': security_info}

        except Exception as e:
            logger.error(f"Security checks failed for {sanitize_for_logging(ip)}: {type(e).__name__}")
            return {'security': security_info}

    def _classify_ip_security(self, ip: str) -> list[str]:
        """Basic IP security classification."""
        classifications: list[str] = []

        try:
            ip_obj = ipaddress.ip_address(ip)

            # Add basic classifications
            classifications.extend(label for flag, label in _IP_CLASS_FLAGS if getattr(ip_obj, flag))

        except (ValueError, AttributeError):
            pass  # Invalid IP format or missing attributes, return empty classifications

        return classifications

    @staticmethod
    def _apply_reverse_dns_vpn_hint(result: dict) -> None:
        """Flag a possible VPN/proxy when the reverse-DNS hostname suggests one."""
        hostname = (result.get('reverse_dns') or {}).get('hostname') or ''
        if _VPN_HOSTNAME_RE.search(hostname.lower()):
            result.setdefault('security_info', {})['is_vpn'] = True

    def _aggregate_results(self, result: dict) -> dict:
        """Aggregate results from multiple services."""
        try:
            # Aggregate geolocation data
            geo_data: dict[str, Any] = {}
            network_data: dict[str, Any] = {}

            for service, data in result.get('service_results', {}).items():
                if not _service_succeeded(service, data):
                    continue

                # _service_succeeded already verified the ip_api/ipwhois
                # status flags
                service_geo = _service_geo(service, data)
                _merge_known(geo_data, service_geo)
                if _is_cloud_network(service_geo):
                    labels = result.setdefault('security_info', {}).setdefault('classifications', [])
                    if 'cloud_hosting' not in labels:
                        labels.append('cloud_hosting')

            # Clean up and deduplicate geo data
            result['geolocation'] = {k: v for k, v in geo_data.items() if v is not None}

            result['network_info'] = network_data

            # Calculate confidence score
            result['confidence_score'] = self._calculate_confidence(result)

        except Exception as e:
            logger.error(f"Error aggregating results: {e}")

        return result

    def _calculate_confidence(self, result: dict) -> float:
        """Calculate confidence score based on available data."""
        score = 0.0

        # Points for successful service responses
        successful_services = sum(
            _service_succeeded(service, data)
            for service, data in result.get('service_results', {}).items()
        )
        score += min(successful_services * 0.2, 0.6)  # Max 0.6 from services

        # Points for geo data completeness
        geo_fields = len([v for v in result.get('geolocation', {}).values() if v])
        score += min(geo_fields * 0.05, 0.2)  # Max 0.2 from geo completeness

        # Points for additional data
        if result.get('reverse_dns'):
            score += 0.1

        return min(score, 1.0)

    def format_results(self, result: dict) -> str:
        """Format IP intelligence results for display."""
        if not result.get('valid'):
            return f"❌ Invalid IP address: {result.get('ip', 'Unknown')}\nError: {result.get('error', 'Unknown error')}"

        geo = result.get('geolocation', {})
        output = [
            f"🔍 IP Intelligence Report: {result['ip']}",
            "=" * _REPORT_RULE_WIDTH,
            f"IP Type: {result.get('type', 'Unknown')}",
            f"Confidence: {result.get('confidence_score', 0):.1%}",
        ]
        output.extend(self._format_geolocation_lines(geo))
        output.extend(self._format_network_lines(geo, result.get('network_info', {})))

        if result.get('reverse_dns'):
            output.append(f"\n🔄 Reverse DNS: {result['reverse_dns'].get('hostname', 'N/A')}")

        output.extend(self._format_security_lines(result.get('security_info', {})))

        # Service Status
        services = result.get('service_results', {})
        # Same test as the merge: {"status": "fail"} / {"success": false} are failures
        successful = sum(1 for name, data in services.items() if _service_succeeded(name, data))
        total = len(services)
        if total > 0:
            output.append(f"\n📊 Data Sources: {successful}/{total} services responded successfully")

        output.append(f"\n⏰ Analysis completed at: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(result.get('analysis_timestamp', time.time())))}")

        return "\n".join(output)

    @staticmethod
    def _format_geolocation_lines(geo: dict) -> list[str]:
        """Report lines of the geolocation section (empty without geo data)."""
        if not geo:
            return []
        lines = ["\n📍 Geolocation:"]
        if geo.get('country'):
            lines.append(f"  Country: {geo['country']} ({geo.get('country_code', 'N/A')})")
        if geo.get('region'):
            lines.append(f"  Region: {geo['region']}")
        if geo.get('city'):
            lines.append(f"  City: {geo['city']}")
        coordinates = _coordinates(geo)
        if coordinates:
            # Redact coordinates for privacy (show only approximate location)
            redacted_lat, redacted_lon = redact_coordinates(*coordinates)
            lines.append(f"  Approximate Coordinates: {redacted_lat}, {redacted_lon}")
        if geo.get('timezone'):
            lines.append(f"  Timezone: {geo['timezone']}")
        return lines

    @staticmethod
    def _format_network_lines(geo: dict, network: dict) -> list[str]:
        """Report lines of the network section (ISP, organization, AS, range)."""
        if not (network or geo.get('isp')):
            return []
        lines = ["\n🌐 Network Information:"]
        if geo.get('isp'):
            lines.append(f"  ISP: {geo['isp']}")
        if geo.get('organization'):
            lines.append(f"  Organization: {geo['organization']}")
        if geo.get('as_number'):
            lines.append(f"  AS Number: {geo['as_number']}")
        if network.get('network_range'):
            lines.append(f"  Network Range: {network['network_range']}")
        return lines

    @staticmethod
    def _format_security_lines(security: dict) -> list[str]:
        """Report lines of the security section (empty without security data)."""
        if not security:
            return []
        lines = ["\n🛡️ Security Analysis:"]
        if security.get('classifications'):
            lines.append(f"  Classifications: {', '.join(security['classifications'])}")
        if security.get('is_vpn'):
            lines.append("  ⚠️ Possible VPN/Proxy detected")
        if security.get('reputation_score') is not None:
            score = security['reputation_score']
            if score > _REPUTATION_GOOD:
                status = "✅ Good"
            elif score > _REPUTATION_SUSPICIOUS:
                status = "⚠️ Suspicious"
            else:
                status = "❌ Poor"
            lines.append(f"  Reputation: {status} ({score}/100)")
        return lines
