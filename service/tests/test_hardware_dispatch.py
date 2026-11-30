"""Cross-platform dispatch contract tests for hardware detection (S6.1-03).

Every test drives ``detect_hardware`` through its ``platform_key`` seam.
These are **simulated** cross-platform tests -- dispatch logic and
contract invariants. Native Windows probe behavior (DXGI/
GlobalMemoryStatusEx) is proven only by windows-latest CI and the owner's
machine run.

No test here monkeypatches ``sys.platform`` globally (the ff4
anti-pattern, which poisons every other module reading it); all mocks are
dispatcher-local ``monkeypatch.setattr`` calls on the backend probe
modules, which self-guard off their home platforms anyway.
"""

from __future__ import annotations

import platform
import sys
from collections.abc import Collection
from pathlib import Path
from types import ModuleType

import pytest

from controlgauge_service.hardware import GpuInfo, detect_linux, detect_windows
from controlgauge_service.hardware import detect as detect_module
from controlgauge_service.hardware.detect import detect_hardware

#: Sentinel probe returns -- distinctive values no real probe would
#: produce, so a fabricated field can never pass for a flowed-through one.
_SENTINEL_MEMORY: tuple[int | None, int | None] = (111, 42)
_SENTINEL_CPU: tuple[str | None, int | None] = ("Fake CPU", 4)
_SENTINEL_GPUS: tuple[GpuInfo, ...] = (GpuInfo(vendor="nvidia", name="Fake GPU", vram_bytes=1),)


def _pair(platform_key: str) -> tuple[ModuleType, ModuleType]:
    """``(dispatch target, other backend)`` for a ``sys.platform``-style key."""
    if platform_key == "win32":
        return detect_windows, detect_linux
    return detect_linux, detect_windows


def _expected_os(platform_key: str) -> str:
    return "windows" if platform_key == "win32" else "linux"


def _instrument(
    monkeypatch: pytest.MonkeyPatch,
    backend: ModuleType,
    *,
    explode: Collection[str] = (),
) -> dict[str, int]:
    """Plant counted sentinel probes on one backend module; the probes
    named in ``explode`` raise instead (simulated probe failure). The
    returned counters prove invocation -- and, at zero, non-invocation
    of the wrong backend."""
    calls = {"memory": 0, "gpus": 0, "cpu": 0}

    def _memory() -> tuple[int | None, int | None]:
        calls["memory"] += 1
        if "memory" in explode:
            raise RuntimeError("simulated memory-probe failure")
        return _SENTINEL_MEMORY

    def _gpus() -> tuple[GpuInfo, ...]:
        calls["gpus"] += 1
        if "gpus" in explode:
            raise RuntimeError("simulated gpus-probe failure")
        return _SENTINEL_GPUS

    def _cpu() -> tuple[str | None, int | None]:
        calls["cpu"] += 1
        if "cpu" in explode:
            raise RuntimeError("simulated cpu-probe failure")
        return _SENTINEL_CPU

    monkeypatch.setattr(backend, "memory", _memory)
    monkeypatch.setattr(backend, "gpus", _gpus)
    monkeypatch.setattr(backend, "cpu", _cpu)
    return calls


@pytest.mark.parametrize("platform_key", ["win32", "linux"])
def test_dispatch_invokes_only_the_named_backend_and_flows_values_through(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform_key: str
) -> None:
    target, other = _pair(platform_key)
    target_calls = _instrument(monkeypatch, target)
    other_calls = _instrument(monkeypatch, other)
    monkeypatch.setattr(detect_module, "_disk_free", lambda path: 55)

    info = detect_hardware(tmp_path, platform_key=platform_key)

    assert target_calls == {"memory": 1, "gpus": 1, "cpu": 1}
    assert other_calls == {"memory": 0, "gpus": 0, "cpu": 0}
    assert info.os_name == _expected_os(platform_key)
    assert (info.ram_total_bytes, info.ram_available_bytes) == _SENTINEL_MEMORY
    assert (info.cpu_model, info.cpu_cores_logical) == _SENTINEL_CPU
    assert info.gpus == _SENTINEL_GPUS
    assert info.model_dir_free_bytes == 55
    # os_version deliberately not asserted: host-derived (test 7 pins it).


