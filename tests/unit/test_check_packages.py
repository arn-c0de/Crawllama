"""Dependency review list generation and verification."""

import subprocess
import sys
from pathlib import Path

from scripts import check_packages


def test_collects_extras_and_uv_pins_in_order_without_aliases(tmp_path):
    source = tmp_path / "pyproject.toml"
    source.write_text("""
[project]
name = "Example.Project"
dependencies = ["A_B>=1", "x", "a-b>=1", "Example_project[extra]"]
[project.optional-dependencies]
api = ["client[tls]", "x", "a_b>=2"]
other = ["EXAMPLE--PROJECT[api]", "client[tls]", "client"]
[tool.uv]
override-dependencies = ["x", "pin==2"]
constraint-dependencies = ["pin==2", "limit<3; sys_platform == 'linux'", "tail"]
""", encoding="utf-8")
    core, optional = check_packages.extract_packages(source)
    assert core == ["A_B>=1", "x"]
    assert optional == ["client[tls]", "a_b>=2", "client", "pin==2", "limit<3", "tail"]


def test_default_output_in_callers_directory_uses_checkout_project(tmp_path):
    script = Path(check_packages.__file__).resolve()
    (tmp_path / "pyproject.toml").write_text("invalid", encoding="utf-8")
    subprocess.run([sys.executable, str(script)], cwd=tmp_path, check=True)
    output = tmp_path / "packages_to_check.txt"
    core, optional = check_packages.extract_packages(check_packages.PYPROJECT_FILE)
    assert output.read_text(encoding="utf-8").splitlines() == core + optional


def test_check_reads_custom_output_without_rewriting(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "review.txt"
    args = ["--output", str(output)]
    assert check_packages.main([*args, "--check"]) == 1
    assert not output.exists()
    assert check_packages.main(args) == 0
    assert check_packages.main([*args, "--check"]) == 0
    output.write_text("stale\n", encoding="utf-8")
    assert check_packages.main([*args, "--check"]) == 1
    assert output.read_text(encoding="utf-8") == "stale\n"
    assert not (tmp_path / "packages_to_check.txt").exists()
