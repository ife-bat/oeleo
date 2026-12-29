"""Failed SSH connections say why.

Real connections to a small SSH server in this process, so no Docker is needed.
"""

import errno
import socket
import threading

import pytest

from oeleo import cli
from oeleo.connectors import SSHConnector
from oeleo.errors import OeleoConnectionError
from oeleo.ssh_errors import explain_connect_error

paramiko = pytest.importorskip("paramiko")

PASSWORD = "right-password"


class PasswordOnlyServer(paramiko.ServerInterface):
    """Accepts one password and no keys; every command succeeds without output."""

    allowed = "password,publickey"

    def __init__(self, transport):
        pass

    def get_allowed_auths(self, username):
        return self.allowed

    def check_auth_password(self, username, password):
        if "password" in self.allowed and password == PASSWORD:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_exec_request(self, channel, command):
        def finish():
            channel.send_exit_status(0)
            channel.close()

        threading.Timer(0.05, finish).start()
        return True


class KeyOnlyServer(PasswordOnlyServer):
    allowed = "publickey"


class HangUpAtLoginServer(PasswordOnlyServer):
    """Closes the connection when a key is offered, without refusing the key."""

    def __init__(self, transport):
        self.transport = transport

    def check_auth_publickey(self, username, key):
        self.transport.close()
        return paramiko.AUTH_FAILED


@pytest.fixture
def listen():
    """Start a server that hands each connection to `handle`; returns host:port."""
    sockets = []

    def start(handle):
        listener = socket.create_server(("127.0.0.1", 0))
        sockets.append(listener)

        def serve():
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:  # the test is over
                    return
                sockets.append(connection)
                handle(connection)

        threading.Thread(target=serve, daemon=True).start()
        return f"127.0.0.1:{listener.getsockname()[1]}"

    yield start
    for s in sockets:
        s.close()


@pytest.fixture
def ssh_server(listen):
    host_key = paramiko.ECDSAKey.generate()

    def start(interface=PasswordOnlyServer):
        def handle(connection):
            transport = paramiko.Transport(connection)
            transport.add_server_key(host_key)
            transport.start_server(event=threading.Event(), server=interface(transport))

        return listen(handle)

    return start


@pytest.fixture(autouse=True)
def ssh_env(monkeypatch, tmp_path):
    # The keys of whoever runs the tests must not matter.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    monkeypatch.delenv("OELEO_KEY_FILENAME", raising=False)
    monkeypatch.setenv("OELEO_USERNAME", "tester")
    monkeypatch.setenv("OELEO_PASSWORD", PASSWORD)
    return monkeypatch


def _error(host, **kwargs) -> str:
    connector = SSHConnector(host=host, directory="/data", **kwargs)
    try:
        with pytest.raises(OeleoConnectionError) as error:
            connector.ensure_connection()
    finally:
        connector.close()
    return str(error.value)


def test_right_password_connects(ssh_server):
    connector = SSHConnector(host=ssh_server(), directory="/data", use_password=True)
    connector.ensure_connection()
    connector.close()


def test_wrong_password(ssh_server, ssh_env):
    ssh_env.setenv("OELEO_PASSWORD", "wrong-password")
    host = ssh_server()
    message = _error(host, use_password=True)
    assert f"could not log in to SSH server {host} as tester" in message
    assert "refused the user name or password" in message
    assert "wrong-password" not in message


def test_password_login_not_allowed(ssh_server):
    message = _error(ssh_server(KeyOnlyServer), use_password=True)
    assert "does not accept password login" in message
    assert "publickey" in message


def _use_key(ssh_env, path, key=None, password=None):
    if key is not None:
        key.write_private_key_file(str(path), password=password)
    ssh_env.setenv("OELEO_KEY_FILENAME", str(path))


# RSA too, because paramiko reports a refused RSA key as "Invalid key".
@pytest.mark.parametrize(
    "make_key", [paramiko.ECDSAKey.generate, lambda: paramiko.RSAKey.generate(2048)]
)
def test_refused_key(ssh_server, ssh_env, tmp_path, make_key):
    path = tmp_path / "my_key"
    _use_key(ssh_env, path, make_key())
    message = _error(ssh_server())
    assert "could not log in" in message
    assert message.endswith(f"refused the user name or the key {path}")


