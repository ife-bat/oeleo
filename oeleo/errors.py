"""Exceptions shared by connectors, workers and schedulers."""


class OeleoConnectionError(Exception):
    """Raised when a connection cannot be established or remote listing fails."""


class OeleoMissingFolder(OeleoConnectionError):
    """Raised when the destination answers, but the destination folder is not there."""


class OeleoMissingLogin(ValueError):
    """Raised when there is no password or key file to log in with."""


class OeleoTransferError(Exception):
    """Raised when a connected file operation (e.g. checksum) fails."""


class OeleoShutdown(Exception):
    """Raised when the operator requests a clean shutdown (e.g. tray quit)."""


class OeleoBusy(Exception):
    """Raised when another oeleo run is already using the same database."""


class OeleoSettingsError(ValueError):
    """Raised when a required setting is missing, or a setting has an invalid value."""
