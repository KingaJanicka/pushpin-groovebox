"""cpu_speed: Pushpin keeps the Pi's cores at full speed (the "performance" governor)."""

import logging
import subprocess
from unittest.mock import patch

import cpu_speed


def policy(tmp_path, n, governor="ondemand", available="ondemand userspace powersave performance schedutil"):
    d = tmp_path / f"policy{n}"
    d.mkdir()
    (d / "scaling_governor").write_text(governor + "\n")
    (d / "scaling_available_governors").write_text(available + "\n")
    return d


def fake_sudo(command, input, **kwargs):
    """sudo -n tee <file>: writes what it's given, as root would."""
    assert command[:3] == ["sudo", "-n", "tee"]
    with open(command[3], "w") as f:
        f.write(input + "\n")
    return subprocess.CompletedProcess(command, 0, input, "")


def test_every_policy_goes_to_performance(tmp_path):
    dirs = [policy(tmp_path, 0), policy(tmp_path, 4)]
    with patch("cpu_speed.subprocess.run", side_effect=fake_sudo) as run:
        assert cpu_speed.hold_full_speed(str(tmp_path / "policy*"))
    assert run.call_count == 2
    assert [(d / "scaling_governor").read_text().strip() for d in dirs] == ["performance"] * 2


def test_nothing_is_run_when_it_already_is(tmp_path):
    policy(tmp_path, 0, governor="performance")
    with patch("cpu_speed.subprocess.run") as run:
        assert cpu_speed.hold_full_speed(str(tmp_path / "policy*"))
    run.assert_not_called()


def test_without_cpufreq_nothing_happens(tmp_path):
    with patch("cpu_speed.subprocess.run") as run:
        assert not cpu_speed.hold_full_speed(str(tmp_path / "policy*"))
    run.assert_not_called()


def test_a_refused_sudo_leaves_it_and_says_so(tmp_path, caplog):
    caplog.set_level(logging.WARNING)       # (push2_python sets the root logger to ERROR)
    d = policy(tmp_path, 0)
    refused = subprocess.CompletedProcess([], 1, "", "sudo: a password is required")
    with patch("cpu_speed.subprocess.run", return_value=refused):
        assert not cpu_speed.hold_full_speed(str(tmp_path / "policy*"))
    assert (d / "scaling_governor").read_text().strip() == "ondemand"
    assert "a password is required" in caplog.text


def test_a_policy_without_performance_is_left_alone(tmp_path, caplog):
    caplog.set_level(logging.WARNING)       # (push2_python sets the root logger to ERROR)
    policy(tmp_path, 0, available="ondemand powersave")
    with patch("cpu_speed.subprocess.run") as run:
        assert not cpu_speed.hold_full_speed(str(tmp_path / "policy*"))
    run.assert_not_called()
    assert "stays as it is" in caplog.text


def test_sudo_missing_is_not_an_error(tmp_path):
    policy(tmp_path, 0)
    with patch("cpu_speed.subprocess.run", side_effect=FileNotFoundError("sudo")):
        assert not cpu_speed.hold_full_speed(str(tmp_path / "policy*"))
