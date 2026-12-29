"""SharePoint / OneDrive destination through Microsoft Graph with modern auth.

Replaces the SharePlum-based connector (password login, unmaintained since
2020), which tenants that enforce MFA or block legacy authentication reject.

Two ways to sign in (both through MSAL, Microsoft's auth library):

App-only (unattended, recommended for instrument PCs)
    An Entra ID app registration with the ``Sites.Selected`` (granted for the
    one site) or ``Sites.ReadWrite.All`` *application* permission and a client
    secret. Set ``OELEO_SHAREPOINT_TENANT_ID``, ``OELEO_SHAREPOINT_CLIENT_ID``
    and ``OELEO_SHAREPOINT_CLIENT_SECRET``.

Device code (a person signs in once, MFA works)
    Leave the client secret unset. The first run logs a URL and a code; sign in
    on any device. The refresh token is kept in a token cache file
    (``OELEO_SHAREPOINT_TOKEN_CACHE``, default ``~/.oeleo/msal_token_cache.json``)
    so later runs are unattended until the token expires from disuse.
    The app registration needs the delegated ``Files.ReadWrite.All`` and
    ``Sites.ReadWrite.All`` permissions and "Allow public client flows".

Where files go: ``OELEO_SHAREPOINT_URL`` (``https://<tenant>.sharepoint.com``),
``OELEO_SHAREPOINT_SITENAME`` and ``OELEO_SHAREPOINT_DOC_LIBRARY``. The library
may include a folder path, for example ``Documents/raw/cycler-3``. Sub-folders
of the source are kept when ``include_subdirs`` and ``external_subdirs`` are set.

Uploads are atomic from a reader's point of view: Graph only creates or
replaces the file when the whole upload has arrived.
"""

import hashlib
import logging
import os
import time
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote, urlparse

from oeleo.errors import OeleoConnectionError, OeleoSettingsError, OeleoTransferError
from oeleo.utils import require_settings, resolve_hash_algorithm

log = logging.getLogger("oeleo")

GRAPH_URL = "https://graph.microsoft.com/v1.0"
APP_SCOPES = ["https://graph.microsoft.com/.default"]
DELEGATED_SCOPES = ["Files.ReadWrite.All", "Sites.ReadWrite.All"]
DEFAULT_TOKEN_CACHE = Path.home() / ".oeleo" / "msal_token_cache.json"

SIMPLE_UPLOAD_LIMIT = 4 * 1024 * 1024  # Graph recommends upload sessions above 4 MB
UPLOAD_CHUNK_SIZE = 32 * 320 * 1024  # 10 MiB, must be a multiple of 320 KiB
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_RETRIES = 5
REQUEST_TIMEOUT = 120


_SYSTEM_CERTS_DONE = False


def use_system_certificates() -> bool:
    """Verify HTTPS with the operating system's certificate store.

    Python's ``requests`` normally trusts only the certifi bundle. Behind a
    company proxy that inspects TLS, or with an in-house root certificate
    rolled out by IT, Graph calls then fail with CERTIFICATE_VERIFY_FAILED.
    ``truststore`` (in the ``sharepoint`` extra) makes Python use the Windows,
    macOS or Linux store instead. Turn off with ``OELEO_SYSTEM_CERTS=false``.
    Returns True when the system store is in use.
    """
    global _SYSTEM_CERTS_DONE
    if _SYSTEM_CERTS_DONE:
        return True
    if os.environ.get("OELEO_SYSTEM_CERTS", "true").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }:
        return False
    try:
        import truststore
    except ImportError:
        log.debug("truststore not installed; using the certifi certificate bundle")
        return False
    truststore.inject_into_ssl()
    _SYSTEM_CERTS_DONE = True
    log.debug("Using the system certificate store for HTTPS (truststore)")
    return True


class GraphAuth:
    """Get access tokens with MSAL (client secret or device code)."""

    def __init__(
        self,
        tenant_id: str,
        client_id: str,
        client_secret: str | None = None,
        token_cache: Path | None = None,
        notify=None,
    ):
        use_system_certificates()  # before msal/requests open connections
        import msal  # imported here so oeleo works without msal for SSH/local use

        self.client_secret = client_secret
        self.notify = notify or (lambda message: log.warning(message))
        authority = f"https://login.microsoftonline.com/{tenant_id}"
        if client_secret:
            self.app = msal.ConfidentialClientApplication(
                client_id, authority=authority, client_credential=client_secret
            )
            self.cache_path = None
        else:
            self.cache_path = Path(token_cache or DEFAULT_TOKEN_CACHE)
            self.cache = msal.SerializableTokenCache()
            if self.cache_path.exists():
                self.cache.deserialize(self.cache_path.read_text())
            self.app = msal.PublicClientApplication(
                client_id, authority=authority, token_cache=self.cache
            )

    def token(self) -> str:
        if self.client_secret:
            result = self.app.acquire_token_for_client(scopes=APP_SCOPES)
        else:
            result = None
            accounts = self.app.get_accounts()
            if accounts:
                result = self.app.acquire_token_silent(
                    DELEGATED_SCOPES, account=accounts[0]
                )
            if not result:
                flow = self.app.initiate_device_flow(scopes=DELEGATED_SCOPES)
                if "user_code" not in flow:
                    raise OeleoConnectionError(
                        f"Could not start device sign-in: {flow}"
                    )
                self.notify(flow["message"])
                result = self.app.acquire_token_by_device_flow(flow)
            self._save_cache()
        if not result or "access_token" not in result:
            detail = (result or {}).get("error_description", "no token returned")
            raise OeleoConnectionError(f"SharePoint sign-in failed: {detail}")
        return result["access_token"]

    def _save_cache(self):
        """Write the token cache readable by the owner only (it holds refresh tokens)."""
        if self.cache_path is None or not self.cache.has_state_changed:
            return
        self.cache_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.cache_path.with_name(self.cache_path.name + ".tmp")
        # Create with 0600 from the start, so the file is never readable by others.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(self.cache.serialize())
        os.replace(tmp, self.cache_path)


