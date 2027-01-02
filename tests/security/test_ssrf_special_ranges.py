"""SSRF: special-purpose ranges that ip.is_private does not cover."""

import pytest
from fastapi import HTTPException

from api.models import ConfigUpdateRequest
from api.routers.config import _validate_config_update
from utils.validators import _get_ip_block_reason


@pytest.mark.parametrize("ip", [
    "100.64.0.1",        # carrier-grade NAT
    "100.100.100.200",   # Alibaba Cloud metadata service
    "100.127.255.254",
    "fec0::1",           # deprecated IPv6 site-local
    "203.0.113.7",       # documentation range (caught by the is_global catch-all)
    "::ffff:100.64.0.1", # mapped shared address space
    "64:ff9b::1",
    "64:ff9b:1::1",
    "2001::1",
    "2002::1",
])
def test_internal_special_ranges_are_blocked(ip):
    assert _get_ip_block_reason(ip, "example.test") is not None


@pytest.mark.parametrize("ip", [
    "93.184.216.34", "1.1.1.1", "100.128.0.1", "::ffff:1.1.1.1", "2606:4700:4700::1111",
])
def test_public_addresses_still_allowed(ip):
    assert _get_ip_block_reason(ip, "example.test") is None


@pytest.mark.parametrize("category,key", [
    ("paths", "cache_dir"),
    ("paths", "session_file"),
    ("logging", "file"),
    ("memory", "file_path"),
])
def test_config_api_refuses_filesystem_paths(category, key):
    request = ConfigUpdateRequest(category=category, key=key, value="/home/victim/.bashrc")
    with pytest.raises(HTTPException) as exc:
        _validate_config_update(request)
    assert exc.value.status_code == 403
