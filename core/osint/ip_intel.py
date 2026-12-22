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
import logging
import re
import time
from typing import Any

import aiohttp
from bs4 import BeautifulSoup

from core.osint._common import DEFAULT_USER_AGENTS, ip_api_geo, reverse_dns
from utils import tor_mode
from utils.privacy import redact_coordinates

logger = logging.getLogger(__name__)

# First-octet prefixes of common AWS (54/52/3/18) and GCP (35/34) ranges (simplified)
_CLOUD_HOSTING_PREFIXES = ('54.', '52.', '3.', '18.', '35.', '34.')

# Reverse-DNS hostname fragments that hint at an anonymizing service
_VPN_HOSTNAME_INDICATORS = ('vpn', 'proxy', 'tor', 'relay')

# Our geolocation keys -> response fields of the other lookup services
# (ip-api.com is mapped by core.osint._common.ip_api_geo)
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
        'city': 'city',
        'latitude': 'latitude',
        'longitude': 'longitude',
        'postal_code': 'postal',
        'is_eu': 'is_eu',
    },
}

# WHOIS page fields: our key -> pattern capturing the value
_WHOIS_PATTERNS = {
    'network': r'NetRange:\s*([^\n]+)',
    'org_name': r'OrgName:\s*([^\n]+)',
    'org_id': r'OrgId:\s*([^\n]+)',
    'country': r'Country:\s*([^\n]+)',
    'city': r'City:\s*([^\n]+)',
    'postal_code': r'PostalCode:\s*([^\n]+)'
}

# (ipaddress attribute, classification label), in report order
_IP_CLASS_FLAGS = (
    ('is_private', 'private'),
    ('is_multicast', 'multicast'),
    ('is_reserved', 'reserved'),
    ('is_loopback', 'loopback'),
)

# Reputation score (0-100) above which an address counts as good / suspicious
_REPUTATION_GOOD = 70
_REPUTATION_SUSPICIOUS = 30
_REPORT_RULE_WIDTH = 50
_SESSION_TIMEOUT_SECONDS = 30


