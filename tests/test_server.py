import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "server"))

import fear_server  # noqa: E402
import fearstate  # noqa: E402


class StateFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_and_read_roundtrip(self):
        state = fearstate.write_state(self.dir, 5, 12)
        self.assertEqual(fearstate.read_state(self.dir), state)
        self.assertEqual((self.dir / "fear.txt").read_text(), "●●●●●○○○○○○○")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["fear.json", "fear.txt"])

    def test_write_clamps(self):
        self.assertEqual(fearstate.write_state(self.dir, 99, 12)["fear"], 12)
        self.assertEqual(fearstate.write_state(self.dir, -3, 12)["fear"], 0)
        self.assertEqual(fearstate.write_state(self.dir, 5, 0)["max"], 1)
        self.assertEqual(fearstate.write_state(self.dir, 5, 0)["fear"], 1)
        self.assertEqual(fearstate.write_state(self.dir, 40, 99)["max"], fearstate.MAX_LIMIT)

    def test_missing_and_corrupt(self):
        self.assertIsNone(fearstate.read_state(self.dir))
        for content in ["", "{", "[]", "null", '{"fear": "3"}', '{"fear": true}', "\xff"]:
            (self.dir / "fear.json").write_text(content)
            self.assertIsNone(fearstate.read_state(self.dir), content)

    def test_normalize(self):
        n = fearstate.normalize
        self.assertEqual(n({"fear": 20, "max": 6, "updated": 1}),
                         {"fear": 6, "max": 6, "updated": 1, "countdowns": [],
                          "shortRests": 2, "longRestAt": 0, "date": {"day": 1, "month": 1}})
        self.assertEqual(n({"fear": 3}), {"fear": 3, "max": 12, "updated": 0, "countdowns": [],
                                          "shortRests": 2, "longRestAt": 0, "date": {"day": 1, "month": 1}})
        self.assertEqual(n({"fear": 3, "max": "x", "updated": 1.5})["max"], 12)
        self.assertEqual(n({"fear": -1, "max": 12})["fear"], 0)

    def test_countdowns_roundtrip_and_fear_writes_preserve_them(self):
        cds = [{"id": "a1", "name": "Ritual", "start": 6, "value": 4, "kind": "consequence"},
               {"id": "b2", "name": "Way out", "start": 8, "value": 8, "kind": "progress"}]
        fearstate.write_state(self.dir, 3, 12, cds)
        self.assertEqual(fearstate.read_state(self.dir)["countdowns"], cds)
        self.assertEqual(fearstate.write_state(self.dir, 9, 12)["countdowns"], [])

    def test_normalize_countdowns(self):
        nc = fearstate.normalize_countdowns
        self.assertEqual(nc(None), [])
        self.assertEqual(nc("nope"), [])
        self.assertEqual(nc([{"id": "x", "name": "  Doom  ", "start": 99, "value": -4, "kind": "weird"}]),
                         [{"id": "x", "name": "Doom", "start": 30, "value": 0, "kind": "consequence"}])
        # value defaults to start, is clamped to it, names are truncated
        self.assertEqual(nc([{"id": "x", "start": 4}])[0]["value"], 4)
        self.assertEqual(nc([{"id": "x", "start": 4, "value": 9}])[0]["value"], 4)
        self.assertEqual(len(nc([{"id": "x", "name": "n" * 50, "start": 4}])[0]["name"]), 32)
        self.assertEqual(nc([{"id": "x", "name": 5, "start": 4}])[0]["name"], "")
        # invalid entries dropped: bad id, duplicate id, missing/bool start, non-dict
        bad = [{"id": "", "start": 3}, {"id": "a b", "start": 3}, {"id": "x" * 17, "start": 3},
               {"id": 7, "start": 3}, {"id": "ok", "start": True}, {"id": "ok"}, "str",
               {"id": "ok", "start": 0}]
        self.assertEqual(nc(bad), [{"id": "ok", "name": "", "start": 1, "value": 1, "kind": "consequence"}])
        self.assertEqual([c["id"] for c in nc([{"id": "d", "start": 2}, {"id": "d", "start": 3}])], ["d"])
        # at most three, in order
        many = [{"id": f"c{i}", "start": 5} for i in range(5)]
        self.assertEqual([c["id"] for c in nc(many)], ["c0", "c1", "c2"])

    def test_normalize_rests(self):
        n = fearstate.normalize
        self.assertEqual(n({"fear": 1, "shortRests": 1, "longRestAt": 5})["shortRests"], 1)
        self.assertEqual(n({"fear": 1, "shortRests": 1, "longRestAt": 5})["longRestAt"], 5)
        self.assertEqual(n({"fear": 1, "shortRests": 9})["shortRests"], 2)
        self.assertEqual(n({"fear": 1, "shortRests": -1})["shortRests"], 0)
        for bad in ["1", True, 1.5, None]:
            self.assertEqual(n({"fear": 1, "shortRests": bad, "longRestAt": bad})["shortRests"], 2, bad)
            self.assertEqual(n({"fear": 1, "shortRests": bad, "longRestAt": bad})["longRestAt"], 0, bad)
        self.assertEqual(n({"fear": 1, "longRestAt": -7})["longRestAt"], 0)

    def test_rests_roundtrip(self):
        state = fearstate.write_state(self.dir, 3, 12, (), 0, 1234)
        self.assertEqual((state["shortRests"], state["longRestAt"]), (0, 1234))
        self.assertEqual(fearstate.read_state(self.dir), state)
        self.assertEqual(fearstate.write_state(self.dir, 3, 12, (), 7)["shortRests"], 2)
        # Without them, writes fall back to a fresh set of short rests.
        self.assertEqual(fearstate.write_state(self.dir, 3, 12)["shortRests"], 2)

    def test_normalize_date(self):
        nd = fearstate.normalize_date
        first = {"day": 1, "month": 1}
        self.assertEqual(nd({"day": 30, "month": 12}), {"day": 30, "month": 12})
        self.assertEqual(nd({"day": 31, "month": 2}), {"day": 30, "month": 2})
        self.assertEqual(nd({"day": 17, "month": 13}), {"day": 5, "month": 13})
        self.assertEqual(nd({"day": 0, "month": 99}), {"day": 1, "month": 13})
        for bad in [None, "x", [], {}, {"day": "3", "month": True}, {"day": 1.5, "month": None}]:
            self.assertEqual(nd(bad), first, bad)

    def test_date_roundtrip(self):
        state = fearstate.write_state(self.dir, 3, 12, date={"day": 15, "month": 5})
        self.assertEqual(state["date"], {"day": 15, "month": 5})
        self.assertEqual(fearstate.read_state(self.dir), state)

    def test_months_are_the_same_everywhere(self):
        self.assertEqual(len(fearstate.MONTHS), 13)
        for path in ["extension/fear-tracker@local/state.js", "overlay/date.html", "overlay/table.html"]:
            text = (REPO / path).read_text(encoding="utf-8")
            block = re.search(r"const MONTHS = \[(.*?)\]", text, re.S)[1]
            self.assertEqual(tuple(re.findall(r"'(\w+)'", block)), fearstate.MONTHS, path)

    def test_old_files_without_countdowns(self):
        (self.dir / "fear.json").write_text('{"fear": 2, "max": 12, "updated": 1}')
        self.assertEqual(fearstate.read_state(self.dir)["countdowns"], [])

    def test_concurrent_reads_never_see_partial_file(self):
        stop = threading.Event()
        errors = []

        def reader():
            while not stop.is_set():
                try:
                    raw = (self.dir / "fear.json").read_text()
                except FileNotFoundError:
                    continue
                try:
                    json.loads(raw)
                except ValueError:
                    errors.append(raw)

        fearstate.write_state(self.dir, 0, 12)
        threads = [threading.Thread(target=reader) for _ in range(3)]
        for t in threads:
            t.start()
        for i in range(300):
            fearstate.write_state(self.dir, i % 13, 12)
        stop.set()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.server = fear_server.make_server(0, cls.dir)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, path, method="GET", host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host} if host else {}
        conn.request(method, path, headers=headers)
        res = conn.getresponse()
        body = res.read()
        conn.close()
        return res, body

    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_state_default_when_missing(self):
        (self.dir / "fear.json").unlink(missing_ok=True)
        res, body = self.request("/state")
        self.assertEqual(res.status, 200)
        self.assertEqual(res.getheader("Content-Type"), "application/json")
        self.assertEqual(json.loads(body), {"fear": 0, "max": 12, "updated": 0, "countdowns": [],
                                            "shortRests": 2, "longRestAt": 0, "date": {"day": 1, "month": 1}})

    def test_state_reads_fresh_each_time(self):
        fearstate.write_state(self.dir, 4, 12)
        self.assertEqual(json.loads(self.request("/state")[1])["fear"], 4)
        fearstate.write_state(self.dir, 9, 10)
        state = json.loads(self.request("/state")[1])
        self.assertEqual((state["fear"], state["max"]), (9, 10))

    def test_state_corrupt_and_out_of_range(self):
        (self.dir / "fear.json").write_text("{not json")
        self.assertEqual(json.loads(self.request("/state")[1])["fear"], 0)
        (self.dir / "fear.json").write_text('{"fear": 50, "max": 8, "updated": 7}')
        self.assertEqual(json.loads(self.request("/state")[1]),
                         {"fear": 8, "max": 8, "updated": 7, "countdowns": [],
                          "shortRests": 2, "longRestAt": 0, "date": {"day": 1, "month": 1}})

    def test_state_includes_normalized_countdowns(self):
        (self.dir / "fear.json").write_text(json.dumps({"fear": 1, "max": 12, "updated": 7, "countdowns": [
            {"id": "a", "name": "<b>Doom</b>", "start": 4, "value": 9, "kind": "progress"}, {"id": "a", "start": 2}]}))
        self.assertEqual(json.loads(self.request("/state")[1])["countdowns"],
                         [{"id": "a", "name": "<b>Doom</b>", "start": 4, "value": 4, "kind": "progress"}])

    def test_no_store_everywhere(self):
        for path in ["/state", "/overlay.html", "/missing", "/"]:
            res, _ = self.request(path)
            self.assertEqual(res.getheader("Cache-Control"), "no-store", path)

    def test_overlay_and_root_redirect(self):
        res, body = self.request("/overlay.html")
        self.assertEqual(res.status, 200)
        self.assertIn(b"<title>Fear</title>", body)
        res, _ = self.request("/")
        self.assertEqual((res.status, res.getheader("Location")), (302, "/overlay.html"))
        res, body = self.request("/overlay.html?theme=frost&size=lg")
        self.assertEqual(res.status, 200)
        res, body = self.request("/countdowns.html?layout=row")
        self.assertEqual(res.status, 200)
        self.assertIn(b"<title>Countdowns</title>", body)
        res, body = self.request("/rests.html?size=lg")
        self.assertEqual(res.status, 200)
        self.assertIn(b"<title>Rests</title>", body)
        res, body = self.request("/date.html?size=lg")
        self.assertEqual(res.status, 200)
        self.assertIn(b"<title>Date</title>", body)

    def test_head(self):
        res, body = self.request("/state", method="HEAD")
        self.assertEqual((res.status, body), (200, b""))

    def test_path_traversal(self):
        for path in ["/../server/fear_server.py", "/..%2fserver/fear_server.py",
                     "/%2e%2e/%2e%2e/etc/passwd", "//etc/passwd", "/../../../../etc/passwd"]:
            res, body = self.request(path)
            self.assertEqual(res.status, 404, path)
            self.assertNotIn(b"root:", body)

    def test_symlink_escape(self):
        link = REPO / "overlay" / "escape-test-link"
        try:
            link.symlink_to("/etc")
            res, _ = self.request("/escape-test-link/hostname")
            self.assertEqual(res.status, 404)
        finally:
            link.unlink(missing_ok=True)

    def test_no_directory_listing(self):
        res, _ = self.request("/overlay/")
        self.assertEqual(res.status, 404)

    def test_foreign_host_rejected(self):
        res, _ = self.request("/state", host="evil.example:8765")
        self.assertEqual(res.status, 403)
        res, _ = self.request("/state", host=f"localhost:{self.port}")
        self.assertEqual(res.status, 200)

    def test_post_not_allowed(self):
        res, _ = self.request("/state", method="POST")
        self.assertEqual(res.status, 501)


class TableConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_and_roundtrip(self):
        self.assertEqual(fearstate.read_table_config(self.dir), {"enabled": False, "port": 8766})
        fearstate.write_table_config(self.dir, True, 9100)
        self.assertEqual(fearstate.read_table_config(self.dir), {"enabled": True, "port": 9100})

    def test_bad_values(self):
        n = fearstate.normalize_table_config
        self.assertEqual(n(None), {"enabled": False, "port": 8766})
        self.assertEqual(n({"enabled": 1, "port": 80}), {"enabled": False, "port": 8766})
        self.assertEqual(n({"enabled": True, "port": True}), {"enabled": True, "port": 8766})
        (self.dir / "table.json").write_text("{oops")
        self.assertFalse(fearstate.read_table_config(self.dir)["enabled"])


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TableViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.port = free_port()
        self.switch = fear_server.TableSwitch(self.dir, host="127.0.0.1")

    def tearDown(self):
        self.switch.stop()
        self.tmp.cleanup()

    def request(self, path, host="192.168.1.20", port=None):
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=5)
        conn.request("GET", path, headers={"Host": f"{host}:{self.port}"})
        res = conn.getresponse()
        body = res.read()
        conn.close()
        return res, body

    def test_follows_config(self):
        self.switch.sync()
        self.assertIsNone(self.switch.server)
        fearstate.write_table_config(self.dir, True, self.port)
        self.switch.sync()
        self.assertEqual(self.request("/table.html")[0].status, 200)
        fearstate.write_table_config(self.dir, False, self.port)
        self.switch.sync()
        self.assertIsNone(self.switch.server)
        with self.assertRaises(OSError):
            self.request("/table.html")

    def test_port_change_moves_listener(self):
        fearstate.write_table_config(self.dir, True, self.port)
        self.switch.sync()
        other = free_port()
        fearstate.write_table_config(self.dir, True, other)
        self.switch.sync()
        self.assertEqual(self.switch.port, other)
        self.assertEqual(self.request("/state", port=other)[0].status, 200)

    def test_watcher_thread(self):
        with mock_poll(0.05):
            self.switch.start()
            fearstate.write_table_config(self.dir, True, self.port)
            deadline = time.monotonic() + 3
            while self.switch.port != self.port and time.monotonic() < deadline:
                time.sleep(0.02)
        self.assertEqual(self.switch.port, self.port)

    def test_only_table_and_state(self):
        fearstate.write_table_config(self.dir, True, self.port)
        fearstate.write_state(self.dir, 3, 12)
        self.switch.sync()
        res, body = self.request("/table.html")
        self.assertIn(b"<title>Fear Tracker</title>", body)
        self.assertEqual(json.loads(self.request("/state")[1])["fear"], 3)
        res, _ = self.request("/")
        self.assertEqual((res.status, res.getheader("Location")), (302, "/table.html"))
        res, _ = self.request("/?theme=frost")
        self.assertEqual(res.getheader("Location"), "/table.html?theme=frost")
        for path in ["/overlay.html", "/countdowns.html", "/rests.html", "/date.html",
                     "/../server/fear_server.py", "/x"]:
            self.assertEqual(self.request(path)[0].status, 404, path)

    def test_hosts(self):
        import socket
        fearstate.write_table_config(self.dir, True, self.port)
        self.switch.sync()
        name = socket.gethostname()
        for host in ["192.168.1.20", "10.0.0.5", "localhost", name, f"{name}.local", "[fe80::1]"]:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", "/state", headers={"Host": host})
            self.assertEqual(conn.getresponse().status, 200, host)
            conn.close()
        self.assertEqual(self.request("/state", host="evil.example")[0].status, 403)

    def test_bind_failure_is_not_fatal(self):
        import socket
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", self.port))
            blocker.listen()
            fearstate.write_table_config(self.dir, True, self.port)
            self.switch.sync()
            self.assertIsNone(self.switch.server)


