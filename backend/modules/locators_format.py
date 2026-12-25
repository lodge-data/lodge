"""Compatibility alias for asset locator formatting helpers."""

from __future__ import annotations

import sys
from importlib import import_module

_module = import_module("backend.modules.asset_locators.format")
sys.modules[__name__] = _module
