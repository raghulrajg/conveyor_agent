"""fake_camera.py end to end, over loopback TCP: the test plays the Opta.

The fake camera stands in for the Hikrobot SC3000 when the Opta deploy
sketches are tested without the camera, so what it sends must be the format
the sketches parse: x;y;theta;result;  (',' also accepted, trailing separator
optional; see parseResult() in opta_deploy_tcp_client_mqtt.ino).
No hardware, no network beyond 127.0.0.1.
"""
import os
import re
import socket
import subprocess
import sys
import threading
import time

import pytest

CAMERA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fake_camera.py")
RESULT = re.compile(r"^-?\d+\.\d{3};-?\d+\.\d{3};-?\d+\.\d{3};(OK|NG);$")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Camera:
    """fake_camera.py as a subprocess: console on stdin, log lines collected from stdout."""

    def __init__(self, *args):
        self.proc = subprocess.Popen([sys.executable, "-u", CAMERA, *args], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.lines, self._cv = [], threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            with self._cv:
                self.lines.append(line.rstrip("\n"))
                self._cv.notify_all()

    def wait_for(self, text, timeout=10.0, after=0):
        """Index of the first log line from `after` on that contains `text`."""
        deadline = time.monotonic() + timeout
        with self._cv:
            while True:
                for i in range(after, len(self.lines)):
                    if text in self.lines[i]:
                        return i
                left = deadline - time.monotonic()
                assert left > 0, f"no {text!r} from the fake camera; it printed:\n" + "\n".join(self.lines)
                self._cv.wait(left)

    def command(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def stop(self):
        if self.proc.poll() is None:
            try:
                self.command("quit")
                self.proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait(timeout=5)


@pytest.fixture
def cameras():
    started = []
    yield lambda *args: started.append(Camera(*args)) or started[-1]
    for cam in started:
        cam.stop()


def connect(port, timeout=10.0):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=5.0)
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def receive(conn, expected_len, timeout=5.0):
    """Bytes until `expected_len` have arrived (TCP may split or join messages)."""
    conn.settimeout(timeout)
    data = b""
    while len(data) < expected_len:
        chunk = conn.recv(1024)
        if not chunk:
            break
        data += chunk
    return data.decode("ascii")


def receive_one(conn, timeout=5.0):
    """One message in the default format (4 separators, no terminator)."""
    conn.settimeout(timeout)
    data = b""
    while data.count(b";") < 4:
        chunk = conn.recv(1024)
        assert chunk, f"connection closed after {data!r}"
        data += chunk
    return data.decode("ascii")


def test_server_mode_sends_the_format_the_opta_parses(cameras):
    port = free_port()
    cam = cameras("--mode", "server", "--bind", "127.0.0.1", "--port", str(port))
    with connect(port) as opta:
        cam.wait_for("Opta connected from")
        cam.command("xyz 12.5 30.2 45 OK")
        assert receive(opta, len("12.500;30.200;45.000;OK;")) == "12.500;30.200;45.000;OK;"
        cam.command("ng")
        msg = receive_one(opta)
        assert RESULT.match(msg) and msg.endswith(";NG;"), msg
        cam.command("raw garbage")                      # anything else: the sketch counts it as NG
        assert receive(opta, len("garbage")) == "garbage"
        cam.command("status")
        cam.wait_for("sent=3")


def test_auto_reply_answers_every_trigger(cameras):
    port = free_port()
    cam = cameras("--mode", "server", "--bind", "127.0.0.1", "--port", str(port),
                  "--auto", "--delay", "0", "--ng-rate", "1")
    with connect(port) as opta:
        cam.wait_for("Opta connected from")
        for _ in range(2):
            opta.sendall(b"T")
            msg = receive_one(opta)
            assert RESULT.match(msg) and msg.endswith(";NG;"), msg   # --ng-rate 1: every random result is NG
    assert len([line for line in cam.lines if "(auto reply)" in line]) == 2


def test_separator_trailing_and_terminator_options(cameras):
    port = free_port()
    cam = cameras("--mode", "server", "--bind", "127.0.0.1", "--port", str(port),
                  "--sep", ",", "--no-trailing", "--terminator", "crlf", "--decimals", "1")
    with connect(port) as opta:
        cam.wait_for("Opta connected from")
        cam.command("xyz -1.25 2 3.04 NG")
        assert receive(opta, len("-1.2,2.0,3.0,NG\r\n")) == "-1.2,2.0,3.0,NG\r\n"


def test_client_mode_reconnects_after_the_connection_drops(cameras):
    with socket.socket() as opta_server:                      # the Opta as TCP server (opta_deploy_tcp_server_mqtt)
        opta_server.bind(("127.0.0.1", 0))
        opta_server.listen(2)
        opta_server.settimeout(10.0)
        port = opta_server.getsockname()[1]
        cam = cameras("--mode", "client", "--host", "127.0.0.1", "--port", str(port))
        first, _ = opta_server.accept()
        with first:
            i = cam.wait_for("connected to the Opta")
            cam.command("xyz 1 2 3 OK")
            assert receive(first, len("1.000;2.000;3.000;OK;")) == "1.000;2.000;3.000;OK;"
            cam.command("kick")                               # the camera drops the link...
            first.settimeout(5.0)
            assert first.recv(1024) == b"", "the camera did not close the connection"
        second, _ = opta_server.accept()                       # ...and connects again by itself
        with second:
            cam.wait_for("connected to the Opta", after=i + 1)
            cam.command("xyz 4 5 6 NG")
            assert receive(second, len("4.000;5.000;6.000;NG;")) == "4.000;5.000;6.000;NG;"


def test_nothing_is_sent_without_a_connection_and_quit_exits_cleanly(cameras):
    port = free_port()
    cam = cameras("--mode", "server", "--bind", "127.0.0.1", "--port", str(port))
    cam.wait_for("Fake camera = TCP SERVER")
    cam.command("s")
    cam.wait_for("not connected to the Opta - nothing sent")
    cam.command("quit")
    assert cam.proc.wait(timeout=5) == 0
    cam.wait_for("bye")
