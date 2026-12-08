"""S5-02: llama-server argv and the allowlisted child environment.

Model-independent (run on Windows CI). The credential must never appear
in argv (D-017) and the child environment must carry nothing but the
allowlist plus the credential -- no ``CONTROLGAUGE_*`` secret may leak
into the child.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from controlgauge_service.model_runtime.args import (
    _ENV_ALLOWLIST,
    CREDENTIAL_ENV_VAR,
    build_child_env,
    build_server_args,
)
from controlgauge_service.model_runtime.config import EmbeddingServerConfig, GenerationServerConfig

_PORT = 51999


def test_build_server_args_generation_minimal(tmp_path: Path) -> None:
    config = GenerationServerConfig(model_path=tmp_path / "model.gguf", model_id="any")

    args = build_server_args(config, _PORT)

    assert args == [
        "--host",
        "127.0.0.1",
        "--port",
        str(_PORT),
        "--model",
        str(tmp_path / "model.gguf"),
        "--ctx-size",
        "16384",
        "--parallel",
        "1",
        "--no-webui",
        "--no-slots",
    ]


def test_build_server_args_embedding_includes_embedding_flag(tmp_path: Path) -> None:
    config = EmbeddingServerConfig(model_path=tmp_path / "model.gguf", model_id="any")

    args = build_server_args(config, _PORT)

    assert "--embedding" in args
    assert args[args.index("--ctx-size") + 1] == "2048"


def test_build_server_args_embedding_pins_physical_batch_to_context(tmp_path: Path) -> None:
    """S8-10: the embedding child's PHYSICAL batch (``--ubatch-size``,
    binary default 512) is an input limit independent of the context
    window -- the live integration battery measured the pinned b12480
    refusing any embedding input past it ("increase the physical batch
    size") even when the input sits far inside the declared context.
    Pinning the physical batch to the declared context makes the context
    the only limit, which the §4.2 char cap (derived from the same
    declared context) then enforces."""
    config = EmbeddingServerConfig(model_path=tmp_path / "model.gguf", model_id="any")

    args = build_server_args(config, _PORT)

    assert args[args.index("--ubatch-size") + 1] == "2048"


def test_build_server_args_generation_never_pins_ubatch(tmp_path: Path) -> None:
    """The physical-batch pin is embedding-only: a generation launch keeps
    the binary defaults (its inputs are prompt-shaped by the §5.5 budget,
    never one oversized embedding blob)."""
    config = GenerationServerConfig(model_path=tmp_path / "model.gguf", model_id="any")

    args = build_server_args(config, _PORT)

    assert "--ubatch-size" not in args


def test_build_server_args_omits_unset_gpu_and_threads(tmp_path: Path) -> None:
    config = GenerationServerConfig(model_path=tmp_path / "model.gguf", model_id="any")

    args = build_server_args(config, _PORT)

    assert "-ngl" not in args
    assert "--threads" not in args


def test_build_server_args_includes_set_gpu_and_threads(tmp_path: Path) -> None:
    config = GenerationServerConfig(
        model_path=tmp_path / "model.gguf", model_id="any", gpu_layers=12, threads=4
    )

    args = build_server_args(config, _PORT)

    assert args[args.index("-ngl") + 1] == "12"
    assert args[args.index("--threads") + 1] == "4"


def test_build_server_args_binds_loopback_only(tmp_path: Path) -> None:
    config = GenerationServerConfig(model_path=tmp_path / "model.gguf", model_id="any")

    args = build_server_args(config, _PORT)

    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert "0.0.0.0" not in args
    assert "::" not in args


def test_build_server_args_never_carries_the_credential(tmp_path: Path) -> None:
    config = GenerationServerConfig(model_path=tmp_path / "model.gguf", model_id="any")

    args = build_server_args(config, _PORT)

    assert "--api-key" not in args
    assert CREDENTIAL_ENV_VAR not in args


def test_build_child_env_contains_only_allowlist_plus_credential(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HOME", "/home/tester")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    # Secrets and unrelated variables that must NOT reach the child:
    monkeypatch.setenv("CONTROLGAUGE_SESSION_TOKEN", "test-only-session-token-abcdef12")
    monkeypatch.setenv("CONTROLGAUGE_DATA_DIR", "/somewhere/private")
    monkeypatch.setenv("LLAMA_ARG_MODEL", "/injected/model.gguf")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "not-ours")

    env = build_child_env("test-credential-value")

    assert env[CREDENTIAL_ENV_VAR] == "test-credential-value"
    # The invariant is the ALLOWLIST bound, not a POSIX key set: on a
    # Windows runner the allowlisted SystemRoot/ComSpec/PATHEXT/TEMP/TMP
    # are set in this process's environment and are correctly copied
    # (a healthy Windows child needs them -- args.py module docs), so
    # the exact key set is platform-dependent. What must hold on every
    # platform: nothing outside the allowlist plus the credential, and
    # every variable this test set explicitly does arrive.
    assert set(env) <= set(_ENV_ALLOWLIST) | {CREDENTIAL_ENV_VAR}
    assert {"HOME", "LANG", "PATH", "TMPDIR", CREDENTIAL_ENV_VAR} <= set(env)
    assert not any(key.startswith("CONTROLGAUGE_") for key in env)
    assert "LLAMA_ARG_MODEL" not in env
    assert "AWS_SECRET_ACCESS_KEY" not in env


def test_build_child_env_credential_present_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    env = build_child_env("test-credential-value")

    assert list(env.values()).count("test-credential-value") == 1
    assert sum(1 for key in env if key == CREDENTIAL_ENV_VAR) == 1


def test_build_child_env_survives_empty_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stripped environment still yields a usable child env with the
    credential. The allowlist-bound assertion is platform-independent;
    the exact per-platform key set pinned below is arranged by this test
    (every allowlisted key is deleted unless this branch keeps it), never
    inherited from whatever the host happens to export -- a POSIX host
    with cross-toolchain/wine variables could otherwise carry
    SystemRoot/ComSpec and break the exact-set assertion."""
    # The Windows-allowlisted keys must SURVIVE the strip on a Windows
    # runner (a healthy Windows child needs them -- asserted in the win32
    # branch below); everywhere else the whole allowlist is stripped.
    keep: set[str] = set()
    if sys.platform == "win32":
        keep = {"SystemRoot", "SYSTEMROOT", "ComSpec", "PATHEXT"}
    for key in _ENV_ALLOWLIST:
        if key not in keep:
            monkeypatch.delenv(key, raising=False)

    env = build_child_env("test-credential-value")

    assert env[CREDENTIAL_ENV_VAR] == "test-credential-value"
    assert set(env) <= set(_ENV_ALLOWLIST) | {CREDENTIAL_ENV_VAR}
    if sys.platform == "win32":
        # What a healthy Windows child requires arrives even here.
        assert {"SystemRoot", "ComSpec"} <= set(env)
    else:
        assert set(env) == {CREDENTIAL_ENV_VAR}


# --- S6.1-03: the ``environ`` injection seam (pure dict logic on any host) --------


def test_build_child_env_windows_required_keys_arrive_from_synthetic_windows_environ() -> None:
    """The Windows-side keys a healthy child needs arrive from the
    injected environ on ANY host: env construction is pure dict logic,
    so it is testable without a Windows process (the native behavior is
    proven by the windows-latest CI legs)."""
    environ = {
        "PATH": "C:\\Windows\\System32",
        "SystemRoot": "C:\\Windows",
        "SYSTEMROOT": "C:\\Windows",
        "ComSpec": "C:\\Windows\\system32\\cmd.exe",
        "PATHEXT": ".COM;.EXE;.BAT",
        "TEMP": "C:\\Windows\\Temp",
        "TMP": "C:\\Windows\\Temp",
        # A secret that must NOT ride along even when the parent has it.
        "CONTROLGAUGE_SESSION_TOKEN": "test-only-session-token-abcdef12",
    }

    env = build_child_env("test-credential-value", environ=environ)

    assert env["SystemRoot"] == "C:\\Windows"
    assert env["SYSTEMROOT"] == "C:\\Windows"
    assert env["ComSpec"] == "C:\\Windows\\system32\\cmd.exe"
    assert env["PATHEXT"] == ".COM;.EXE;.BAT"
    assert env["TEMP"] == "C:\\Windows\\Temp"
    assert env["TMP"] == "C:\\Windows\\Temp"
    assert env["PATH"] == "C:\\Windows\\System32"
    assert env[CREDENTIAL_ENV_VAR] == "test-credential-value"
    assert "CONTROLGAUGE_SESSION_TOKEN" not in env


def test_build_child_env_copies_only_allowlisted_keys_from_any_environ() -> None:
    """Full-copy proof, platform-independent (stronger than the subset
    assertion above and host-independent because the environ is
    injected): with EVERY allowlisted key present in the source, the
    child env's exact key set is allowlist + credential."""
    environ = {name: f"value-{name}" for name in _ENV_ALLOWLIST}
    # Junk that must be dropped even when the parent environment has it.
    environ.update(
        {
            "CONTROLGAUGE_SESSION_TOKEN": "test-only-session-token-abcdef12",
            "CONTROLGAUGE_DATA_DIR": "/somewhere/private",
            "AWS_SECRET_ACCESS_KEY": "not-ours",
            "LLAMA_ARG_MODEL": "/injected/model.gguf",
        }
    )

    env = build_child_env("test-credential-value", environ=environ)

    assert set(env) == set(_ENV_ALLOWLIST) | {CREDENTIAL_ENV_VAR}
    assert env[CREDENTIAL_ENV_VAR] == "test-credential-value"
    assert not any(key.startswith("CONTROLGAUGE_") for key in env)
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "LLAMA_ARG_MODEL" not in env


def test_build_child_env_windows_required_keys_absent_when_unset() -> None:
    """The allowlist copies only what the parent actually has: a source
    environ without the Windows keys yields a child env without them
    (no fabrication of defaults)."""
    environ = {"PATH": "/usr/bin:/bin", "HOME": "/home/tester"}

    env = build_child_env("test-credential-value", environ=environ)

    for key in ("SystemRoot", "SYSTEMROOT", "ComSpec", "PATHEXT", "TEMP", "TMP"):
        assert key not in env
    assert set(env) == {"PATH", "HOME", CREDENTIAL_ENV_VAR}


def test_build_child_env_default_still_reads_the_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guards the default path: without ``environ=`` the source is this
    process's ``os.environ``, exactly as before the seam existed."""
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    env = build_child_env("test-credential-value")

    assert env["PATH"] == "/usr/bin:/bin"
    assert env[CREDENTIAL_ENV_VAR] == "test-credential-value"
