"""The frozen build must never re-launch itself as a "worker".

PyInstaller turns ``sys.executable`` into the app's own exe, so the old probe
code path ran `yxz-backend.exe mesh_worker.py probe ...` -- which started the
*server* again, whose startup probes again.  On 2026-12-14 that produced 73
backend processes and 70 listening ports from one double-click.

These tests pin the guard that stops it.
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WORKTREE, "backend"))

import mesh_isolation  # noqa: E402


class FrozenGuardTests(unittest.TestCase):
    def test_a_frozen_build_reports_unavailable_without_spawning(self):
        with mock.patch.object(mesh_isolation.sys, "frozen", True, create=True), \
                mock.patch.object(mesh_isolation.subprocess, "Popen") as popen:
            info = mesh_isolation._run_worker("probe", "triposr", {}, timeout_s=5, log_dir="")

        popen.assert_not_called()
        self.assertFalse(info["available"])
        self.assertIn("本地推理", info["reason"])

    def test_source_mode_still_spawns_the_worker(self):
        if hasattr(mesh_isolation.sys, "frozen"):
            self.skipTest("running inside a frozen interpreter")

        with mock.patch.object(mesh_isolation.subprocess, "Popen") as popen:
            popen.side_effect = FileNotFoundError("no python here")
            # A missing interpreter raises here; probe_local_mesh() is the layer
            # that turns it into "unavailable" for the page.
            with self.assertRaises(FileNotFoundError):
                mesh_isolation._run_worker("probe", "triposr", {}, timeout_s=5, log_dir="")

        popen.assert_called_once()
        argv = popen.call_args.args[0]
        self.assertIn("mesh_worker.py", argv[1])

    def test_probe_local_mesh_never_raises(self):
        with mock.patch.object(mesh_isolation, "_run_worker", side_effect=OSError("boom")):
            info = mesh_isolation.probe_local_mesh("triposr")
        self.assertFalse(info.get("available", False))

    def test_the_probe_result_is_cached_so_pages_stay_fast(self):
        mesh_isolation._PROBE_CACHE.clear()
        calls = {"n": 0}

        def fake_run(*_args, **_kwargs):
            calls["n"] += 1
            return {"available": False, "reason": "stub"}

        with mock.patch.object(mesh_isolation, "_run_worker", side_effect=fake_run):
            mesh_isolation.probe_local_mesh("triposr")
            mesh_isolation.probe_local_mesh("triposr")

        self.assertEqual(calls["n"], 1)


if __name__ == "__main__":
    unittest.main()
