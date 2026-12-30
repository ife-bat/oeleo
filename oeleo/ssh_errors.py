"""Turn a failed SSH connection into a message that says why it failed.

Paramiko and Fabric are optional dependencies, so paramiko is imported inside
the functions.
"""

import errno
import socket

UNREACHABLE = (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.ETIMEDOUT)


def describe(error: BaseException) -> str:
    """One line with the type and text of an exception (some have no text)."""
    text = " ".join(str(error).split())
    name = type(error).__name__
    return f"{name}: {text}" if text else name


def explain_connect_error(
    error: Exception,
    host: str,
    username: str,
    key_filename: str | None = None,
    reached_login: bool = False,
    still_connected: bool = False,
) -> str:
    """Say why connecting or logging in to an SSH server failed.

    Args:
        error: what Fabric or paramiko raised when opening the connection.
        host: the server as the user wrote it, with the port if one was given.
        username: the user name for the login.
        key_filename: the private key file; None when a password was used.
        reached_login: True if the server had already identified itself, so
            that only the login was left.
        still_connected: True if the server kept the connection open.
    """
    from paramiko.ssh_exception import (
        AuthenticationException,
        BadAuthenticationType,
        NoValidConnectionsError,
        PasswordRequiredException,
        SSHException,
    )

    server = f"SSH server {host}"

    if isinstance(error, socket.gaierror):
        return (
            f"{server}: the name was not found ({error.strerror}); is the name "
            "right, and the network or VPN up?"
        )
    if isinstance(error, NoValidConnectionsError):
        return _explain_no_connection(server, list(error.errors.values()))
    if isinstance(error, TimeoutError) or (
        isinstance(error, OSError) and error.errno in UNREACHABLE
    ):
        return _explain_no_connection(server, [error])

    login = f"could not log in to {server} as {username}"
    if key_filename and reached_login and (problem := key_file_problem(key_filename)):
        return f"{login}: {problem}"
    if isinstance(error, BadAuthenticationType):
        method = "key" if key_filename else "password"
        allowed = ", ".join(error.allowed_types)
        return (
            f"{login}: the server does not accept {method} login (it allows: {allowed})"
        )
    if reached_login and not still_connected:
        return f"{login}: the server closed the connection during login"
    # A refused key often gives another error: paramiko goes on to read the file
    # as other key types and to try the user's own keys, and raises the last
    # error. The key file can be read (checked above), so the server refused it.
    refused_key = (
        key_filename
        and reached_login
        and (
            not isinstance(error, AuthenticationException)
            or isinstance(error, PasswordRequiredException)
        )
    )
    if refused_key or str(error) == "Authentication failed.":
        secret = f"the key {key_filename}" if key_filename else "password"
        return f"{login}: the server refused the user name or {secret}"
    if isinstance(error, AuthenticationException):  # e.g. a timeout
        return f"{login}: {describe(error)}"
    if isinstance(error, SSHException) and "banner" in str(error):
        return (
            f"{server} did not answer as an SSH server ({error}); is the port right, "
            "and is the server overloaded or blocking this PC?"
        )
    return f"could not connect to {server}: {describe(error)}"


def _explain_no_connection(server: str, errors: list[OSError]) -> str:
    """Explain why no address of the server (IPv4, IPv6) could be reached."""
    if all(isinstance(e, ConnectionRefusedError) for e in errors):
        return (
            f"{server} refused the connection; is the SSH service running, and the "
            "port right?"
        )
    reasons = sorted({e.strerror or str(e) or type(e).__name__ for e in errors})
    return (
        f"{server} did not answer ({', '.join(reasons)}); is the server on, and the "
        "network or VPN up?"
    )


def key_file_problem(path: str) -> str | None:
    """Say what is wrong with a private key file, or None if it can be used."""
    from paramiko import ECDSAKey, Ed25519Key, RSAKey
    from paramiko.ssh_exception import PasswordRequiredException

    for key_class in (RSAKey, ECDSAKey, Ed25519Key):
        try:
            key_class.from_private_key_file(path)
            return None
        except OSError as e:
            return f"cannot read the key file {path} ({e.strerror or e})"
        except PasswordRequiredException:
            return (
                f"the key file {path} is protected by a passphrase, which oeleo "
                "cannot ask for; use a key without one"
            )
        except Exception:  # not this type of key: try the next one
            continue
    return f"{path} is not a private key that oeleo can use (RSA, ECDSA or Ed25519)"
