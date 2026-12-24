"""Tests for the translation-engine layer (``docs/ARCHITECTURE.md`` §5).

The unit tests mock ``subprocess`` so they run anywhere.  The integration tests
at the bottom exercise the real LocalTranslate Flatpak CLI and are skipped
automatically when the app is not installed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from fex.core.contracts import (
    EngineInfo,
    EngineMemory,
    EngineStatus,
    TranslationOptions,
)
from fex.core.errors import (
    EngineError,
    EngineTimeoutError,
    EngineUnavailableError,
)
from fex.engines import (
    DEFAULT_ENGINE_ORDER,
    ArgosEngine,
    EngineManager,
    LocalTranslateEngine,
    PeakRssSampler,
    TranslationEngine,
    clean_error_text,
    current_rss_bytes,
    resolve_options,
)
from fex.engines import argos as argos_module
from fex.engines import localtranslate as lt_module
from fex.engines.base import wrap_engine_error

# Names the engine expects under <install>/files/share/localtranslate/models/firefox
MODEL_FILES = (
    "model.enfa.intgemm.alphas.bin",
    "lex.50.50.enfa.s2t.bin",
    "vocab.enfa.spm",
)


# ---------------------------------------------------------------------------
# Fakes and helpers
# ---------------------------------------------------------------------------
class FakeRun:
    """Stand-in for ``subprocess.run`` used by the Flatpak probe."""

    def __init__(
        self,
        *,
        installed: bool = True,
        version: str = "0.6.0",
        location: str | None = None,
        location_ok: bool = True,
        info_stderr: str = "",
    ) -> None:
        self.installed = installed
        self.version = version
        self.location = location
        self.location_ok = location_ok
        self.info_stderr = info_stderr
        self.calls: list[list[str]] = []

    def __call__(self, argv, **kwargs):
        argv = list(argv)
        self.calls.append(argv)
        if "--show-location" in argv:
            if not self.location_ok or self.location is None:
                return subprocess.CompletedProcess(argv, 1, "", "no location")
            return subprocess.CompletedProcess(argv, 0, self.location + "\n", "")
        if "info" in argv:
            if not self.installed:
                return subprocess.CompletedProcess(
                    argv, 1, "", self.info_stderr or "error: app not installed"
                )
            stdout = (
                "LocalTranslate - Translate text offline\n\n"
                "          ID: dev.ters.LocalTranslate\n"
                f"     Version: {self.version}\n"
                "     License: GPL-3.0-only\n"
            )
            return subprocess.CompletedProcess(argv, 0, stdout, "")
        raise AssertionError(f"unexpected probe command: {argv}")


class FakeProc:
    """Minimal ``Popen`` replacement for ``LocalTranslateEngine._spawn``."""

    def __init__(
        self,
        *,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
        pid: int = 424242,
        timeout: bool = False,
        on_communicate=None,
    ) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode
        self.pid = pid
        self.timeout = timeout
        self.on_communicate = on_communicate
        self.killed = False
        self.communicate_calls = 0
        self.received_input: str | None = None
        self.kwargs: dict = {}

    def communicate(self, input=None, timeout=None):
        self.communicate_calls += 1
        self.received_input = input
        if self.communicate_calls == 1 and self.on_communicate is not None:
            self.on_communicate(self, input)
        if self.timeout and self.communicate_calls == 1:
            raise subprocess.TimeoutExpired(cmd="localtranslate", timeout=timeout or 1)
        return self._stdout, self._stderr

    def kill(self) -> None:
        self.killed = True


class FakePopen:
    """Scripted ``subprocess.Popen`` replacement."""

    def __init__(self, *specs: dict) -> None:
        self.specs = [dict(spec) for spec in specs]
        self.calls: list[list[str]] = []
        self.processes: list[FakeProc] = []
        self.popen_kwargs: list[dict] = []

    def __call__(self, argv, **kwargs):
        if not self.specs:
            raise AssertionError(f"unexpected extra Popen call: {list(argv)}")
        self.calls.append(list(argv))
        self.popen_kwargs.append(kwargs)
        spec = self.specs.pop(0)
        proc = FakeProc(**spec)
        proc.kwargs = kwargs
        self.processes.append(proc)
        return proc


def make_install(tmp_path: Path, files: tuple[str, ...] = MODEL_FILES, *, registry: bool = True) -> tuple[Path, int]:
    """Create a fake Flatpak install tree and return (install_dir, model_bytes)."""
    install = tmp_path / "install"
    model_dir = install / "files" / "share" / "localtranslate" / "models" / "firefox"
    model_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    for index, name in enumerate(files):
        payload = b"x" * (100 + index)
        (model_dir / name).write_bytes(payload)
        total += len(payload)
    if registry:
        (model_dir / "registry.json").write_text("{}", encoding="utf-8")
    return install, total


def make_engine(
    monkeypatch,
    tmp_path: Path,
    *,
    files: tuple[str, ...] = MODEL_FILES,
    registry: bool = True,
    installed: bool = True,
    location_ok: bool = True,
    version: str = "0.6.0",
    probe_ttl: float = 0.0,
    **kwargs,
) -> tuple[LocalTranslateEngine, int, FakeRun]:
    install, model_bytes = make_install(tmp_path, files, registry=registry)
    fake_run = FakeRun(
        installed=installed,
        version=version,
        location=str(install) if installed else None,
        location_ok=location_ok,
    )
    monkeypatch.setattr(lt_module.subprocess, "run", fake_run)
    engine = LocalTranslateEngine(
        flatpak_bin="/usr/bin/flatpak",
        probe_ttl=probe_ttl,
        use_taskset=False,
        **kwargs,
    )
    return engine, model_bytes, fake_run


# ---------------------------------------------------------------------------
# base helpers
# ---------------------------------------------------------------------------
def test_resolve_options_variants():
    assert resolve_options(None).engine == "auto"
    opts = resolve_options({"engine": "argos", "cpu_threads": 3, "unknown": 1})
    assert isinstance(opts, TranslationOptions)
    assert opts.engine == "argos"
    assert opts.cpu_threads == 3
    same = TranslationOptions(engine="localtranslate")
    assert resolve_options(same) is same
    duck = types.SimpleNamespace(engine="argos", cpu_threads=4, style="formal", ignored=True)
    resolved = resolve_options(duck)
    assert resolved.engine == "argos"
    assert resolved.cpu_threads == 4
    assert resolved.style == "formal"
    # A duck object with no known fields falls back to defaults.
    assert resolve_options(types.SimpleNamespace(ignored=True)).engine == "auto"


def test_clean_error_text_and_wrap():
    assert clean_error_text("  a\n\n b\t c  ") == "a b c"
    long = clean_error_text("x" * 100, limit=20)
    assert len(long) <= 20 and long.endswith("…")
    error = wrap_engine_error(RuntimeError("boom"), engine="localtranslate")
    assert isinstance(error, EngineError)
    assert "localtranslate failed" in str(error) and "RuntimeError: boom" in str(error)
    existing = EngineError("already")
    assert wrap_engine_error(existing, engine="x") is existing


def test_peak_rss_sampler_samples_current_process():
    sampler = PeakRssSampler(interval=0.01)
    sampler.start(os.getpid())
    deadline = time.time() + 1.0
    while time.time() < deadline and sampler.peak == 0:
        time.sleep(0.01)
    peak = sampler.stop()
    assert peak > 0
    assert sampler.current > 0


# ---------------------------------------------------------------------------
# LocalTranslate probe / validation
# ---------------------------------------------------------------------------
def test_probe_complete_install(monkeypatch, tmp_path):
    engine, model_bytes, fake_run = make_engine(monkeypatch, tmp_path, version="0.6.0")
    assert engine.is_available() is True
    assert len(fake_run.calls) == 2  # flatpak info + --show-location
    status = engine.get_status()
    assert status.available is True
    assert status.ready is False  # not initialized yet
    assert status.state == "idle"
    assert status.version == "0.6.0"
    assert status.model_size_bytes == model_bytes
    assert status.model_path.endswith("files/share/localtranslate/models/firefox")
    assert "3/3" in status.detail
    assert "GPL-3.0-only" in status.license and "MPL-2.0" in status.license
    assert status.backend.startswith("flatpak:dev.ters.LocalTranslate")
    assert status.offline is True
    assert status.supports_batch is True and status.supports_context is False
    info = engine.info()
    assert info.name == "localtranslate" and info.available is True
    assert info.model_size_bytes == model_bytes
    assert info.license == engine.license


def test_probe_flatpak_missing(monkeypatch):
    monkeypatch.setattr(lt_module.shutil, "which", lambda name: None)
    engine = LocalTranslateEngine()
    assert engine.is_available() is False
    status = engine.get_status()
    assert status.available is False
    assert status.state == "unavailable"
    assert "flatpak is not installed" in status.error
    with pytest.raises(EngineUnavailableError):
        engine.initialize()


def test_probe_app_not_installed(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path, installed=False)
    assert engine.is_available() is False
    status = engine.get_status()
    assert status.state == "unavailable"
    assert "not installed" in status.error
    with pytest.raises(EngineUnavailableError):
        engine.initialize()


def test_probe_missing_model_files_marks_unavailable(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path, files=())
    assert engine.is_available() is False
    status = engine.get_status()
    assert status.available is False
    assert status.state == "unavailable"
    assert "model files are missing" in status.error
    assert "en→fa" in status.error
    with pytest.raises(EngineUnavailableError):
        engine.initialize()


def test_probe_incomplete_model_files_marks_unavailable(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path, files=MODEL_FILES[:2])
    assert engine.is_available() is False
    status = engine.get_status()
    assert status.available is False
    assert "incomplete" in status.error
    assert MODEL_FILES[2] in status.error


def test_probe_missing_registry_marks_unavailable(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path, registry=False)
    assert engine.is_available() is False
    status = engine.get_status()
    assert status.available is False
    assert "registry.json" in status.error


def test_probe_unknown_install_location_is_not_a_guess(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path, location_ok=False)
    # The app is installed but its model directory cannot be inspected; the
    # engine must not report unavailable on a guess.
    assert engine.is_available() is True
    status = engine.get_status()
    assert status.available is True
    assert "could not be verified" in status.detail
    assert status.model_size_bytes == 0


def test_probe_respects_ttl_and_force(monkeypatch, tmp_path):
    engine, _bytes, fake_run = make_engine(monkeypatch, tmp_path, probe_ttl=60.0)
    engine.initialize()
    assert len(fake_run.calls) == 2
    assert engine.is_available() is True
    assert engine.get_status().available is True
    assert len(fake_run.calls) == 2  # cached within TTL
    engine._probe(force=True)
    assert len(fake_run.calls) == 4


def test_probe_handles_flatpak_timeout(monkeypatch):
    def boom(argv, **kwargs):
        raise subprocess.TimeoutExpired(cmd=list(argv), timeout=kwargs.get("timeout", 10))

    monkeypatch.setattr(lt_module.subprocess, "run", boom)
    engine = LocalTranslateEngine(flatpak_bin="/usr/bin/flatpak", probe_ttl=0)
    assert engine.is_available() is False
    assert "timed out" in engine.get_status().error


@pytest.mark.parametrize(
    "kwargs",
    [
        {"app_id": "bad id"},
        {"app_id": "--help"},
        {"command_name": "bad command"},
        {"command_name": "--version"},
        {"source_lang": ""},
        {"target_lang": "fa;rm -rf"},
        {"source_lang": "english"},
        {"target_lang": "f"},
    ],
)
def test_invalid_configuration_is_rejected(kwargs):
    with pytest.raises(ValueError):
        LocalTranslateEngine(**kwargs)


# ---------------------------------------------------------------------------
# CPU thread limiting / command construction
# ---------------------------------------------------------------------------
def test_build_command_uses_taskset_and_thread_env(monkeypatch):
    monkeypatch.setattr(lt_module.shutil, "which", lambda name: "/usr/bin/taskset" if name == "taskset" else None)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1, 2, 3})
    engine = LocalTranslateEngine(flatpak_bin="/usr/bin/flatpak")
    argv, env, used_env = engine._build_command(TranslationOptions(cpu_threads=2))
    assert used_env is True
    assert argv[0] == "/usr/bin/taskset" and argv[1] == "-c" and argv[2] == "0,1"
    assert argv[3] == "/usr/bin/flatpak"
    assert argv[4:7] == ["run", "--command=localtranslate", "--env=OMP_NUM_THREADS=2"]
    assert "--env=OPENBLAS_NUM_THREADS=2" in argv
    assert "--env=MKL_NUM_THREADS=2" in argv
    assert argv[-5:] == ["dev.ters.LocalTranslate", "--from", "en", "--to", "fa"]
    assert env["OMP_NUM_THREADS"] == "2"
    assert env["OPENBLAS_NUM_THREADS"] == "2"
    assert env["MKL_NUM_THREADS"] == "2"
    assert env["NUMEXPR_NUM_THREADS"] == "2"

    argv3, env3, _ = engine._build_command(TranslationOptions(cpu_threads=3))
    assert argv3[2] == "0,1,2"
    assert env3["OMP_NUM_THREADS"] == "3"
    assert "--env=OMP_NUM_THREADS=3" in argv3

    argv_no_env, _env, used = engine._build_command(
        TranslationOptions(cpu_threads=2), include_env_flags=False
    )
    assert used is False
    assert not any(arg.startswith("--env=") for arg in argv_no_env)
    assert argv_no_env[-5:] == ["dev.ters.LocalTranslate", "--from", "en", "--to", "fa"]


def test_build_command_without_taskset_and_affinity_fallback(monkeypatch):
    monkeypatch.setattr(lt_module.shutil, "which", lambda name: None)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: (_ for _ in ()).throw(OSError("no")))
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    engine = LocalTranslateEngine(flatpak_bin="/usr/bin/flatpak")
    argv, _env, _used = engine._build_command(TranslationOptions(cpu_threads=3))
    assert argv[0] == "/usr/bin/flatpak"
    assert engine._cpu_list(3) == "0,1,2"
    assert engine._cpu_list(99) == "0,1,2,3,4,5,6,7"
    # taskset disabled explicitly
    engine2 = LocalTranslateEngine(
        flatpak_bin="/usr/bin/flatpak", use_taskset=False
    )
    argv2, _env2, _ = engine2._build_command(TranslationOptions(cpu_threads=2))
    assert argv2[0] == "/usr/bin/flatpak"


def test_build_command_missing_flatpak_raises(monkeypatch):
    monkeypatch.setattr(lt_module.shutil, "which", lambda name: None)
    engine = LocalTranslateEngine()
    with pytest.raises(EngineUnavailableError):
        engine._build_command(TranslationOptions())


# ---------------------------------------------------------------------------
# CLI invocation: success, errors, mapping, retries, timeout
# ---------------------------------------------------------------------------
def test_translate_success_and_call_accounting(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen({"stdout": "سلام، دنیا!\n"})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    result = engine.translate("Hello, world!")
    assert result == "سلام، دنیا!"
    assert engine.call_count == 1
    assert engine.last_error == ""
    assert engine.initialized is True
    assert fake.calls[0][-5:] == ["dev.ters.LocalTranslate", "--from", "en", "--to", "fa"]
    status = engine.get_status()
    assert status.ready is True and status.state == "ready"
    assert status.model_loaded is False


def test_blank_and_whitespace_text_does_not_spawn(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen({"stdout": "۴۲.\n"})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    assert engine.translate("") == ""
    assert engine.translate("  \n\t\n ") == "  \n\t\n "
    assert engine.translate(None) == ""  # type: ignore[arg-type]
    assert engine.translate(42) == "۴۲."  # type: ignore[arg-type]
    # only the non-empty integer was sent to the CLI
    assert len(fake.calls) == 1


def test_translate_stdout_error_pattern_exit_zero(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen({"stdout": 'Language pair "enfa" not available.\n', "returncode": 0})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    with pytest.raises(EngineError) as excinfo:
        engine.translate("Hello.")
    message = str(excinfo.value)
    assert "reported" in message and "not available" in message
    assert engine.call_count == 0
    assert "not available" in engine.last_error
    # A failed call is recorded in ``error``; lifecycle state stays usable.
    status = engine.get_status()
    assert status.state == "ready"
    assert "not available" in status.error


def test_translate_stdout_usage_error_is_detected(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(
        lt_module.subprocess, "Popen", FakePopen({"stdout": "Usage: localtranslate [options]\n"})
    )
    with pytest.raises(EngineError, match="reported"):
        engine.translate("Hello.")


def test_translate_nonzero_exit_reports_stderr_without_leaking_source(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    secret = "TOP_SECRET_SOURCE_TEXT"
    fake = FakePopen(
        {
            "stdout": "",
            "stderr": "LocalTranslate: could not load the model file\n",
            "returncode": 1,
        }
    )
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    with pytest.raises(EngineError) as excinfo:
        engine.translate(secret)
    message = str(excinfo.value)
    assert "exit code 1" in message
    assert "could not load the model file" in message
    assert secret not in message
    assert engine.call_count == 0


def test_translate_multiline_preserves_blank_lines_and_crlf(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen(
        {"stdout": "خط اول.\nخط دوم.\nخط سوم.\n"},
        {"stdout": "خط اول.\nخط دوم.\n"},
    )
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    # Pure LF input: blank and whitespace-only lines are preserved untouched.
    result = engine.translate("First.\n\n  \nThird.\nFourth.")
    assert result == "خط اول.\n\n  \nخط دوم.\nخط سوم."
    assert fake.processes[0].received_input == "First.\nThird.\nFourth."
    # CRLF input keeps CRLF line endings in the output.
    result2 = engine.translate("One.\r\nTwo.")
    assert result2 == "خط اول.\r\nخط دوم."
    assert fake.processes[1].received_input == "One.\nTwo."


def test_translate_accepts_plain_dict_options(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(lt_module.subprocess, "Popen", FakePopen({"stdout": "سلام.\n"}))
    assert engine.translate("Hello.", {"cpu_threads": 2, "unknown": True}) == "سلام."


def test_batch_preserves_length_blank_and_multiline_segments(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen({"stdout": "یک.\nدو.\nسه.\nچهار.\n"})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    segments = ["One.", "", "   ", "Two.\nThree.", "Four."]
    result = engine.translate_batch(segments)
    assert len(result) == len(segments) == 5
    assert result[0] == "یک."
    assert result[1] == ""
    assert result[2] == "   "
    assert result[3] == "دو.\nسه."
    assert result[4] == "چهار."
    # only non-blank lines were sent, merged into one CLI call
    assert len(fake.calls) == 1
    assert fake.processes[0].received_input == "One.\nTwo.\nThree.\nFour."


def test_batch_handles_non_string_and_empty_input(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen({"stdout": "۱۲۳.\n"})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    assert engine.translate_batch([]) == []
    assert len(fake.calls) == 0
    result = engine.translate_batch([None, 123, "   "])  # type: ignore[list-item]
    assert result == ["", "۱۲۳.", "   "]


def test_batch_mapping_mismatch_falls_back_to_per_line(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    # First (batch) call returns three lines for two inputs -> retry per line.
    fake = FakePopen(
        {"stdout": "یک.\nدو.\nسه.\n"},
        {"stdout": "یک.\n"},
        {"stdout": "دو.\n"},
    )
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    result = engine.translate_batch(["First.", "Second."])
    assert result == ["یک.", "دو."]
    assert len(fake.calls) == 3
    assert fake.processes[1].received_input == "First."
    assert fake.processes[2].received_input == "Second."


def test_single_line_mapping_mismatch_is_salvaged(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    # Wrapped output (2 lines) for 1 input line: batch attempt and per-line
    # attempt both mismatch, so the adapter joins the wrapped lines.
    fake = FakePopen(
        {"stdout": "بخش اول\nبخش دوم\n"},
        {"stdout": "بخش اول\nبخش دوم\n"},
    )
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    assert engine.translate("One long line that wrapped.") == "بخش اول بخش دوم"
    assert len(fake.calls) == 2


def test_single_line_mapping_mismatch_with_empty_output_fails(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    # Empty CLI output for a non-empty input -> no usable translation at all.
    fake = FakePopen({"stdout": ""}, {"stdout": ""})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    with pytest.raises(EngineError, match="no usable translation"):
        engine.translate("Hello.")


def test_old_flatpak_env_flag_retry_is_remembered(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    unknown_env = {"stdout": "", "stderr": "error: Unknown option --env\n", "returncode": 1}
    fake = FakePopen(
        unknown_env,
        {"stdout": "سلام.\n"},
        {"stdout": "خداحافظ.\n"},
    )
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    assert engine.translate("Hello.") == "سلام."
    # First attempt used --env, retry did not, and the capability is disabled.
    assert any(arg.startswith("--env=") for arg in fake.calls[0])
    assert not any(arg.startswith("--env=") for arg in fake.calls[1])
    assert engine._env_flags_supported is False
    # A later call goes straight to the working command form.
    assert engine.translate("Goodbye.") == "خداحافظ."
    assert len(fake.calls) == 3
    assert not any(arg.startswith("--env=") for arg in fake.calls[2])


def test_unrelated_error_does_not_trigger_env_retry(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen(
        {"stdout": "", "stderr": "error: something else failed\n", "returncode": 1},
    )
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    with pytest.raises(EngineError, match="exit code 1"):
        engine.translate("Hello.")
    assert len(fake.calls) == 1
    assert engine._env_flags_supported is True


def test_timeout_kills_process_and_raises_engine_timeout(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen({"timeout": True})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    with pytest.raises(EngineTimeoutError, match="did not finish"):
        engine.translate("Hello.")
    killed = fake.processes[0]
    assert killed.killed is True
    assert killed.communicate_calls == 2  # reaped after the kill
    assert engine.call_count == 0


def test_popen_is_started_in_new_session(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    fake = FakePopen({"stdout": "سلام.\n"})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    engine.translate("Hello.")
    assert fake.popen_kwargs[0].get("start_new_session") is True


@pytest.mark.skipif(sys.platform != "linux", reason="process groups are POSIX-specific")
def test_timeout_kills_grandchildren(monkeypatch, tmp_path):
    """Regression: ``flatpak→bwrap→localtranslate`` must not survive a timeout."""
    engine = LocalTranslateEngine(track_memory=False)
    pid_file = tmp_path / "grandchild.pid"
    child_code = "import time; time.sleep(60)"
    parent_code = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(60)\n"
    )
    with pytest.raises(EngineTimeoutError):
        engine._spawn([sys.executable, "-c", parent_code], "x", 1.0, os.environ.copy())
    child_pid = int(pid_file.read_text())
    try:
        import psutil

        deadline = time.time() + 3.0
        while time.time() < deadline:
            try:
                proc = psutil.Process(child_pid)
                if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                    break
            except psutil.NoSuchProcess:
                break
            time.sleep(0.05)
        with pytest.raises(psutil.NoSuchProcess):
            psutil.Process(child_pid)
    finally:
        try:
            os.kill(child_pid, 9)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# status / memory
# ---------------------------------------------------------------------------
class FakeSampler:
    instances: list["FakeSampler"] = []

    def __init__(self, interval: float = 0.04) -> None:
        self.interval = interval
        self.started_pid = None
        self.stopped = False
        self._peak = 0
        self.current = 123_456
        FakeSampler.instances.append(self)

    def start(self, pid: int):
        self.started_pid = pid
        self._peak = 999_000
        return self

    def stop(self) -> int:
        self.stopped = True
        return self._peak

    @property
    def peak(self) -> int:
        return self._peak


def test_status_busy_and_memory_reporting(monkeypatch, tmp_path):
    FakeSampler.instances = []
    monkeypatch.setattr(lt_module, "PeakRssSampler", FakeSampler)
    monkeypatch.setattr(lt_module, "current_rss_bytes", lambda: 55_555)
    engine, model_bytes, _run = make_engine(monkeypatch, tmp_path)

    observed: dict = {}

    def on_communicate(proc, payload):
        observed["status"] = engine.get_status()
        observed["memory"] = engine.get_memory_usage()

    fake = FakePopen({"stdout": "سلام.\n", "pid": 777, "on_communicate": on_communicate})
    monkeypatch.setattr(lt_module.subprocess, "Popen", fake)
    engine.translate("Hello.")

    assert observed["status"].state == "busy"
    assert observed["status"].model_loaded is True
    assert observed["memory"].child_rss_bytes == 123_456
    sampler = FakeSampler.instances[0]
    assert sampler.started_pid == 777
    assert sampler.stopped is True

    memory = engine.get_memory_usage()
    assert memory.rss_bytes == 55_555
    assert memory.model_bytes == model_bytes
    assert memory.peak_rss_bytes == 999_000
    assert memory.child_rss_bytes == 0
    assert "short-lived" in memory.detail

    status = engine.get_status()
    assert status.state == "ready"
    assert status.model_loaded is False
    assert status.ready is True
    assert status.error == ""


def test_unload_returns_engine_to_idle(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(lt_module.subprocess, "Popen", FakePopen({"stdout": "سلام.\n"}))
    engine.initialize()
    engine.translate("Hello.")
    assert engine.get_status().state == "ready"
    engine.unload()
    status = engine.get_status()
    assert status.state == "idle"
    assert status.ready is False
    assert engine.initialized is False


def test_translate_after_unload_works(monkeypatch, tmp_path):
    engine, _bytes, _run = make_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(
        lt_module.subprocess,
        "Popen",
        FakePopen({"stdout": "سلام.\n"}, {"stdout": "خداحافظ.\n"}),
    )
    engine.initialize()
    engine.unload()
    assert engine.translate("Hello.") == "سلام."
    assert engine.translate("Goodbye.") == "خداحافظ."


# ---------------------------------------------------------------------------
# Argos adapter (optional; faked argostranslate module)
# ---------------------------------------------------------------------------
class FakeArgosTranslation:
    def __init__(self, *, fail: bool = False, suffix: str = "") -> None:
        self.fail = fail
        self.suffix = suffix
        self.calls: list[str] = []

    def translate(self, text: str) -> str:
        self.calls.append(text)
        if self.fail:
            raise RuntimeError("argos boom")
        return f"ترجمه:{text}{self.suffix}"


def install_fake_argos(
    monkeypatch,
    *,
    languages: tuple[str, ...] = ("en", "fa"),
    translation: FakeArgosTranslation | None = None,
    version: str = "1.11.0",
    list_error: Exception | None = None,
):
    root = types.ModuleType("argostranslate")
    root.__version__ = version
    root.__path__ = []  # mark as package
    package = types.ModuleType("argostranslate.package")
    translate_mod = types.ModuleType("argostranslate.translate")
    translation = translation or FakeArgosTranslation()

    class FakeLanguage:
        def __init__(self, code: str) -> None:
            self.code = code

        def get_translation(self, target):
            if self.code == "en" and target.code == "fa":
                return translation
            return None

    def get_installed_languages():
        if list_error is not None:
            raise list_error
        return [FakeLanguage(code) for code in languages]

    translate_mod.get_installed_languages = get_installed_languages
    package.get_installed_languages = get_installed_languages
    root.package = package
    root.translate = translate_mod
    monkeypatch.setitem(sys.modules, "argostranslate", root)
    monkeypatch.setitem(sys.modules, "argostranslate.package", package)
    monkeypatch.setitem(sys.modules, "argostranslate.translate", translate_mod)
    return translation


def test_argos_not_installed_is_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "argostranslate", None)
    monkeypatch.setitem(sys.modules, "argostranslate.package", None)
    monkeypatch.setitem(sys.modules, "argostranslate.translate", None)
    engine = ArgosEngine(probe_ttl=0)
    assert engine.is_available() is False
    status = engine.get_status()
    assert status.available is False
    assert status.state == "unavailable"
    assert "argostranslate is not installed" in status.error
    with pytest.raises(EngineUnavailableError):
        engine.initialize()


def test_argos_missing_language_package(monkeypatch):
    install_fake_argos(monkeypatch, languages=("en",))
    engine = ArgosEngine(probe_ttl=0)
    assert engine.is_available() is False
    status = engine.get_status()
    assert "missing: fa" in status.error


def test_argos_probe_listing_error(monkeypatch):
    install_fake_argos(monkeypatch, list_error=RuntimeError("broken index"))
    engine = ArgosEngine(probe_ttl=0)
    assert engine.is_available() is False
    assert "could not list installed languages" in engine.get_status().error


def test_argos_translate_batch_and_memory(monkeypatch, tmp_path):
    install_fake_argos(monkeypatch, translation=FakeArgosTranslation(suffix="!"))
    packages = tmp_path / "argos-packages"
    pkg_dir = packages / "translate-en_fa-1_5"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "model.bin").write_bytes(b"x" * 4096)
    monkeypatch.setenv("ARGOS_PACKAGES_DIR", str(packages))
    monkeypatch.setattr(argos_module, "current_rss_bytes", lambda: 77_000)

    engine = ArgosEngine(probe_ttl=0)
    assert engine.is_available() is True
    status = engine.get_status()
    assert status.available is True
    assert status.state == "idle"
    assert status.model_loaded is False
    assert status.model_size_bytes == 4096
    assert status.model_path == str(pkg_dir)
    assert status.version == "1.11.0"
    assert "MIT or CC0" in status.license

    engine.initialize()
    assert engine.translate("Hello.") == "ترجمه:Hello.!"
    assert engine.translate("") == ""
    assert engine.translate(None) == ""  # type: ignore[arg-type]
    assert engine.call_count == 1
    status = engine.get_status()
    assert status.model_loaded is True
    assert status.ready is True
    assert status.state == "ready"

    result = engine.translate_batch(["One.", "", "  ", "Two.\nThree."])
    assert result == [
        "ترجمه:One.!",
        "",
        "  ",
        "ترجمه:Two.!\nترجمه:Three.!",
    ]
    assert engine.call_count == 2
    memory = engine.get_memory_usage()
    assert memory.rss_bytes == 77_000
    assert memory.peak_rss_bytes == 77_000
    assert memory.model_bytes == 4096
    assert memory.child_rss_bytes == 0

    engine.unload()
    status = engine.get_status()
    assert status.model_loaded is False
    assert status.state == "idle"
    assert engine.get_memory_usage().model_bytes == 0


def test_argos_translation_error_becomes_engine_error(monkeypatch):
    install_fake_argos(monkeypatch, translation=FakeArgosTranslation(fail=True))
    engine = ArgosEngine(probe_ttl=0)
    assert engine.is_available() is True
    with pytest.raises(EngineError, match="Argos Translate failed"):
        engine.translate("Hello.")
    assert engine.call_count == 0
    assert "Argos Translate failed" in engine.last_error


def test_argos_initialize_unavailable(monkeypatch):
    install_fake_argos(monkeypatch, languages=("en",))
    engine = ArgosEngine(probe_ttl=0)
    with pytest.raises(EngineUnavailableError):
        engine.initialize()
    assert engine.initialized is False


# ---------------------------------------------------------------------------
# EngineManager
# ---------------------------------------------------------------------------
class StubEngine(TranslationEngine):
    """In-memory engine used to test manager resolution without Flatpak."""

    def __init__(
        self,
        name: str,
        *,
        available: bool = True,
        delay: float = 0.0,
        batch_mismatch: bool = False,
        status_error: str = "",
        model_size: int = 0,
    ) -> None:
        super().__init__()
        self.name = name
        self.display_name = f"{name.title()} engine"
        self.available = available
        self.delay = delay
        self.batch_mismatch = batch_mismatch
        self.status_error = status_error
        self.model_size = model_size
        self.license = "MIT"
        self.backend = "stub"
        self.description = "stub engine"
        self.calls: list[tuple[str, object]] = []
        self.active = 0
        self.max_active = 0
        self.unloaded = 0

    def initialize(self) -> None:
        if not self.available:
            raise EngineUnavailableError(f"{self.name} unavailable")
        self._initialized = True

    def is_available(self) -> bool:
        return self.available

    def translate(self, text, options=None):
        self.calls.append(("translate", text))
        self._track_enter()
        try:
            if self.delay:
                time.sleep(self.delay)
            self._call_count += 1
            return f"[{self.name}] {text}"
        finally:
            self._track_exit()

    def translate_batch(self, segments, options=None):
        self.calls.append(("batch", list(segments)))
        self._track_enter()
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.batch_mismatch:
                return [f"[{self.name}] {segments[0]}"] if segments else []
            self._call_count += 1
            return [f"[{self.name}] {s}" for s in segments]
        finally:
            self._track_exit()

    def _track_enter(self) -> None:
        self.active += 1
        self.max_active = max(self.max_active, self.active)

    def _track_exit(self) -> None:
        self.active -= 1

    def get_status(self) -> EngineStatus:
        return EngineStatus(
            name=self.name,
            display_name=self.display_name,
            available=self.available,
            ready=bool(self.available and self._initialized),
            model_size_bytes=self.model_size,
            license=self.license,
            error="" if self.available else (self.status_error or f"{self.name} unavailable"),
            state="ready" if self.available and self._initialized else (
                "unavailable" if not self.available else "idle"
            ),
        )

    def get_memory_usage(self) -> EngineMemory:
        return EngineMemory(rss_bytes=1, model_bytes=self.model_size)

    def unload(self) -> None:
        self.unloaded += 1
        self._initialized = False


def make_manager(*engines: StubEngine, order=None, settings=None) -> EngineManager:
    return EngineManager(settings=settings, engines=list(engines), engine_order=order)


def test_default_manager_registers_known_engines():
    manager = EngineManager()
    assert manager.engine_order == DEFAULT_ENGINE_ORDER == ("localtranslate", "argos")
    infos = manager.list_engines()
    assert [info.name for info in infos] == ["localtranslate", "argos"]
    assert all(isinstance(info, EngineInfo) for info in infos)
    assert any(info.license for info in infos)
    # custom order: unknown names ignored, unlisted engines appended
    a, b = StubEngine("alpha"), StubEngine("beta")
    manager2 = make_manager(a, b, order=["beta", "nope"])
    assert manager2.engine_order == ("beta", "alpha")


def test_manager_auto_resolution_prefers_first_available():
    lt = StubEngine("localtranslate")
    ar = StubEngine("argos")
    manager = make_manager(lt, ar)
    assert manager.resolve_name("auto") == "localtranslate"
    assert manager.resolve_name("default") == "localtranslate"
    assert manager.resolve_name("any") == "localtranslate"
    assert manager.available_engines() == ["localtranslate", "argos"]
    engine = manager.get_engine("auto")
    assert engine is lt
    assert manager.last_requested == "auto"
    assert manager.last_resolved == "localtranslate"
    assert manager.last_fallback is False
    assert manager.name == "localtranslate"


def test_manager_skips_unavailable_engine_for_auto():
    lt = StubEngine("localtranslate", available=False)
    ar = StubEngine("argos")
    manager = make_manager(lt, ar)
    assert manager.resolve_name("auto") == "argos"
    assert manager.translate("Hello.") == "[argos] Hello."
    assert manager.name == "argos"


def test_manager_explicit_engine_falls_back_to_auto():
    lt = StubEngine("localtranslate")
    ar = StubEngine("argos", available=False)
    manager = make_manager(lt, ar)
    engine = manager.get_engine("argos")
    assert engine is lt
    assert manager.last_requested == "argos"
    assert manager.last_resolved == "localtranslate"
    assert manager.last_fallback is True
    assert manager.resolve_name("argos") == "localtranslate"
    # unknown names behave like auto unless strict
    assert manager.resolve_name("mystery") == "localtranslate"
    engine = manager.get_engine("mystery")
    assert engine is lt and manager.last_fallback is True


def test_manager_strict_resolution_raises():
    lt = StubEngine("localtranslate")
    ar = StubEngine("argos", available=False, status_error="argostranslate is not installed")
    manager = make_manager(lt, ar)
    with pytest.raises(EngineUnavailableError) as excinfo:
        manager.get_engine("argos", strict=True)
    assert "argostranslate is not installed" in str(excinfo.value)
    with pytest.raises(EngineUnavailableError, match="Unknown translation engine"):
        manager.resolve_name("mystery", strict=True)
    assert manager.resolve_name("localtranslate", strict=True) == "localtranslate"


def test_manager_no_engines_available_raises_helpful_error():
    lt = StubEngine("localtranslate", available=False, status_error="flatpak missing")
    ar = StubEngine("argos", available=False, status_error="argostranslate missing")
    manager = make_manager(lt, ar)
    with pytest.raises(EngineUnavailableError) as excinfo:
        manager.resolve_name("auto")
    message = str(excinfo.value)
    assert "No translation engine is available" in message
    assert "localtranslate" in message and "flatpak missing" in message
    assert "argos" in message and "argostranslate missing" in message
    with pytest.raises(EngineUnavailableError):
        manager.translate("Hello.")
    with pytest.raises(EngineUnavailableError):
        manager.translate_batch(["Hello."])


def test_manager_routes_options_and_settings_engine():
    lt = StubEngine("localtranslate")
    ar = StubEngine("argos")
    manager = make_manager(lt, ar)
    assert manager.translate("A", TranslationOptions(engine="argos")) == "[argos] A"
    assert manager.last_resolved == "argos"

    # settings are used when options leave engine at "auto"
    manager2 = make_manager(lt, ar, settings={"translation": {"engine": "argos"}})
    assert manager2.translate("B") == "[argos] B"
    assert manager2.translate("C", TranslationOptions(engine="auto")) == "[argos] C"
    # an explicit options.engine wins over settings
    assert manager2.translate("D", TranslationOptions(engine="localtranslate")) == "[localtranslate] D"

    # support a dotted getter and nested attribute settings objects
    class GetterSettings:
        def get(self, key):
            return "argos" if key == "translation.engine" else None

    manager3 = make_manager(lt, ar, settings=GetterSettings())
    assert manager3.translate("E") == "[argos] E"

    class NestedSettings:
        translation = types.SimpleNamespace(engine="argos")

    manager4 = make_manager(lt, ar, settings=NestedSettings())
    assert manager4.translate("F") == "[argos] F"


def test_manager_batch_length_mismatch_is_rejected():
    lt = StubEngine("localtranslate")
    manager = make_manager(lt)
    lt.batch_mismatch = True
    with pytest.raises(EngineUnavailableError, match="returned 1 results for 2 segments"):
        manager.translate_batch(["One.", "Two."])
    # valid batch passes through and empty input short-circuits
    lt.batch_mismatch = False
    assert manager.translate_batch(["One.", "Two."]) == ["[localtranslate] One.", "[localtranslate] Two."]
    calls_before = len(lt.calls)
    assert manager.translate_batch([]) == []
    assert len(lt.calls) == calls_before


def test_manager_status_selection_and_unload_all():
    lt = StubEngine("localtranslate", available=False, status_error="flatpak missing")
    ar = StubEngine("argos")
    manager = make_manager(lt, ar)
    # No calls yet -> configured/auto resolution (argos is the available one).
    assert manager.status().name == "argos"
    assert manager.status(name="localtranslate").name == "localtranslate"
    assert manager.status(name="localtranslate").available is False
    assert manager.status(name="argos").available is True
    assert manager.get_engine("localtranslate").name == "argos"  # fallback
    assert manager.status().name == "argos"
    unknown = manager.status(name="mystery")
    assert unknown.available is False
    assert "Unknown translation engine" in unknown.error
    # Explicit "auto" ignores the last resolved engine and re-resolves.
    assert manager.status(name="auto").name == "argos"

    manager.unload_all()
    assert lt.unloaded == 1 and ar.unloaded == 1
    assert manager.last_resolved == "" and manager.last_requested == ""
    assert manager.last_fallback is False
    assert manager.name == "argos"
    assert manager.status().name == "argos"


def test_manager_serialises_concurrent_calls():
    engine = StubEngine("localtranslate", delay=0.05)
    manager = make_manager(engine)
    threads = [
        threading.Thread(target=manager.translate, args=(f"text{i}",)) for i in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert engine.max_active == 1
    assert len(engine.calls) == 4
    # Calls pass through the manager's serialisation lock, not one per thread.
    assert manager.name == "localtranslate"


def test_manager_list_engines_survives_broken_status():
    class Broken(StubEngine):
        def get_status(self):
            raise RuntimeError("status exploded")

    broken = Broken("broken")
    good = StubEngine("localtranslate")
    manager = make_manager(broken, good, order=["broken", "localtranslate"])
    infos = manager.list_engines()
    assert [info.name for info in infos] == ["broken", "localtranslate"]
    assert infos[0].available is False
    assert infos[1].available is True


# ---------------------------------------------------------------------------
# Real integration with the installed LocalTranslate Flatpak CLI
# ---------------------------------------------------------------------------
@pytest.fixture()
def real_engine():
    engine = LocalTranslateEngine()
    if not engine.is_available():
        pytest.skip("LocalTranslate Flatpak app (dev.ters.LocalTranslate) is not installed")
    engine.initialize()
    return engine


@pytest.mark.integration
def test_real_translate_representative_samples(real_engine):
    samples = [
        '"Good morning," she said. "Are you ready?"',
        "The ancient dragon guarded the golden sword beneath the mountain.",
        "Enable the cache to reduce repeated model startup cost.",
        "Click [[FEX_0]] to save version 2.4.1 on 2026-06-07.",
        "Click [[FEX_0]] now.",
    ]
    outputs = real_engine.translate_batch(samples)
    assert len(outputs) == len(samples)
    persian = set("ابپتثجچحخدذرزژسشصضطظعغفقکگلمنوهیءآأإئۀ")
    for source, translated in zip(samples, outputs):
        assert translated.strip()
        assert translated != source
        assert any(ch in persian for ch in translated), (source, translated)
    # Numbers and dates survive.  Note: the tiny model may drop a bracket token
    # inside a longer sentence (observed here); exact token preservation is the
    # pipeline's protection/fallback responsibility, not the engine's.  A short
    # sentence keeps ``[[FEX_0]]`` intact, which the mapping test also relies on.
    fourth = outputs[3]
    assert "2.4.1" in fourth and "2026-06-07" in fourth
    assert "[[FEX_0]]" in outputs[4]


@pytest.mark.integration
def test_real_batch_mapping_with_blank_and_multiline_segments(real_engine):
    segments = [
        "Open [[FEX_0]] now.",
        "",
        "   ",
        "Save [[FEX_1]].\nClose [[FEX_2]].",
        "Delete [[FEX_3]].",
    ]
    outputs = real_engine.translate_batch(segments)
    assert len(outputs) == len(segments)
    assert outputs[1] == ""
    assert outputs[2] == "   "
    assert "[[FEX_0]]" in outputs[0]
    assert "[[FEX_1]]" in outputs[3] and "[[FEX_2]]" in outputs[3]
    assert "\n" in outputs[3]
    assert "[[FEX_3]]" in outputs[4]
    # Multi-line translate() keeps blank lines and CRLF endings.
    assert real_engine.translate("Hello.\n\nGoodbye.").count("\n") == 2
    assert "\r\n" in real_engine.translate("Hello.\r\nGoodbye.")


@pytest.mark.integration
def test_real_status_and_memory(real_engine):
    assert real_engine.translate("Hello, world!").strip()
    status = real_engine.get_status()
    assert status.name == "localtranslate"
    assert status.available is True and status.ready is True
    assert status.state == "ready"
    assert status.version
    assert status.model_size_bytes > 15_000_000
    assert status.model_path and Path(status.model_path).is_dir()
    assert "GPL-3.0-only" in status.license and "MPL-2.0" in status.license
    memory = real_engine.get_memory_usage()
    assert memory.rss_bytes > 0
    assert memory.model_bytes == status.model_size_bytes
    assert memory.peak_rss_bytes > 50_000_000  # model + runtime process tree
    assert memory.child_rss_bytes == 0  # nothing resident between calls


@pytest.mark.integration
def test_real_cli_error_for_unknown_language_pair(real_engine):
    # Mutate the pair after probing so the request reaches the real CLI while
    # the (already cached) availability probe still describes en→fa.
    real_engine.target_lang = "xx"
    try:
        with pytest.raises(EngineError) as excinfo:
            real_engine._invoke(["Hello."], TranslationOptions())
    finally:
        real_engine.target_lang = "fa"
    assert "Language pair" in str(excinfo.value)
    assert "not available" in str(excinfo.value)


@pytest.mark.integration
def test_real_missing_model_pair_is_reported_unavailable():
    if not LocalTranslateEngine().is_available():
        pytest.skip("LocalTranslate Flatpak app is not installed")
    engine = LocalTranslateEngine(target_lang="xx")
    # The app is installed but it has no en→xx model directory; the probe must
    # report unavailable instead of claiming the engine is ready.
    status = engine.get_status()
    assert status.available is False
    assert "en→xx" in status.error


@pytest.mark.integration
def test_real_manager_auto_resolves_localtranslate():
    manager = EngineManager()
    if "localtranslate" not in manager.available_engines():
        pytest.skip("LocalTranslate Flatpak app is not installed")
    assert manager.resolve_name("auto") == "localtranslate"
    assert manager.translate("Good morning.").strip()
    assert manager.status().name == "localtranslate"
    assert manager.last_resolved == "localtranslate"
