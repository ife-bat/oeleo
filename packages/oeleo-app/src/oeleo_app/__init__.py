"""Status and settings page for oeleo."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("oeleo-app")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.0.0"
