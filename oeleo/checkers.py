from pathlib import Path
from typing import Any

from oeleo.utils import calculate_checksum, resolve_hash_algorithm


class Checker:
    def __init__(self):
        pass

    def check(self, f: Path) -> dict[str, str]:
        raise NotImplementedError


class ChecksumChecker(Checker):
    """Checksum a file locally or through a connector (SHA-256 by default)."""

    def __init__(self, algorithm: str | None = None):
        self.algorithm = resolve_hash_algorithm(algorithm)

    def check(self, f: Path, connector: Any | None = None, **kwargs) -> dict[str, str]:
        """Calculate the checksum with the connector's method (local if None)."""
        algorithm = kwargs.get("algorithm") or self.algorithm
        if connector is not None:
            return {"checksum": connector.calculate_checksum(f, algorithm=algorithm)}
        return {"checksum": calculate_checksum(f, algorithm)}
