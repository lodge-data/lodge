"""Registers the addressers for connectors that sync one provider record per row."""

from __future__ import annotations

# Imported for registration side effects.
import backend.modules.ontology.source_writeback.address_crm  # noqa: F401
import backend.modules.ontology.source_writeback.address_directory  # noqa: F401
import backend.modules.ontology.source_writeback.address_erp  # noqa: F401
import backend.modules.ontology.source_writeback.address_work  # noqa: F401
