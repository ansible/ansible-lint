"""Tests for vault secret initialization."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from ansible import constants as ansible_constants
from ansible.errors import AnsibleError

from ansiblelint import utils

# vault_encrypted.yml is encrypted with .vault_pass (secret123)
# and contains: {"my_secret": "test_value"}
VAULT_ENCRYPTED_FILE = str(
    Path(__file__).parent.parent / "examples/playbooks/vars/vault_encrypted.yml"
)


def test_vault_secrets_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Vault secrets are loaded from ansible configuration."""
    monkeypatch.setattr(utils, "_vault_secrets", None)
    secrets = utils._get_vault_secrets()  # ruff:ignore[private-member-access]
    assert len(secrets) >= 1
    _vault_id, secret = secrets[0]
    # Should be the real password from .vault_pass, not the dummy
    assert secret.bytes != b"x"


def test_vault_secrets_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dummy password is returned when no vault configuration exists."""
    monkeypatch.setattr(utils, "_vault_secrets", None)
    monkeypatch.setattr(ansible_constants, "DEFAULT_VAULT_PASSWORD_FILE", None)
    secrets = utils._get_vault_secrets()  # ruff:ignore[private-member-access]
    assert len(secrets) == 1
    _vault_id, secret = secrets[0]
    assert secret.bytes == b"x"


def test_vault_secrets_bad_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Graceful fallback when vault password file does not exist."""
    monkeypatch.setattr(utils, "_vault_secrets", None)
    monkeypatch.setattr(
        ansible_constants,
        "DEFAULT_VAULT_PASSWORD_FILE",
        "/nonexistent/vault_pass",
    )
    secrets = utils._get_vault_secrets()  # ruff:ignore[private-member-access]
    assert len(secrets) == 1
    _vault_id, secret = secrets[0]
    assert secret.bytes == b"x"


def test_vault_secrets_skip_prompt_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prompt-based vault identities are ignored during linting."""
    monkeypatch.setattr(utils, "_vault_secrets", None)
    monkeypatch.setattr(ansible_constants, "DEFAULT_VAULT_IDENTITY_LIST", ["prompt"])
    monkeypatch.setattr(ansible_constants, "DEFAULT_VAULT_PASSWORD_FILE", None)

    secrets = utils._get_vault_secrets()  # ruff:ignore[private-member-access]

    assert len(secrets) == 1
    assert secrets[0][1].bytes == b"x"


def test_vault_password_script_is_not_executed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Configured executable vault files are untrusted and must not run."""
    marker = tmp_path / "vault-script-ran"
    script = tmp_path / "vault-password"
    script.write_text(f"#!/bin/sh\ntouch {marker}\necho secret\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(utils, "_vault_secrets", None)
    monkeypatch.setattr(ansible_constants, "DEFAULT_VAULT_IDENTITY_LIST", [])
    monkeypatch.setattr(ansible_constants, "DEFAULT_VAULT_PASSWORD_FILE", str(script))

    secrets = utils._get_vault_secrets()  # ruff:ignore[private-member-access]

    assert len(secrets) == 1
    assert secrets[0][1].bytes == b"x"
    assert not marker.exists()


def test_make_dataloader_without_set_vault_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A DataLoader lacking set_vault_secrets support is returned as-is."""

    class _PlainLoader:
        """DataLoader variant without vault secret support."""

    monkeypatch.setattr(utils, "DataLoader", _PlainLoader)
    loader = utils._make_dataloader()  # ruff:ignore[private-member-access]
    assert isinstance(loader, _PlainLoader)


def test_vault_decrypt_with_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """Vault-encrypted files are decrypted when password is available."""
    monkeypatch.setattr(utils, "_vault_secrets", None)
    result = utils.parse_yaml_from_file(VAULT_ENCRYPTED_FILE)
    assert result is not None
    assert isinstance(result, dict)
    assert result["my_secret"] == "test_value"


def test_vault_decrypt_without_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """Vault-encrypted files cannot be decrypted with the dummy password."""
    monkeypatch.setattr(utils, "_vault_secrets", None)
    monkeypatch.setattr(ansible_constants, "DEFAULT_VAULT_PASSWORD_FILE", None)
    with pytest.raises(AnsibleError, match="Decryption failed"):
        utils.parse_yaml_from_file(VAULT_ENCRYPTED_FILE)
