"""Board scanners. Each module has `INFO` (a SourceInfo) and `collect(ctx)`; see common.py.

The registry below is the one list of sources. Modules are imported only when used, so a scanner whose
optional dependency is missing does not break the others.
"""
from __future__ import annotations

import importlib

# name -> module, in the order `jobkit sources` prints them.
REGISTRY = {
    "jobspy": "jobspy_scan",
    "startupjobs": "startupjobs",
    "hn_hiring": "hn_hiring",
    "telegram": "telegram",
    "arbeitnow": "arbeitnow",
    "bundesagentur": "bundesagentur",
    "berlin_startup_jobs": "berlin_startup_jobs",
    "munich_startup": "munich_startup",
}


def load(name: str):
    """The scanner module for a source name. KeyError for an unknown name."""
    return importlib.import_module(f".{REGISTRY[name]}", __name__)
