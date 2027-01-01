import getpass
import hashlib
import logging
import os
import re
import shlex
import sys
import time
from collections.abc import Sequence
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any, Protocol

from oeleo import shares, tools
from oeleo.errors import (
    OeleoConnectionError,
    OeleoMissingFolder,
    OeleoMissingLogin,
    OeleoShutdown,  # noqa: F401  (re-exported: older scripts import it from here)
    OeleoTransferError,
)
from oeleo.filters import additional_filtering, base_filter
from oeleo.movers import atomic_copy
from oeleo.ssh_errors import describe, explain_connect_error
from oeleo.utils import calculate_checksum, require_settings, resolve_hash_algorithm

CONNECTION_RETRIES = 3


log = logging.getLogger("oeleo")

FabricRunResult = Any
Hash = str


def _fabric_config():
    """Fabric settings for SSH: text from the server is UTF-8.

    Fabric uses this computer's encoding by default. On Windows that is not UTF-8,
    so names with letters such as å and ø in a file list would come out wrong.
    """
    from fabric import Config

    return Config(overrides={"run": {"encoding": "utf-8"}})


def _fabric_connection_class():
    """Import Fabric only when an SSH connection is made (optional dependency)."""
    try:
        from fabric import Connection
    except ImportError as e:
        raise ImportError(
            "SSH support needs the 'ssh' extra: pip install oeleo[ssh]"
        ) from e
    return Connection


def register_password(pwd: str | None = None) -> None:
    """Helper function to export the password as an environmental variable"""
    log.debug(" -> Register password ")
    if pwd is None:
        # Consider replacing this with the Rich prompt.
        session_password = getpass.getpass(prompt="Password: ")
    else:
        session_password = pwd
    os.environ["OELEO_PASSWORD"] = session_password
    log.debug(" Password registered!")


def _missing_parent_message(directory: PurePath) -> str:
    return (
        f"cannot create destination folder {directory}, because {directory.parent} "
        "does not exist (is the disk or share connected, and the path right?)"
    )


class Connector(Protocol):
    """Connectors are used to establish a connection to the directory and
    provide the functions and methods needed for the movers and checkers.
    """

    directory: Any = None
    is_local: bool = True
    include_subdirs: bool = False

    def connect(self, **kwargs) -> None: ...

    def reconnect(self, **kwargs) -> None:
        self.close()
        self.connect()

    def close(self) -> None: ...

    def base_filter_sub_method(
        self, glob_pattern: Any = "*", **kwargs
    ) -> Sequence[PurePath]:
        """List the matching files. Returns a list, so it can be looped over more than once."""
        ...

    def calculate_checksum(
        self, f: Path, hide: bool = True, algorithm: str | None = None
    ) -> Hash: ...

    def move_func(self, path: Path, to: Path, *args, **kwargs) -> bool: ...

    def ensure_connection(self) -> None:
        """Raise OeleoConnectionError if the destination is unreachable.

        Raise its subclass OeleoMissingFolder if only the folder is missing and
        `create_directory` can be tried.
        """
        ...

    def create_directory(self) -> None:
        """Create the destination folder, but not its parent folders.

        A missing parent usually means a typing error or a disk or share that is
        not mounted. Creating the whole path could then put the files on the
        wrong disk without anyone noticing.

        Raises:
            OeleoConnectionError: the folder could not be created.
        """
        ...


