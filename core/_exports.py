"""Lazy package exports for components with expensive or optional dependencies."""
from importlib import import_module


def lazy_exports(package: str, exports: dict[str, str]):
    """Build a module __getattr__ that exposes only the declared names."""
    def resolve(name: str):
        if name not in exports:
            raise AttributeError(f"module {package!r} has no attribute {name!r}")
        return getattr(import_module(exports[name], package), name)

    return resolve
