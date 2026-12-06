"""Tests for the external Flips wrapper with a faked executable (issue #15)."""
import subprocess

import pytest

from glyphwerk.porter import bps


def _fake_flips(tmp_path):
    fake = tmp_path / "flips"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    return fake


def test_find_flips_rejects_missing_explicit_path(tmp_path):
    with pytest.raises(FileNotFoundError, match="not found"):
        bps.find_flips(tmp_path / "missing")


def test_find_flips_accepts_existing_explicit_path(tmp_path):
    fake = _fake_flips(tmp_path)
    assert bps.find_flips(fake) == fake


def test_find_flips_without_path_mentions_builtin_encoder(monkeypatch):
    monkeypatch.setattr(bps.shutil, "which", lambda _name: None)
    with pytest.raises(FileNotFoundError, match="built-in pure-Python"):
        bps.find_flips()


def test_create_bps_invokes_expected_arguments(tmp_path, monkeypatch):
    fake = _fake_flips(tmp_path)
    calls = []
    monkeypatch.setattr(bps.subprocess, "run", lambda argv, check: calls.append((argv, check)))

    base = tmp_path / "base.gba"
    patched = tmp_path / "patched.gba"
    out = tmp_path / "nested" / "deeper" / "patch.bps"
    result = bps.create_bps(base, patched, out, flips_bin=fake)

    assert result == out
    assert calls == [([str(fake), "--create", "--bps", str(base), str(patched), str(out)], True)]
    assert out.parent.is_dir()


def test_apply_bps_invokes_expected_arguments(tmp_path, monkeypatch):
    fake = _fake_flips(tmp_path)
    calls = []
    monkeypatch.setattr(bps.subprocess, "run", lambda argv, check: calls.append((argv, check)))

    base = tmp_path / "base.gba"
    patch = tmp_path / "patch.bps"
    out = tmp_path / "out" / "patched.gba"
    result = bps.apply_bps(base, patch, out, flips_bin=fake)

    assert result == out
    assert calls == [([str(fake), "--apply", str(patch), str(base), str(out)], True)]
    assert out.parent.is_dir()


def test_nonzero_exit_propagates(tmp_path, monkeypatch):
    fake = _fake_flips(tmp_path)

    def fail(argv, check):
        raise subprocess.CalledProcessError(2, argv)

    monkeypatch.setattr(bps.subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        bps.create_bps(tmp_path / "base.gba", tmp_path / "patched.gba", tmp_path / "out.bps", flips_bin=fake)