class LocalConnector(Connector):
    def __init__(self, directory=None, **kwargs):
        # TODO: check if it is best to default to TO DIR or FROM DIR or if it should break instead
        if directory is not None:
            self.directory = directory
        else:
            [self.directory] = require_settings(OELEO_BASE_DIR_FROM=None)
            log.debug(
                f"No directory passed to LocalConnector, defaulting to OELEO_BASE_DIR_FROM: {self.directory}"
            )

        self.directory = Path(self.directory)
        self.include_subdirs = kwargs.pop("include_subdirs", False)
        self.copy_tool = tools.resolve_copy_tool(kwargs.pop("copy_tool", None))
        self._active_tool = None
        # Windows share login, see oeleo/shares.py. Only used for UNC paths.
        self.share_username = kwargs.pop("share_username", None) or os.environ.get(
            "OELEO_SHARE_USERNAME"
        )
        self.share_password = kwargs.pop("share_password", None) or os.environ.get(
            "OELEO_SHARE_PASSWORD"
        )

    def __str__(self):
        return f"LocalConnector\n{self.directory=}\n"

    def connect(self, **kwargs) -> None:
        pass

    def reconnect(self, **kwargs) -> None:
        pass

    def close(self):
        pass

    def ensure_connection(self) -> None:
        path = Path(self.directory)
        if self.share_username:
            root = shares.share_root(self.directory)
            if root:
                shares.connect_share(root, self.share_username, self.share_password)
        try:
            if not path.exists():
                raise OeleoMissingFolder(f"destination folder {path} does not exist")
            if not path.is_dir():
                raise OeleoConnectionError(f"destination {path} is not a folder")
            path.stat()
            if not os.access(path, os.R_OK | os.X_OK):
                raise OeleoConnectionError(f"Local destination not accessible: {path}")
        except OeleoConnectionError:
            raise
        except OSError as e:
            raise OeleoConnectionError(
                f"Local destination not available: {path}"
            ) from e

    def create_directory(self) -> None:
        path = Path(self.directory)
        try:
            if not path.parent.is_dir():
                raise OeleoConnectionError(_missing_parent_message(path))
            path.mkdir(exist_ok=True)
        except OSError as e:
            raise OeleoConnectionError(
                f"could not create destination folder {path}: {e.strerror or e}"
            ) from e

    def base_filter_sub_method(self, glob_pattern: Any = "*", **kwargs) -> list[Path]:
        log.debug("base filter function for LocalConnector")
        log.debug(f"{self.directory}")
        log.debug(f"{self.include_subdirs=}")
        if self.include_subdirs:
            base_filter_func = self.directory.rglob
        else:
            base_filter_func = self.directory.glob

        file_list = base_filter(
            self.directory, extension=glob_pattern, base_filter_func=base_filter_func
        )
        file_list = (f for f in file_list if not tools.is_temporary_name(f))

        if additional_filters := kwargs.get("additional_filters"):
            file_list = additional_filtering(
                file_list, additional_filters, base=self.directory
            )
        return list(file_list)

    def calculate_checksum(
        self, f: Path, hide: bool = True, algorithm: str | None = None
    ) -> Hash:
        return calculate_checksum(f, algorithm)

    @property
    def active_tool(self) -> str:
        """The copy program in use: 'robocopy' or 'builtin' (Python)."""
        if self._active_tool is None:
            self._active_tool = "builtin"
            if self.copy_tool in ("auto", "robocopy"):
                if tools.robocopy_available():
                    self._active_tool = "robocopy"
                elif self.copy_tool == "robocopy":
                    log.warning("robocopy requested but not found; using built-in copy")
            elif self.copy_tool == "rsync":
                log.info("rsync is only used for SSH destinations; using built-in copy")
            log.debug(f"LocalConnector copy tool: {self._active_tool}")
        return self._active_tool

    def move_func(self, path: Path, to: Path, *args, **kwargs) -> bool:
        """Copy ``path`` to ``to`` without ever exposing a half-written file."""
        log.debug(f"LocalConnector copy {path} -> {to} ({self.active_tool})")
        if self.include_subdirs:
            try:
                Path(to).parent.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                log.debug(f"Could not create {Path(to).parent}: {e}")
                return False
        if self.active_tool == "robocopy":
            return tools.robocopy_copy(path, to, tools.env_args("OELEO_ROBOCOPY_ARGS"))
        return atomic_copy(path, to)


