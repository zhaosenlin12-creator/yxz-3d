"""Packaged-mode behaviour: where data lives, and which port the app binds.

Both are one-line-looking decisions with expensive failure modes:

* data inside the install directory -> an overwrite-install deletes the
  students' projects;
* a fixed port -> the second copy of the app, or any other tool on 8000, makes
  the backend look broken.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_server_module():
    """Import server.py without letting it touch the machine's real data dir.

    ``mkdtemp`` rather than ``TemporaryDirectory``: importing the server opens
    ``logs/backend-crash.log`` for faulthandler and keeps the handle, so an
    auto-cleaning temp dir fails on Windows ("file in use").
    """
    tmp = tempfile.mkdtemp(prefix="cartoon-packaged-")
    env = {
        "CARTOON_ROOT": WORKTREE,
        "CARTOON_DATA_DIR": tmp,
        "CARTOON_FRONTEND_DIR": os.path.join(WORKTREE, "frontend"),
        "YXZ_KEYS_FILE": os.path.join(tmp, "keys.txt"),
    }
    patcher = mock.patch.dict(os.environ, env, clear=False)
    patcher.start()
    sys.path.insert(0, os.path.join(WORKTREE, "backend"))
    import server  # noqa: F401
    patcher.stop()
    return server, tmp


class DataDirTests(unittest.TestCase):
    def test_env_var_wins(self):
        server, tmp = _load_server_module()
        with mock.patch.dict(os.environ, {"CARTOON_DATA_DIR": tmp}, clear=False):
            self.assertEqual(server._resolve_data_dir(), tmp)


    def test_a_read_only_install_falls_back_to_localappdata(self):
        server, tmp = _load_server_module()
        import app_state  # P2：_resolve_data_dir 已搬到 app_state，patch 归属模块
        read_only = os.path.join(tmp, "install")
        os.makedirs(read_only, exist_ok=True)
        local = os.path.join(tmp, "localappdata")

        real_makedirs = os.makedirs

        def fake_makedirs(path, *args, **kwargs):
            if os.path.abspath(path).startswith(os.path.abspath(read_only)):
                raise OSError(13, "denied")
            return real_makedirs(path, *args, **kwargs)

        # Other test modules leave CARTOON_DATA_DIR behind; clear it so this
        # test exercises the fallback instead of the environment shortcut.
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": local, "CARTOON_DATA_DIR": ""}, clear=False), \
                mock.patch.object(app_state, "ROOT", read_only), \
                mock.patch("os.makedirs", side_effect=fake_makedirs):
            resolved = server._resolve_data_dir()

        self.assertEqual(resolved, os.path.join(local, "YXZ", "data"))
        self.assertTrue(os.path.isdir(resolved))


    def test_source_mode_keeps_using_project_data(self):
        server, tmp = _load_server_module()
        import app_state  # P2：_resolve_data_dir 已搬到 app_state，patch 归属模块
        project = os.path.join(tmp, "project")
        os.makedirs(project, exist_ok=True)
        with mock.patch.dict(os.environ, {"CARTOON_DATA_DIR": ""}, clear=False), \
                mock.patch.object(app_state, "ROOT", project):
            self.assertEqual(server._resolve_data_dir(), os.path.join(project, "data"))



class PortTests(unittest.TestCase):
    def test_a_free_port_is_kept(self):
        import socket

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        # The socket is closed again by the context manager before we ask.
        server, tmp = _load_server_module()
        with mock.patch.dict(os.environ, {"YXZ_PORT": str(free)}, clear=False):
            self.assertEqual(server._pick_port(), free)


    def test_a_busy_port_falls_back_to_any_free_one(self):
        import socket

        server, tmp = _load_server_module()
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            taken = busy.getsockname()[1]
            with mock.patch.dict(os.environ, {"YXZ_PORT": str(taken)}, clear=False):
                chosen = server._pick_port()

        self.assertNotEqual(chosen, taken)
        self.assertGreater(chosen, 0)


    def test_zero_asks_the_os(self):
        server, tmp = _load_server_module()
        with mock.patch.dict(os.environ, {"YXZ_PORT": "0"}, clear=False):
            chosen = server._pick_port()
        self.assertGreater(chosen, 1024)


    def test_a_garbage_value_does_not_crash(self):
        server, tmp = _load_server_module()
        with mock.patch.dict(os.environ, {"YXZ_PORT": "not-a-port"}, clear=False):
            # Verify the default port *requested* even when another
            # application on this workstation has already bound port 8000.
            with mock.patch("socket.socket") as socket_factory:
                self.assertEqual(server._pick_port(), 8000)
                socket_factory.return_value.__enter__.return_value.bind.assert_called_once_with(("127.0.0.1", 8000))



if __name__ == "__main__":
    unittest.main()
