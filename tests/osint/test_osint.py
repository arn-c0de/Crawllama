"""Pytest tests for OSINT module - Category: osint"""
import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from core.llm_client import OllamaClient
from core.osint import (
    DomainIntelligence,
    EmailIntelligence,
    OSINTCompliance,
    OSINTQueryParser,
    PhoneIntelligence,
    QueryEnhancer,
)
from core.osint import compliance as compliance_module


class TestQueryParser:
    def test_parser_initialization(self):
        parser = OSINTQueryParser()
        assert parser is not None
    
    def test_parse_simple_query(self):
        parser = OSINTQueryParser()
        result = parser.parse("python programming")
        assert result is not None


@pytest.mark.usefixtures("domain_services")
class TestEmailIntelligence:
    def test_email_intel_initialization(self):
        email_intel = EmailIntelligence()
        assert email_intel is not None
    
    def test_valid_email_analysis(self):
        email_intel = EmailIntelligence()
        result = email_intel.analyze_email("test@example.com", include_breaches=False)
        assert result is not None
        assert isinstance(result, dict)
        assert "valid" in result
        # Email validation depends on DNS/MX records, so we just check structure
        assert "domain" in result
        assert "username" in result

class TestPhoneIntelligence:
    def test_phone_intel_initialization(self):
        phone_intel = PhoneIntelligence()
        assert phone_intel is not None
    
    def test_phone_analysis(self):
        phone_intel = PhoneIntelligence()
        result = phone_intel.analyze_phone("+49 151 12345678")
        assert result is not None
        assert isinstance(result, dict)


@pytest.mark.usefixtures("domain_services")
class TestDomainIntelligence:
    def test_domain_intel_initialization(self):
        domain_intel = DomainIntelligence()
        assert domain_intel is not None
    
    def test_domain_analysis(self):
        domain_intel = DomainIntelligence()
        result = domain_intel.analyze_domain("example.com")
        assert result is not None
        assert isinstance(result, dict)

class TestQueryEnhancer:
    def test_enhancer_initialization(self):
        # Mock LLM client for testing
        mock_llm = Mock(spec=OllamaClient)
        enhancer = QueryEnhancer(mock_llm)
        assert enhancer is not None
    
    def test_query_enhancement(self):
        # Mock LLM client
        mock_llm = Mock(spec=OllamaClient)
        # Mock the correct method name
        mock_llm.generate.return_value = "python development\npython coding\npython software"

        enhancer = QueryEnhancer(mock_llm)
        # Use an actual method that exists
        result = enhancer.generate_variations("python programming")
        assert result is not None
        assert isinstance(result, list)

class TestOSINTCompliance:
    def test_compliance_initialization(self, tmp_path):
        compliance = OSINTCompliance(log_dir=str(tmp_path))
        assert compliance is not None
        if os.name == "posix":
            assert (compliance.rate_db.stat().st_mode & 0o777) == 0o600

    def test_query_compliance_check(self, tmp_path):
        compliance = OSINTCompliance(log_dir=str(tmp_path))
        result = compliance.check_query("site:github.com python")
        assert result is not None

    def test_existing_workers_observe_all_concurrent_acceptances(self, tmp_path):
        first = OSINTCompliance(str(tmp_path))
        second = OSINTCompliance(str(tmp_path))
        with ThreadPoolExecutor(max_workers=2) as pool:
            alice = pool.submit(first.accept_terms, "alice")
            bob = pool.submit(second.accept_terms, "bob")
            alice.result()
            bob.result()

        assert first.check_terms_accepted("bob")
        assert second.check_terms_accepted("alice")
        if os.name == "posix":
            assert (first.terms_file.stat().st_mode & 0o777) == 0o600

    def test_acceptance_fails_closed_on_invalid_data_or_failed_save(self, tmp_path, monkeypatch):
        compliance = OSINTCompliance(str(tmp_path))
        compliance.terms_file.write_text('{"default":"true"}', encoding="utf-8")
        assert not compliance.check_terms_accepted()
        with pytest.raises(ValueError):
            compliance.accept_terms()

        compliance.terms_file.write_text('{"default":false}', encoding="utf-8")
        monkeypatch.setattr(compliance_module, "write_private_json", Mock(side_effect=OSError("disk full")))
        with pytest.raises(OSError):
            compliance.accept_terms()
        assert not compliance.check_terms_accepted()

    @pytest.mark.skipif(os.name != "posix", reason="requires POSIX symlinks")
    def test_terms_and_usage_storage_refuse_replaced_paths(self, tmp_path):
        compliance = OSINTCompliance(str(tmp_path / "osint"))
        untouched = tmp_path / "untouched"
        untouched.write_text('{"default":true}', encoding="utf-8")
        compliance.terms_file.symlink_to(untouched)
        assert not compliance.check_terms_accepted()
        with pytest.raises(OSError):
            compliance.accept_terms()

        compliance.rate_db.unlink()
        compliance.rate_db.symlink_to(untouched)
        with pytest.raises(OSError):
            compliance.get_usage_stats()
        assert untouched.read_text(encoding="utf-8") == '{"default":true}'


@pytest.mark.usefixtures("domain_services")
class TestOSINTIntegration:
    def test_full_email_workflow(self):
        email_intel = EmailIntelligence()
        result = email_intel.analyze_email("test@example.com", include_breaches=False)
        assert result is not None

    def test_full_domain_workflow(self):
        domain_intel = DomainIntelligence()
        result = domain_intel.analyze_domain("example.com")
        assert result is not None