class mock_poll:
    def __init__(self, seconds):
        self.seconds = seconds

    def __enter__(self):
        self.old = fear_server.TABLE_POLL_S
        fear_server.TABLE_POLL_S = self.seconds

    def __exit__(self, *exc):
        fear_server.TABLE_POLL_S = self.old


class SetFearCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "state"

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(REPO / "scripts" / "set_fear.py"), "--state-dir", str(self.dir), *args],
            capture_output=True, text=True, check=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        ).stdout

    def state(self):
        return fearstate.read_state(self.dir)

    def test_absolute_relative_and_max(self):
        self.run_cli("--init")
        self.assertEqual(self.state()["fear"], 0)
        self.run_cli("5")
        self.run_cli("+3")
        self.assertEqual(self.state()["fear"], 8)
        self.run_cli("-2")
        self.assertEqual(self.state()["fear"], 6)
        self.run_cli("+20")
        self.assertEqual(self.state()["fear"], 12)
        self.run_cli("--max", "8")
        self.assertEqual((self.state()["fear"], self.state()["max"]), (8, 8))
        out = self.run_cli()
        self.assertIn("Fear 8/8", out)

    def test_countdown_commands(self):
        self.run_cli("--init")
        self.run_cli("--add-countdown", "Ritual completes", "6")
        self.run_cli("--add-countdown", "Way out", "4", "--progress")
        cds = self.state()["countdowns"]
        self.assertEqual([(c["name"], c["start"], c["value"], c["kind"]) for c in cds],
                         [("Ritual completes", 6, 6, "consequence"), ("Way out", 4, 4, "progress")])
        self.run_cli("--tick", "1")
        self.run_cli("--tick", "1", "--by", "-2")
        self.run_cli("--tick", "2", "--by", "5")
        cds = self.state()["countdowns"]
        self.assertEqual([c["value"] for c in cds], [3, 4])
        self.run_cli("7")  # changing Fear keeps countdowns
        self.assertEqual(len(self.state()["countdowns"]), 2)
        out = self.run_cli()
        self.assertIn("Ritual completes", out)
        self.run_cli("--remove-countdown", "1")
        self.assertEqual([c["name"] for c in self.state()["countdowns"]], ["Way out"])
        self.run_cli("--add-countdown", "A", "2")
        self.run_cli("--add-countdown", "B", "2")
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_cli("--add-countdown", "C", "2")
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_cli("--tick", "9")
        self.run_cli("--clear-countdowns")
        self.assertEqual(self.state()["countdowns"], [])

    def test_rest_commands(self):
        self.run_cli("--init")
        self.assertEqual(self.state()["shortRests"], 2)
        self.run_cli("--short-rest")
        self.run_cli("5")  # other changes keep the rests
        self.assertEqual(self.state()["shortRests"], 1)
        self.run_cli("--short-rest")
        self.assertEqual(self.state()["shortRests"], 0)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_cli("--short-rest")
        self.assertIn("Short rests left 0/2", self.run_cli())
        before = time.time() * 1000
        self.run_cli("--long-rest")
        state = self.state()
        self.assertEqual(state["shortRests"], 2)
        self.assertGreaterEqual(state["longRestAt"], before - 1)
        self.run_cli("--short-rests", "1")
        self.assertEqual(self.state()["shortRests"], 1)
        self.assertEqual(self.state()["longRestAt"], state["longRestAt"])
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_cli("--short-rests", "3")

    def test_date_command(self):
        self.run_cli("--date", "15", "boron")
        self.assertEqual(self.state()["date"], {"day": 15, "month": 5})
        self.assertIn("Date 15. Boron", self.run_cli("5"))  # other changes keep the date
        self.run_cli("--date", "5", "13")
        self.assertEqual(self.state()["date"], {"day": 5, "month": 13})
        for bad in [("6", "Namenloser"), ("31", "1"), ("0", "1"), ("1", "14"), ("1", "May")]:
            with self.assertRaises(subprocess.CalledProcessError):
                self.run_cli("--date", *bad)
        self.assertEqual(self.state()["date"], {"day": 5, "month": 13})

    def test_table_switch(self):
        self.run_cli("--table", "on", "--table-port", "9100")
        self.assertEqual(fearstate.read_table_config(self.dir), {"enabled": True, "port": 9100})
        self.run_cli("--table", "off")
        self.assertEqual(fearstate.read_table_config(self.dir), {"enabled": False, "port": 9100})

    def test_init_does_not_overwrite(self):
        self.run_cli("7")
        self.run_cli("--init")
        self.assertEqual(self.state()["fear"], 7)


if __name__ == "__main__":
    unittest.main()