class SSHConnector(Connector):
    is_local = False

    def __init__(
        self,
        username=None,
        host=None,
        directory=None,
        is_posix=True,
        use_password=False,
        include_subdirs=False,
        copy_tool=None,
    ):
        # Fail early with a clear message when the 'ssh' extra is missing.
        _fabric_connection_class()
        self.use_password = use_password
        if self.use_password:
            try:
                self.session_password = os.environ["OELEO_PASSWORD"]
            except KeyError as e:
                raise OeleoMissingLogin(
                    "OELEO_PASSWORD is required when use_password=True"
                ) from e
        else:
            self.session_password = None

        self.username, self.host = require_settings(
            OELEO_USERNAME=username, OELEO_EXTERNAL_HOST=host
        )

        if directory is not None:
            self.directory = directory
        else:
            [self.directory] = require_settings(OELEO_BASE_DIR_TO=None)
            log.debug(
                f"No directory passed to SSHConnector, defaulting to OELEO_BASE_DIR_TO: {self.directory}"
            )

        self.is_posix = is_posix
        self.include_subdirs = include_subdirs
        self.copy_tool = tools.resolve_copy_tool(copy_tool)
        self._active_tool = None
        self.c = None
        self._validate()

    def __str__(self):
        text = "SSHConnector"
        text += f"{self.username=}\n"
        text += f"{self.host=}\n"
        text += f"{self.directory=}\n"
        text += f"{self.is_posix=}\n"
        text += f"{self.use_password=}\n"
        text += f"{self.include_subdirs=}\n"
        text += f"{self.copy_tool=}\n"
        text += f"{self.c=}\n"

        return text

    def _validate(self):
        if self.is_posix:
            self.directory = PurePosixPath(self.directory)
            log.debug("SSHConnector:ON POSIX")
            if str(self.directory).startswith(r"\\"):
                log.warning("YOUR PATH STARTS WITH WINDOWS TYPE SEPARATOR")
        else:
            self.directory = PureWindowsPath(self.directory)
            log.debug("Not on posix")
        log.debug(f"The ssh directory is: {self.directory}")

    def _remote_shell_token(self, value: Any) -> str:
        """Quote a path/token for remote shell interpolation (SEC-01).

        POSIX remotes use ``shlex.quote`` (the supported / tested path).
        Windows remotes get a best-effort ``cmd.exe`` double-quote wrap only;
        full Windows shell safety is not claimed without a dedicated harness.
        """
        text = str(value)
        if self.is_posix:
            return shlex.quote(text)
        return '"' + text.replace('"', '""') + '"'

    def connect(self, **kwargs) -> None:
        if self.use_password:
            password = self.session_password
            if password is None:
                try:
                    password = os.environ["OELEO_PASSWORD"]
                except KeyError as e:
                    raise OeleoMissingLogin(
                        "OELEO_PASSWORD is required when use_password=True"
                    ) from e
            connect_kwargs = {"password": password}
        else:
            key_filename = os.environ.get("OELEO_KEY_FILENAME")
            if not key_filename:
                raise OeleoMissingLogin(
                    "OELEO_KEY_FILENAME is required when use_password=False"
                )
            connect_kwargs = {"key_filename": [key_filename]}
        connection_class = _fabric_connection_class()
        self.c = connection_class(
            host=self.host,
            user=self.username,
            connect_kwargs=connect_kwargs,
            # A Windows server answers in its own code page, which is not known here.
            config=_fabric_config() if self.is_posix else None,
        )

    def reconnect(self, **kwargs) -> None:
        try:
            self.close()
        except Exception as e:
            log.debug(f"Got an exception during closing connection: {e}")
            raise OeleoConnectionError("Could not close connection") from e
        try:
            self.connect()
        except Exception as e:
            log.debug(f"Got an exception during connecting: {e}")
            raise OeleoConnectionError(f"Could not connect: {describe(e)}") from e

    def _open(self) -> None:
        """Connect and log in, unless that is done already.

        Fabric would do this at the first command. Doing it as a separate step
        shows whether the connection failed, or was lost later on.

        Raises:
            OeleoConnectionError: with the reason, e.g. a refused password.
        """
        try:
            if self.c is None:
                self.connect()
            self.c.open()
        except Exception as e:
            log.debug(f"Could not open the SSH connection: {describe(e)}")
            client = getattr(self.c, "client", None)
            transport = client.get_transport() if client else None
            raise OeleoConnectionError(
                explain_connect_error(
                    e,
                    host=self.host,
                    username=self.username,
                    key_filename=(
                        None
                        if self.use_password
                        else os.environ.get("OELEO_KEY_FILENAME")
                    ),
                    # The key exchange comes just before the login.
                    reached_login=bool(transport and transport.initial_kex_done),
                    still_connected=bool(transport and transport.is_active()),
                )
            ) from e

    def _lost_connection(self, error: Exception) -> OeleoConnectionError:
        return OeleoConnectionError(
            f"Lost connection to SSH server {self.host} ({describe(error)})"
        )

    def ensure_connection(self) -> None:
        self._open()
        try:
            if not self._remote_dir_exists(self.directory):
                raise OeleoMissingFolder(
                    f"Remote destination not available: {self.directory}"
                )
        except OeleoConnectionError:
            raise
        except Exception as e:
            raise self._lost_connection(e) from e

    def _remote_dir_exists(self, remote_dir: PurePath) -> bool:
        remote_q = self._remote_shell_token(remote_dir)
        if self.is_posix:
            cmd = f"test -d {remote_q}"
        else:
            cmd = f"if not exist {remote_q} exit /b 1"
        return self.c.run(cmd, hide=True, in_stream=False, warn=True).ok

    def create_directory(self) -> None:
        self._open()
        try:
            # Checked first, because mkdir on a Windows server creates parents too.
            if not self._remote_dir_exists(self.directory.parent):
                raise OeleoConnectionError(_missing_parent_message(self.directory))
            cmd = f"mkdir {self._remote_shell_token(self.directory)}"
            result = self.c.run(cmd, hide=True, in_stream=False, warn=True)
        except OeleoConnectionError:
            raise
        except Exception as e:
            raise self._lost_connection(e) from e
        if not result.ok:
            reason = " ".join((result.stderr or "no reason given").split())
            raise OeleoConnectionError(
                f"could not create destination folder {self.directory}: {reason}"
            )

    def check_connection_and_exit(self):
        """List the remote folder and exit the program (a manual check while developing)."""
        log.debug("Connected?")
        if self.is_posix:
            cmd = (
                f"find {self._remote_shell_token(self.directory)} "
                f"-maxdepth 1 -name {self._remote_shell_token('*')}"
            )
            log.debug(cmd)
            self.c.run(cmd)
        else:
            cmd = f"dir {self._remote_shell_token(self.directory)}"
            log.debug(cmd)
            self.c.run(cmd)
        sys.exit()

    def close(self):
        self.c.close()

    def base_filter_sub_method(
        self, glob_pattern: Any = "", **kwargs: Any
    ) -> list[PurePath]:
        log.debug("base filter function for SSHConnector")
        log.debug("got this glob pattern:")
        log.debug(f"{glob_pattern}")

        if self.c is None:  # make this as a decorator ("@connected")
            log.debug("Connecting ...")
            self.connect()

        max_depth = None if self.include_subdirs else 1
        patterns = glob_pattern if isinstance(glob_pattern, list) else [glob_pattern]
        file_list = []
        for pattern in patterns:
            file_list.extend(
                self._list_content(f"*{pattern}", hide=True, max_depth=max_depth)
            )
        file_list = [f for f in file_list if not tools.is_temporary_name(f)]

        # experimental feature:
        if additional_filters := kwargs.get("additional_filters"):
            log.debug(
                f"Got additional_filters for SSHConnector. This is not implemented yet! {additional_filters}"
            )

            # file_list = additional_filtering(file_list, additional_filters)

        if self.is_posix:
            file_list = [PurePosixPath(f) for f in file_list]
        else:
            file_list = [
                Path(f) for f in file_list
            ]  # OBS Linux -> Win not supported yet!

        return file_list

    def _list_content(self, glob_pattern="*", max_depth=1, hide=False):
        self._open()

        directory_q = self._remote_shell_token(self.directory)
        pattern_q = self._remote_shell_token(glob_pattern)
        if max_depth is None:
            cmd = f"find {directory_q} -name {pattern_q}"
        else:
            depth = int(max_depth)
            cmd = f"find {directory_q} -maxdepth {depth} -name {pattern_q}"
        log.debug(cmd)
        try:
            result = self.c.run(cmd, hide=hide, in_stream=False)
        except OeleoConnectionError:
            raise
        except Exception as e:
            log.debug(f"Encountered an exception from fabric: {e}")
            raise OeleoConnectionError(
                f"Failed to list remote content: {self.directory} ({describe(e)})"
            ) from e

        if not result.ok:
            log.debug("Encountered an error from fabric during remote list")
            raise OeleoConnectionError(
                f"Failed to list remote content: {self.directory}"
            )

        stdout = (result.stdout or "").strip()
        if not stdout:
            return []
        return [line for line in stdout.split("\n") if line]

    def _is_empty(self, path: PurePath) -> bool:
        return self.c.sftp().stat(self._sftp_path(path)).st_size == 0

    def _parse_checksum(self, output: str, algorithm: str) -> str | None:
        """Find the checksum in what ``<algorithm>sum`` or ``certutil`` printed."""
        if self.is_posix:
            parts = output.split()
            return parts[0] if parts else None
        # certutil prints text in the server's language around the line with the
        # checksum. Older versions put spaces between the bytes.
        length = hashlib.new(algorithm).digest_size * 2
        for line in output.splitlines():
            checksum = line.replace(" ", "").lower()
            if re.fullmatch(rf"[0-9a-f]{{{length}}}", checksum):
                return checksum
        return None

    def calculate_checksum(self, f, hide=True, algorithm: str | None = None):
        """Hash a file on the server.

        ``f`` is a path in the destination folder, with or without that folder.
        Uses ``<algorithm>sum`` (e.g. sha256sum), or ``certutil`` on Windows.
        """
        if self.c is None:  # make this as a decorator ("@connected")
            log.debug("Connecting ...")
            self.connect()

        algorithm = resolve_hash_algorithm(algorithm)
        full_path = type(self.directory)(f)
        # Also for a folder relative to the home folder, which must not be added twice.
        if not full_path.is_relative_to(self.directory):
            full_path = self.directory / f
        path = self._remote_shell_token(full_path)
        if self.is_posix:
            cmd = f"{algorithm}sum {path}"
        else:
            cmd = f"certutil -hashfile {path} {algorithm.upper()}"
        try:
            if not self.is_posix and self._is_empty(full_path):
                return hashlib.new(algorithm).hexdigest()  # certutil refuses these
            result = self.c.run(cmd, hide=hide, in_stream=False)
        except OeleoTransferError:
            raise
        except Exception as e:
            log.debug(f"Encountered an exception from fabric during checksum: {e}")
            raise OeleoTransferError(f"Failed to calculate checksum for {f}") from e

        if not result.ok:
            raise OeleoTransferError(f"Failed to calculate checksum for {f}")

        checksum = self._parse_checksum(result.stdout or "", algorithm)
        if checksum is None:
            raise OeleoTransferError(
                f"Failed to calculate checksum for {f}: empty output or no checksum in it"
            )
        return checksum

    def _ensure_remote_dir(self, remote_dir: Path) -> None:
        if self.c is None:
            log.debug("Connecting ...")
            self.connect()

        remote_q = self._remote_shell_token(remote_dir)
        if self.is_posix:
            cmd = f"mkdir -p {remote_q}"
        else:
            # Best-effort cmd.exe quoting only; POSIX is the SEC-01 acceptance path.
            cmd = f"if not exist {remote_q} mkdir {remote_q}"

        log.debug(f"Ensuring remote dir exists: {remote_dir}")
        self.c.run(cmd, hide=True, in_stream=False)

    @property
    def active_tool(self) -> str:
        """The copy program in use: 'rsync' or 'builtin' (SFTP)."""
        if self._active_tool is None:
            self._active_tool = self._choose_tool()
            log.info(f"SSHConnector copy tool: {self._active_tool}")
        return self._active_tool

    def _choose_tool(self) -> str:
        if self.copy_tool not in ("auto", "rsync"):
            return "builtin"
        explicit = self.copy_tool == "rsync"
        if self.copy_tool == "auto" and sys.platform == "win32":
            # Windows rsync builds need path translation; only use when asked for.
            return "builtin"
        reason = None
        if self.use_password:
            reason = "rsync needs key-based login (password login is in use)"
        elif not self.is_posix:
            reason = "rsync is only supported for POSIX servers"
        elif not tools.rsync_local_available():
            reason = "rsync or ssh is not installed on this machine"
        elif not self._remote_has_rsync():
            reason = "rsync is not installed on the server"
        elif not tools.ssh_login_works(
            self.username,
            self.host,
            os.environ.get("OELEO_KEY_FILENAME"),
            tools.env_args("OELEO_SSH_ARGS"),
        ):
            reason = (
                "ssh cannot log in without prompting; the server's host key must be "
                "in ~/.ssh/known_hosts (see oeleo.tools.build_ssh_command)"
            )
        if reason is None:
            return "rsync"
        (log.warning if explicit else log.debug)(f"Not using rsync: {reason}")
        return "builtin"

    def _remote_has_rsync(self) -> bool:
        try:
            if self.c is None:
                self.connect()
            result = self.c.run(
                "command -v rsync", hide=True, in_stream=False, warn=True
            )
            return bool(result.ok and (result.stdout or "").strip())
        except Exception as e:
            log.debug(f"Could not probe for rsync on the server: {e}")
            return False

    def _rsync_put(self, path: Path, to) -> bool:
        cmd = tools.build_rsync_command(
            path,
            str(to),
            username=self.username,
            host=self.host,
            key_filename=os.environ.get("OELEO_KEY_FILENAME"),
            extra_ssh_args=tools.env_args("OELEO_SSH_ARGS"),
            extra_rsync_args=tools.env_args("OELEO_RSYNC_ARGS"),
        )
        return tools.rsync_copy(cmd)

    def _is_safe_windows_destination(self, to: PurePath) -> bool:
        """False if a file name from Linux or macOS leads out of the folder.

        There, a file can be called ``..\\..\\x`` or ``D:x``, which Windows reads as
        another path. ``name:x`` would be written to a hidden stream of ``name``.
        Windows also drops dots and spaces at the end, so ``.. `` can become ``..``.
        """
        if not to.is_relative_to(self.directory):
            return False
        parts = to.relative_to(self.directory).parts
        return not any(part != part.rstrip(". ") or ":" in part for part in parts)

    def _sftp_path(self, path: PurePath) -> str:
        """Path for SFTP, where ``C:\\data`` on a Windows server is ``/C:/data``."""
        if self.is_posix:
            return str(path)
        has_drive_letter = path.drive.endswith(":")
        return f"/{path.as_posix()}" if has_drive_letter else path.as_posix()

    def _sftp_put(self, path: Path, to) -> None:
        """Upload to a hidden temporary name, then rename over the final name."""
        tmp = self._sftp_path(to.parent / tools.temporary_name(to.name))
        final = self._sftp_path(to)
        self.c.put(str(path), remote=tmp)
        sftp = self.c.sftp()
        try:
            sftp.posix_rename(tmp, final)
        except OSError:
            # Server without the posix-rename extension.
            try:
                sftp.remove(final)
            except OSError:
                pass
            sftp.rename(tmp, final)

    def move_func(self, path: Path, to: Path, *args, **kwargs) -> bool:
        """Copy one file; readers on the server never see a half-written file.

        With rsync, unchanged parts of an existing remote file are not sent again.
        """
        if not self.is_posix and not self._is_safe_windows_destination(to):
            log.error(f"Not copying {path}: {to} is not a file in {self.directory}")
            return False

        exceptions = []
        if self.c is None:  # make this as a decorator ("@connected")
            log.debug("Connecting ...")
            self.connect()

        for i in range(CONNECTION_RETRIES):
            try:
                self._ensure_remote_dir(to.parent)
                log.debug(f"Copying {path} to {to} ({self.active_tool})")
                if self.active_tool == "rsync":
                    if self._rsync_put(path, to):
                        return True
                    raise OeleoTransferError("rsync failed")
                self._sftp_put(path, to)
                return True
            except Exception as e:
                log.debug(f"Got an exception during moving file: {e}")
                log.debug(f"Retrying {i + 1}/{CONNECTION_RETRIES}")
                exceptions.append(str(e))
                time.sleep(1)
                self.reconnect()

        log.debug("GOT A CRITICAL EXCEPTIONS DURING COPYING FILE")
        log.debug(f"FROM     : {path}")
        log.debug(f"TO       : {to}")
        log.debug(f"EXCEPTIONS: {exceptions}")
        return False


# SharePoint now uses Microsoft Graph with modern authentication (see sharepoint.py).
from oeleo.sharepoint import SharePointConnector  # noqa: E402,F401