@pytest.mark.parametrize("exploding_probe", ["memory", "gpus", "cpu"])
@pytest.mark.parametrize("platform_key", ["win32", "linux"])
def test_partial_probe_failure_preserves_successful_fields(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    platform_key: str,
    exploding_probe: str,
) -> None:
    target, other = _pair(platform_key)
    target_calls = _instrument(monkeypatch, target, explode=(exploding_probe,))
    other_calls = _instrument(monkeypatch, other)
    monkeypatch.setattr(detect_module, "_disk_free", lambda path: 55)

    info = detect_hardware(tmp_path, platform_key=platform_key)  # never raises

    assert info.os_name == _expected_os(platform_key)
    assert target_calls == {"memory": 1, "gpus": 1, "cpu": 1}
    assert other_calls == {"memory": 0, "gpus": 0, "cpu": 0}
    assert info.model_dir_free_bytes == 55
    if exploding_probe == "memory":
        assert (info.ram_total_bytes, info.ram_available_bytes) == (None, None)
        assert (info.cpu_model, info.cpu_cores_logical) == _SENTINEL_CPU
        assert info.gpus == _SENTINEL_GPUS
        assert info.detection_complete is False  # a None scalar forces it
    elif exploding_probe == "cpu":
        assert (info.cpu_model, info.cpu_cores_logical) == (None, None)
        assert (info.ram_total_bytes, info.ram_available_bytes) == _SENTINEL_MEMORY
        assert info.gpus == _SENTINEL_GPUS
        assert info.detection_complete is False  # a None scalar forces it
    else:
        # gpus: an empty tuple is "nothing detected", NOT incomplete --
        # detection_complete here depends on the host's platform.release()
        # and model-dir stat, so it must not be asserted.
        assert info.gpus == ()
        assert (info.ram_total_bytes, info.ram_available_bytes) == _SENTINEL_MEMORY
        assert (info.cpu_model, info.cpu_cores_logical) == _SENTINEL_CPU


@pytest.mark.parametrize("platform_key", ["win32", "linux"])
def test_all_probes_failing_yields_all_unknown_without_raising(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform_key: str
) -> None:
    target, other = _pair(platform_key)
    target_calls = _instrument(monkeypatch, target, explode=("memory", "gpus", "cpu"))
    other_calls = _instrument(monkeypatch, other)

    info = detect_hardware(tmp_path, platform_key=platform_key)  # never raises

    assert info.os_name == _expected_os(platform_key)
    assert target_calls == {"memory": 1, "gpus": 1, "cpu": 1}
    assert other_calls == {"memory": 0, "gpus": 0, "cpu": 0}
    assert info.ram_total_bytes is None
    assert info.ram_available_bytes is None
    assert info.cpu_model is None
    assert info.cpu_cores_logical is None
    assert info.gpus == ()
    assert info.detection_complete is False
    # os_version and model_dir_free_bytes stay host-derived here -- not
    # part of the probe-failure contract, not asserted.


@pytest.mark.parametrize("platform_key", ["win32", "linux"])
def test_probe_unknown_values_are_represented_honestly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform_key: str
) -> None:
    target, _other = _pair(platform_key)
    monkeypatch.setattr(target, "memory", lambda: (None, None))
    monkeypatch.setattr(target, "gpus", lambda: ())
    monkeypatch.setattr(target, "cpu", lambda: (None, None))

    info = detect_hardware(tmp_path, platform_key=platform_key)

    assert info.os_name == _expected_os(platform_key)
    assert info.ram_total_bytes is None
    assert info.ram_available_bytes is None
    assert info.cpu_model is None
    assert info.cpu_cores_logical is None
    # An empty GPU list is honest "nothing detected", not a failure.
    assert info.gpus == ()
    assert info.detection_complete is False  # ram is None


@pytest.mark.parametrize("platform_key", ["darwin", "freebsd", "cygwin"])
def test_unsupported_platform_keys_report_os_name_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform_key: str
) -> None:
    windows_calls = _instrument(monkeypatch, detect_windows)
    linux_calls = _instrument(monkeypatch, detect_linux)

    info = detect_hardware(tmp_path, platform_key=platform_key)

    assert info.os_name == ("macos" if platform_key == "darwin" else "unknown")
    assert info.os_version is None
    assert info.cpu_model is None
    assert info.cpu_cores_logical is None
    assert info.ram_total_bytes is None
    assert info.ram_available_bytes is None
    assert info.gpus == ()
    assert info.model_dir_free_bytes is None
    assert info.detection_complete is False
    # A None-probes dispatch must invoke nothing on either backend.
    assert windows_calls == {"memory": 0, "gpus": 0, "cpu": 0}
    assert linux_calls == {"memory": 0, "gpus": 0, "cpu": 0}


def test_default_parameter_matches_real_host_platform(tmp_path: Path) -> None:
    """Behavior-preservation proof for the S6.1-03 seam refactor: calling
    without the kwarg must dispatch exactly as before it existed."""
    info = detect_hardware(tmp_path)
    assert info.os_name == {"win32": "windows", "linux": "linux", "darwin": "macos"}.get(
        sys.platform, "unknown"
    )


def test_os_version_stays_host_derived_under_forced_dispatch(tmp_path: Path) -> None:
    """Pins the documented honesty caveat in executable form: the OS
    version comes from THIS machine even when dispatch is forced to
    another platform's backend. In production ``platform_key`` is None,
    so ``os_name``/``os_version`` always agree."""
    info = detect_hardware(tmp_path, platform_key="win32")
    assert info.os_name == "windows"
    assert info.os_version == (platform.release() or None)
