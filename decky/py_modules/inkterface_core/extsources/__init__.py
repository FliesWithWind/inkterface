"""Data source packages: user-made sources that publish `ext.<id>.*` values into the snapshot. See docs/source-packages.md.

Not imported by `inkterface_core/__init__`; import `inkterface_core.extsources` explicitly.
"""
from .manager import SourceManager
from .manifest import SOURCE, SourcePackage, load_source, load_source_zip, validate_source
from .sources import ExtSource, build_source

__all__ = ["SOURCE", "ExtSource", "SourceManager", "SourcePackage", "build_source", "load_source", "load_source_zip", "validate_source"]