class SharePointConnector:
    """Destination connector for a SharePoint document library (Microsoft Graph)."""

    is_local = False

    def __init__(
        self,
        username=None,  # kept for backwards compatibility; not used
        host=None,
        url=None,
        directory=None,
        tenant_id=None,
        client_id=None,
        client_secret=None,
        token_cache=None,
        include_subdirs=False,
        session=None,
        auth=None,
    ):
        self.url, self.site_name, library_path = require_settings(
            OELEO_SHAREPOINT_URL=url,
            OELEO_SHAREPOINT_SITENAME=host,
            OELEO_SHAREPOINT_DOC_LIBRARY=directory,
        )
        parts = [p for p in str(library_path).replace("\\", "/").split("/") if p]
        if not parts:
            raise OeleoSettingsError(
                "OELEO_SHAREPOINT_DOC_LIBRARY must name a document library"
            )
        self.library = parts[0]
        # Folder inside the library; external names are built below it.
        self.directory = (
            PurePosixPath(*parts[1:]) if len(parts) > 1 else PurePosixPath(".")
        )
        self.include_subdirs = include_subdirs
        self.tenant_id = tenant_id or os.environ.get("OELEO_SHAREPOINT_TENANT_ID")
        self.client_id = client_id or os.environ.get("OELEO_SHAREPOINT_CLIENT_ID")
        self.client_secret = client_secret or os.environ.get(
            "OELEO_SHAREPOINT_CLIENT_SECRET"
        )
        self.token_cache = token_cache or os.environ.get("OELEO_SHAREPOINT_TOKEN_CACHE")
        self._session = session
        self._auth = auth
        self.drive_id = None
        self.connection = None  # set to the drive id when connected (back-compat)

    def __str__(self):
        return (
            "SharePointConnector (Microsoft Graph)\n"
            f"{self.url=}\n{self.site_name=}\n{self.library=}\n{self.directory=}\n"
        )

    # ---------------------------------------------------------------- HTTP
    @property
    def session(self):
        if self._session is None:
            use_system_certificates()
            import requests

            self._session = requests.Session()
        return self._session

    @property
    def auth(self):
        if self._auth is None:
            if not (self.tenant_id and self.client_id):
                raise OeleoConnectionError(
                    "Set OELEO_SHAREPOINT_TENANT_ID and OELEO_SHAREPOINT_CLIENT_ID"
                )
            self._auth = GraphAuth(
                self.tenant_id, self.client_id, self.client_secret, self.token_cache
            )
        return self._auth

    def _request(self, method: str, url: str, authorize: bool = True, **kwargs):
        if not url.startswith("http"):
            url = GRAPH_URL + url
        headers = kwargs.pop("headers", {})
        for attempt in range(MAX_RETRIES):
            if authorize:
                headers["Authorization"] = f"Bearer {self.auth.token()}"
            response = self.session.request(
                method, url, headers=headers, timeout=REQUEST_TIMEOUT, **kwargs
            )
            if response.status_code not in RETRY_STATUS:
                return response
            wait = float(response.headers.get("Retry-After", 2**attempt))
            log.debug(f"Graph {response.status_code}; retrying in {wait} s")
            time.sleep(min(wait, 60))
        return response

    def _json(self, method: str, url: str, **kwargs) -> dict[str, Any]:
        response = self._request(method, url, **kwargs)
        if response.status_code >= 400:
            raise OeleoConnectionError(
                f"Graph {method} {url} failed: {response.status_code} {response.text[:200]}"
            )
        return response.json()

    def _item_url(self, path) -> str:
        path = PurePosixPath(path).as_posix().strip("/")
        if path in ("", "."):
            return f"/drives/{self.drive_id}/root"
        return f"/drives/{self.drive_id}/root:/{quote(path)}:"

    # ----------------------------------------------------------- connector
    def connect(self, **kwargs) -> None:
        hostname = urlparse(self.url).netloc or self.url
        site = self._json("GET", f"/sites/{hostname}:/sites/{quote(self.site_name)}")
        drives = self._json("GET", f"/sites/{site['id']}/drives").get("value", [])
        for drive in drives:
            # Match the display name ("Documents") or the URL name ("Shared Documents").
            web_name = unquote(drive.get("webUrl", "").rstrip("/").rsplit("/", 1)[-1])
            if self.library in (drive.get("name"), web_name):
                self.drive_id = drive["id"]
                self.connection = self.drive_id
                return
        names = [d.get("name") for d in drives]
        raise OeleoConnectionError(
            f"Document library {self.library!r} not found on site; available: {names}"
        )

    def reconnect(self, **kwargs) -> None:
        self.close()
        self.connect()

    def close(self) -> None:
        self.drive_id = None
        self.connection = None

    def ensure_connection(self) -> None:
        try:
            if self.drive_id is None:
                self.connect()
            response = self._request("GET", self._item_url(self.directory))
            if response.status_code == 404:
                # The target folder does not exist yet; it is created on first upload.
                return
            if response.status_code >= 400:
                raise OeleoConnectionError(
                    f"SharePoint destination not available ({response.status_code})"
                )
        except OeleoConnectionError:
            raise
        except Exception as e:
            raise OeleoConnectionError("SharePoint destination not available") from e

    def create_directory(self) -> None:
        """Nothing to do: Graph creates missing folders on the first upload."""

    def _children(self, folder) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        url = self._item_url(folder) + "/children"
        while url:
            response = self._request("GET", url)
            if response.status_code == 404:
                return items
            if response.status_code >= 400:
                raise OeleoConnectionError(
                    f"Failed to list {folder}: {response.status_code}"
                )
            data = response.json()
            items.extend(data.get("value", []))
            url = data.get("@odata.nextLink")
        return items

    def base_filter_sub_method(self, glob_pattern="", **kwargs) -> list[PurePosixPath]:
        if self.drive_id is None:
            self.connect()
        patterns = (
            glob_pattern if isinstance(glob_pattern, list) else [glob_pattern or ""]
        )
        found = []
        folders = [self.directory]
        while folders:
            folder = folders.pop()
            for item in self._children(folder):
                path = PurePosixPath(folder) / item["name"]
                if "folder" in item:
                    if self.include_subdirs:
                        folders.append(path)
                elif any(item["name"].endswith(p) for p in patterns):
                    found.append(path)
        return found

    def calculate_checksum(self, f, hide=True, algorithm: str | None = None) -> str:
        """Download the file and hash it (Graph has no SHA-256 for SharePoint files)."""
        if self.drive_id is None:
            self.connect()
        file_hash = hashlib.new(resolve_hash_algorithm(algorithm))
        try:
            response = self._request("GET", self._item_url(f) + "/content", stream=True)
            if response.status_code >= 400:
                raise OeleoTransferError(
                    f"Failed to calculate checksum for {f}: {response.status_code}"
                )
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                file_hash.update(chunk)
        except OeleoTransferError:
            raise
        except Exception as e:
            raise OeleoTransferError(f"Failed to calculate checksum for {f}") from e
        return file_hash.hexdigest()

    def move_func(self, path: Path, to, *args, **kwargs) -> bool:
        """Upload ``path`` to ``to`` (a path inside the library). Folders are created."""
        try:
            if self.drive_id is None:
                self.connect()
            size = Path(path).stat().st_size
            if size <= SIMPLE_UPLOAD_LIMIT:
                response = self._request(
                    "PUT", self._item_url(to) + "/content", data=Path(path).read_bytes()
                )
                ok = response.status_code in (200, 201)
            else:
                ok = self._upload_large(Path(path), to, size)
            if not ok:
                log.debug(f"SharePoint upload of {path} failed")
            return ok
        except Exception as e:
            log.debug(f"SharePoint upload of {path} -> {to} failed: {e}")
            return False

    def _upload_large(self, path: Path, to, size: int) -> bool:
        session = self._json(
            "POST",
            self._item_url(to) + "/createUploadSession",
            json={"item": {"@microsoft.graph.conflictBehavior": "replace"}},
        )
        upload_url = session["uploadUrl"]
        with open(path, "rb") as f:
            start = 0
            while start < size:
                chunk = f.read(UPLOAD_CHUNK_SIZE)
                end = start + len(chunk) - 1
                # The upload URL is pre-authorised; sending a token is not allowed.
                response = self._request(
                    "PUT",
                    upload_url,
                    authorize=False,
                    data=chunk,
                    headers={"Content-Range": f"bytes {start}-{end}/{size}"},
                )
                if response.status_code not in (200, 201, 202):
                    self.session.delete(upload_url, timeout=REQUEST_TIMEOUT)
                    return False
                start = end + 1
        return response.status_code in (200, 201)
