"""Drive the built CLI and foreground daemon in a short, private CLIT_HOME."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

import pytest

from loopback import LoopbackDC

BINARY = Path(os.environ.get("CLIT_BIN", "bin/clit")).resolve()


class CLI:
    def __init__(self, home):
        self.home = home
        self.profile = home / "e2e"
        self.sock = self.profile / "clit.sock"
        self.env = dict(os.environ, HOME=str(home), CLIT_HOME=str(home), CLIT_PROFILE="e2e", TGSTAT_TOKEN="")

    def __call__(self, *args, error=None):
        proc = subprocess.run([BINARY, *args], env=self.env, capture_output=True, timeout=15)
        assert proc.returncode == (1 if error else 0), (proc.stdout, proc.stderr)
        result = json.loads(proc.stdout)
        assert result["ok"] is (error is None)
        if error:
            assert error in result["error"]
        return result

    def request(self, *chunks):
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(10)
            conn.connect(str(self.sock))
            for chunk in chunks:
                conn.sendall(chunk)
            with conn.makefile("rb") as stream:
                return json.loads(stream.readline())


@pytest.fixture
def cli():
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="clit-") as home:
        yield CLI(Path(home))


@pytest.fixture
def daemon(cli):
    # Only the upstream peer is simulated. Both clit processes run unmodified.
    with socket.create_server(("127.0.0.1", 0)) as server, ThreadPoolExecutor(1) as pool:
        server.settimeout(5)
        dc = LoopbackDC(cli.profile, server.getsockname())
        worker = pool.submit(dc.serve, server)
        with subprocess.Popen([BINARY, "daemon", "run"], env=cli.env) as proc:
            try:
                deadline = time.monotonic() + 5
                while not cli.sock.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert cli("status")["running"]
                yield dc
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                worker.result(timeout=5)
