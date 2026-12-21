"""How ssh_worker chooses between password and key login (no server needed)."""

import pytest

from oeleo.workers import _resolve_use_password


@pytest.fixture
def no_ssh_env(monkeypatch):
    monkeypatch.delenv("OELEO_PASSWORD", raising=False)
    monkeypatch.delenv("OELEO_KEY_FILENAME", raising=False)
    return monkeypatch


def test_password_only_means_password_login(no_ssh_env):
    no_ssh_env.setenv("OELEO_PASSWORD", "secret")
    assert _resolve_use_password(None) is True


def test_key_file_wins_over_password(no_ssh_env):
    no_ssh_env.setenv("OELEO_PASSWORD", "secret")
    no_ssh_env.setenv("OELEO_KEY_FILENAME", r"C:\keys\id_ed25519")
    assert _resolve_use_password(None) is False


def test_neither_means_key_login(no_ssh_env):
    assert _resolve_use_password(None) is False


@pytest.mark.parametrize("explicit", [True, False])
def test_explicit_choice_is_kept(no_ssh_env, explicit):
    no_ssh_env.setenv("OELEO_PASSWORD", "secret")
    assert _resolve_use_password(explicit) is explicit
