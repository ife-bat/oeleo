"""Exceptions shared by connectors, workers and schedulers."""


class OeleoConnectionError(Exception):
    """Raised when a connection cannot be established or remote listing fails."""


class OeleoTransferError(Exception):
    """Raised when a connected file operation (e.g. checksum) fails."""


class OeleoShutdown(Exception):
    """Raised when the operator requests a clean shutdown (e.g. tray quit)."""


class OeleoBusy(Exception):
    """Raised when another oeleo run is already using the same database."""