def test_refused_key_with_an_encrypted_default_key(ssh_server, ssh_env, tmp_path):
    # paramiko tries the user's own keys too, and raises the error from the last.
    default = tmp_path / ".ssh" / "id_rsa"
    default.parent.mkdir()
    paramiko.RSAKey.generate(2048).write_private_key_file(str(default), "phrase")
    path = tmp_path / "my_key"
    _use_key(ssh_env, path, paramiko.ECDSAKey.generate())
    assert _error(ssh_server()).endswith(f"refused the user name or the key {path}")


def test_connection_closed_during_login(ssh_server, ssh_env, tmp_path):
    _use_key(ssh_env, tmp_path / "my_key", paramiko.RSAKey.generate(2048))
    message = _error(ssh_server(HangUpAtLoginServer))
    assert message.endswith("the server closed the connection during login")


def test_missing_key_file(ssh_server, ssh_env, tmp_path):
    _use_key(ssh_env, tmp_path / "no_key")
    message = _error(ssh_server())
    assert f"cannot read the key file {tmp_path / 'no_key'}" in message


def test_key_file_with_passphrase(ssh_server, ssh_env, tmp_path):
    path = tmp_path / "locked_key"
    _use_key(ssh_env, path, paramiko.ECDSAKey.generate(), password="phrase")
    assert f"key file {path} is protected by a passphrase" in _error(ssh_server())


def test_file_that_is_not_a_key(ssh_server, ssh_env, tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("not a key\n")
    _use_key(ssh_env, path)
    assert f"{path} is not a private key" in _error(ssh_server())


def test_nothing_listens_on_the_port():
    with socket.create_server(("127.0.0.1", 0)) as s:
        host = f"127.0.0.1:{s.getsockname()[1]}"
    message = _error(host, use_password=True)
    assert f"SSH server {host} refused the connection" in message
    assert "log in" not in message


@pytest.mark.parametrize("use_password", [True, False])
def test_server_that_is_not_ssh(listen, ssh_env, tmp_path, use_password):
    _use_key(ssh_env, tmp_path / "no_key")  # must not hide the wrong port

    def answer(connection):
        connection.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
        connection.close()

    message = _error(listen(answer), use_password=use_password)
    assert "did not answer as an SSH server" in message


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (socket.gaierror(-2, "Name or service not known"), "name was not found"),
        (TimeoutError(errno.ETIMEDOUT, "timed out"), "did not answer"),
        (OSError(errno.ENETUNREACH, "Network is unreachable"), "did not answer"),
        (
            paramiko.ssh_exception.NoValidConnectionsError(
                {("10.0.0.1", 22): OSError(errno.EHOSTUNREACH, "No route to host")}
            ),
            "did not answer (No route to host)",
        ),
        (
            paramiko.AuthenticationException("Authentication timeout."),
            "as tester: AuthenticationException: Authentication timeout.",
        ),
        (RuntimeError("something new"), "RuntimeError: something new"),
    ],
)
def test_errors_that_need_a_broken_network(error, expected):
    message = explain_connect_error(error, host="lab-server", username="tester")
    assert "lab-server" in message
    assert expected in message


def test_cli_prints_and_logs_the_reason(ssh_server, ssh_env, tmp_path, capsys):
    ssh_env.setenv("OELEO_PASSWORD", "wrong-password")
    ssh_env.setenv("OELEO_EXTERNAL_HOST", ssh_server())
    ssh_env.setenv("OELEO_BASE_DIR_FROM", str(tmp_path))
    ssh_env.setenv("OELEO_BASE_DIR_TO", "/data")
    ssh_env.setenv("OELEO_DB_NAME", str(tmp_path / "test.db"))
    ssh_env.setenv("OELEO_FILTER_EXTENSION", ".res")
    ssh_env.setenv("OELEO_LOG_DIR", str(tmp_path))
    ssh_env.chdir(tmp_path)

    assert cli.main(["run", "--target", "ssh"]) == 4

    reason = "refused the user name or password"
    err = capsys.readouterr().err
    assert reason in err
    assert "Traceback" not in err
    log_text = (tmp_path / "oeleo.log").read_text()
    assert reason in log_text
    assert "wrong-password" not in log_text
    assert "connection lost" not in log_text  # there never was a connection