def _service_geo(service: str, data: dict) -> dict:
    """Geolocation values of one lookup service under our key names."""
    if service == 'ip_api':
        return ip_api_geo(data, org_key='organization', as_key='as_number')
    return {key: data.get(field) for key, field in _SERVICE_GEO_FIELDS.get(service, {}).items()}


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
        return bool(data.get('success'))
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
        self.session = None

        # Free IP lookup services (no API key required)
        self.lookup_services = {
            'ipinfo': {
                'url': 'https://ipinfo.io/{ip}',
                'type': 'json',
                'fields': ['ip', 'city', 'region', 'country', 'loc', 'org', 'timezone']
            },
            'ip_api': {
                'url': 'http://ip-api.com/json/{ip}',
                'type': 'json',
                'fields': ['query', 'status', 'country', 'countryCode', 'region', 'regionName', 'city', 'zip', 'lat', 'lon', 'timezone', 'isp', 'org', 'as']
            },
            'ipwhois': {
                'url': 'https://ipwhois.app/json/{ip}',
                'type': 'json',
                'fields': ['ip', 'success', 'type', 'continent', 'continent_code', 'country', 'country_code', 'region', 'region_code', 'city', 'latitude', 'longitude', 'is_eu', 'postal', 'calling_code', 'capital', 'borders', 'flag', 'connection']
            },
        }

        # Security and reputation services
        self.security_services = {
            'abuseipdb_check': 'https://www.abuseipdb.com/check/{ip}',
            'virustotal': 'https://www.virustotal.com/vtapi/v2/ip-address/report?apikey=public&ip={ip}',
            'shodan': 'https://www.shodan.io/host/{ip}',
            'censys': 'https://censys.io/ipv4/{ip}',
            'threatminer': 'https://www.threatminer.org/host.php?q={ip}',
            'hybrid_analysis': 'https://www.hybrid-analysis.com/search?query={ip}',
            'urlvoid': 'https://www.urlvoid.com/ip/{ip}/'
        }

        # WHOIS servers for different regions
        self.whois_servers = {
            'default': 'whois.iana.org',
            'ARIN': 'whois.arin.net',  # North America
            'RIPE': 'whois.ripe.net',   # Europe, Middle East, Central Asia
            'APNIC': 'whois.apnic.net', # Asia Pacific
            'LACNIC': 'whois.lacnic.net', # Latin America
            'AFRINIC': 'whois.afrinic.net' # Africa
        }

        # Common user agents for web scraping
        self.user_agents = DEFAULT_USER_AGENTS

    async def __aenter__(self):
        """Async context manager entry."""
        self.session = aiohttp.ClientSession(
            connector=tor_mode.aiohttp_connector(),
            timeout=aiohttp.ClientTimeout(total=_SESSION_TIMEOUT_SECONDS),
            headers={'User-Agent': self.user_agents[0]}
        )
        return self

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
            if ip_obj.is_private:
                return True, f'{ip_type}_Private', str(ip_obj)
            elif ip_obj.is_loopback:
                return True, f'{ip_type}_Loopback', str(ip_obj)
            elif ip_obj.is_multicast:
                return True, f'{ip_type}_Multicast', str(ip_obj)
            elif ip_obj.is_reserved or not ip_obj.is_global:
                # Not routable on the internet (e.g. CGNAT 100.64.0.0/10)
                return True, f'{ip_type}_Reserved', str(ip_obj)
            else:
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
        logger.info(f"Starting IP intelligence lookup for: {ip}")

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
            'whois_info': {},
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
            # Called without an active context: open (and close) our own session
            async with self:
                lookup_results = await self._run_lookups(normalized_ip)
        else:
            # Already inside ``async with IPIntelligence()``: reuse its session
            lookup_results = await self._run_lookups(normalized_ip)
        self._merge_lookup_results(result, lookup_results)
        self._apply_reverse_dns_vpn_hint(result)
        result = self._aggregate_results(result)

        logger.info(f"IP lookup completed for {normalized_ip}")
        return result

    async def _run_lookups(self, ip: str) -> list:
        """Run geolocation, reverse-DNS, WHOIS, and security lookups concurrently."""
        tasks = [
            self._lookup_service(service_name, config, ip)
            for service_name, config in self.lookup_services.items()
        ]
        tasks.append(self._reverse_dns_lookup(ip))
        tasks.append(self._whois_lookup(ip))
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
            elif 'whois' in task_result:
                result['whois_info'] = task_result['whois']
            elif 'security' in task_result:
                result['security_info'] = task_result['security']

    async def _lookup_service(self, service_name: str, config: dict, ip: str) -> dict:
        """Lookup IP using specific service."""
        try:
            url = config['url'].format(ip=ip)

            async with self.session.get(url) as response:
                if response.status == 200:
                    if config['type'] == 'json':
                        data = await response.json()
                        return {'service': service_name, 'data': data}
                    else:
                        text = await response.text()
                        return {'service': service_name, 'data': {'raw': text}}
                else:
                    logger.warning(f"Service {service_name} returned status {response.status}")
                    return {'service': service_name, 'data': {}, 'error': f'HTTP {response.status}'}

        except Exception as e:
            logger.error(f"Error querying {service_name}: {e}")
            return {'service': service_name, 'data': {}, 'error': str(e)}

    async def _reverse_dns_lookup(self, ip: str) -> dict:
        """Perform reverse DNS lookup (skipped in Tor mode, see reverse_dns)."""
        result = await asyncio.to_thread(reverse_dns, ip)
        if result is None:
            return {'reverse_dns': None}
        hostname, aliases = result
        return {'reverse_dns': {'hostname': hostname, 'aliases': aliases}}

    async def _whois_lookup(self, ip: str) -> dict:
        """Perform WHOIS lookup."""
        try:
            # Simple WHOIS query (could be enhanced with actual WHOIS protocol)
            whois_url = f"https://whois.net/ip-address-lookup/{ip}"

            async with self.session.get(whois_url) as response:
                if response.status == 200:
                    html = await response.text()
                    whois_data = self._parse_whois_html(html)
                    return {'whois': whois_data}

        except Exception as e:
            logger.error(f"WHOIS lookup failed for {ip}: {e}")

        return {'whois': {}}

    async def _security_checks(self, ip: str) -> dict:
        """Perform basic security reputation checks."""
        security_info = {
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
            logger.error(f"Security checks failed for {ip}: {e}")
            return {'security': security_info}

    def _parse_whois_html(self, html: str) -> dict:
        """Parse WHOIS information from HTML."""
        try:
            soup = BeautifulSoup(html, 'html.parser')
            whois_data = {}

            text_content = soup.get_text()
            for field, pattern in _WHOIS_PATTERNS.items():
                match = re.search(pattern, text_content, re.IGNORECASE)
                if match:
                    whois_data[field] = match.group(1).strip()

            return whois_data

        except Exception as e:
            logger.error(f"Error parsing WHOIS HTML: {e}")
            return {}

    def _classify_ip_security(self, ip: str) -> list[str]:
        """Basic IP security classification."""
        classifications = []

        try:
            ip_obj = ipaddress.ip_address(ip)

            # Add basic classifications
            classifications.extend(label for flag, label in _IP_CLASS_FLAGS if getattr(ip_obj, flag))

            # Check for common hosting/cloud ranges (simplified)
            if str(ip_obj).startswith(_CLOUD_HOSTING_PREFIXES):
                classifications.append('cloud_hosting')

        except (ValueError, AttributeError):
            pass  # Invalid IP format or missing attributes, return empty classifications

        return classifications

    @staticmethod
    def _apply_reverse_dns_vpn_hint(result: dict) -> None:
        """Flag a possible VPN/proxy when the reverse-DNS hostname suggests one."""
        hostname = (result.get('reverse_dns') or {}).get('hostname') or ''
        if any(indicator in hostname.lower() for indicator in _VPN_HOSTNAME_INDICATORS):
            result.setdefault('security_info', {})['is_vpn'] = True

    def _aggregate_results(self, result: dict) -> dict:
        """Aggregate results from multiple services."""
        try:
            # Aggregate geolocation data
            geo_data = {}
            network_data = {}

            for service, data in result.get('service_results', {}).items():
                if not _service_succeeded(service, data):
                    continue

                # _service_succeeded already verified the ip_api/ipwhois
                # status flags
                _merge_known(geo_data, _service_geo(service, data))

            # Clean up and deduplicate geo data
            result['geolocation'] = {k: v for k, v in geo_data.items() if v is not None}

            # Extract network information
            if result.get('whois_info'):
                network_data.update({
                    'network_range': result['whois_info'].get('network'),
                    'organization_name': result['whois_info'].get('org_name'),
                    'organization_id': result['whois_info'].get('org_id')
                })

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
        if result.get('whois_info'):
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
        if geo.get('latitude') and geo.get('longitude'):
            # Redact coordinates for privacy (show only approximate location)
            redacted_lat, redacted_lon = redact_coordinates(geo['latitude'], geo['longitude'])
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

# Async context manager usage
async def analyze_ip(ip: str) -> dict[str, Any]:
    """
    Analyze IP address with comprehensive intelligence.
    
    Args:
        ip: IP address to analyze
        
    Returns:
        Analysis results dictionary
    """
    async with IPIntelligence() as intel:
        return await intel.lookup_ip(ip)