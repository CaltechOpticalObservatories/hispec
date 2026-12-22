"""The trunkfiberbox daemon's keywords and write guard, against a fake MQTT client."""
# The daemon is loaded from its script at run time, so pylint cannot see its members
# pylint: disable=no-member

import json
import types
from pathlib import Path

import pytest
from libby.keyword_registry import KeywordRegistry
# Shares the board's captured replies with the driver tests in this folder
from test_tib import (ATTEN_2330K, DEVICE, STATUS,  # pylint: disable=import-error,unused-import
                      fixture_fake)

from hispec.driver.fib import TrunkInterfaceBox

DAEMON = Path(__file__).resolve().parents[3] / "daemons" / "hsfibers" / "trunkfiberbox"


def _load_daemon():
    """The daemon script as a module, without writing bytecode beside it."""
    module = types.ModuleType("trunkfiberbox")
    module.__file__ = str(DAEMON)
    exec(compile(DAEMON.read_text(encoding="utf-8"), str(DAEMON), "exec"),  # pylint: disable=exec-used
         module.__dict__)
    return module


trunkfiberbox = _load_daemon()


class StubLibby:  # pylint: disable=too-few-public-methods
    """Collects the keywords the daemon registers, in place of a Libby peer."""

    def __init__(self):
        self.keyword_registry = KeywordRegistry()
        self.registered = []

    def register_keywords(self, keywords):
        """Record keywords registered after startup."""
        self.registered.extend(keywords)


def start_daemon(fake, **hardware):
    """Start the daemon on the fake client and return it with its keywords by name."""
    daemon = trunkfiberbox.TrunkFiberBoxDaemon()
    daemon.libby = StubLibby()
    daemon._config = {"hardware": {"device": DEVICE, "broker": "broker.example",  # pylint: disable=protected-access
                                   **hardware}}
    daemon.tib = TrunkInterfaceBox(timeout_s=0.05, client_factory=lambda: fake, log=False)
    daemon.on_start()
    daemon._reconnect_thread.join(1)  # pylint: disable=protected-access
    keywords = daemon.libby.registered + daemon.libby.keyword_registry.drain()
    return daemon, {keyword.name: keyword for keyword in keywords}


@pytest.fixture(name="keywords")
def fixture_keywords(fake):
    """Return the keywords of a daemon with writes disabled, as deployed."""
    daemon, keywords = start_daemon(fake)
    yield keywords
    daemon.on_stop()


@pytest.fixture(name="writable")
def fixture_writable(fake):
    """Return the keywords of a daemon with writes enabled."""
    daemon, keywords = start_daemon(fake, allow_writes=True)
    yield keywords
    daemon.on_stop()


def show(keywords, name):
    """Return a keyword's value, failing the test if the show failed."""
    reply = keywords[name].handle({})
    assert reply["ok"], reply
    return reply["value"]


SETS = [
    ("switch_yj_ao_fei", "A", "mems/yj_ao_fei", {"state": "A"}),
    ("route_yj_pd", "yj_sm", "mems/route", {"input": "yj_sm", "output": "yj_pd"}),
    ("monitor_fluxb", "MM", "mems/route", {"input": "yj_mm", "output": "yj_pd"}),
    ("foreaft_feedb_fore", 0.4, "mems/yj_forward_retro",
     {"state": "A", "duty_cycle": 0.4, "off_in_s": 14400}),
    ("foreaft_feedb_fore", 1.0, "mems/yj_forward_retro", {"state": "A"}),
    ("foreaft_feedb_aft", 0.3, "mems/yj_forward_retro",
     {"state": "A", "duty_cycle": 0.7, "off_in_s": 14400}),
    ("retrofeedb", True, "mems/yj_forward_retro", {"state": "B"}),
    ("photodiode_b", "override_on", "pd/settings/yj", {"power": "override_on"}),
    ("laserbank", "override_off", "laser/bankpower", {"mode": "override_off"}),
    ("laser_1028y_level", 0.5, "laser", {"name": "1028y", "value": 0.5, "off_in_s": 60}),
    ("atten_1028y", 30.0, "atten/1028y", {"value_db": 30.0}),
]


def test_reads_board_state(keywords):
    """Read status, channel and laser keywords from the board's replies"""
    assert show(keywords, "status") == "ok"
    assert show(keywords, "allow_writes") is False
    assert show(keywords, "laserbank") == "auto"
    assert show(keywords, "monitor_fluxb") == "SM"
    assert show(keywords, "foreaft_feedr_fore") == pytest.approx(0.4)
    assert show(keywords, "laser_1028y_state") == "stopped"
    assert show(keywords, "laser_1028y_level") == 0.0
    assert show(keywords, "atten_1028y") == pytest.approx(156.255)


def test_status_reports_problems(fake, keywords):
    """Report the firmware's errors and any laser neither stopped nor running"""
    fake.replies["status"] = dict(STATUS, errors=["relay expander offline"],
                                  lasers={"1028y": "unexpected stop"})
    assert show(keywords, "status") == "relay expander offline; laser 1028y unexpected stop"


@pytest.mark.parametrize("name, value", [(name, value) for name, value, _key, _payload in SETS])
def test_sets_refused_with_writes_disabled(fake, keywords, name, value):
    """Refuse every set before anything reaches the board"""
    published = len(fake.published)
    reply = keywords[name].handle({"value": value})
    assert not reply["ok"]
    assert "allow_writes" in reply["error"]
    assert len(fake.published) == published


@pytest.mark.parametrize("case", SETS, ids=[f"{name}={value}" for name, value, _k, _p in SETS])
def test_sets_send_one_command(fake, writable, case):
    """Send each set as one documented command when writes are enabled"""
    name, value, key, payload = case
    fake.replies["atten/1028y"] = ATTEN_2330K
    published = len(fake.published)
    reply = writable[name].handle({"value": value})
    assert reply["ok"], reply
    request = fake.published[published]
    assert request.topic == f"cmd/{DEVICE}/req/{key}"
    assert json.loads(request.payload) == payload


@pytest.mark.parametrize("name, value", [
    ("switch_yj_ao_fei", "C"), ("route_yj_pd", "yj_1430"), ("monitor_fluxb", "XX"),
    ("photodiode_b", "on"), ("laserbank", "on"), ("foreaft_feedb_fore", 1.2),
    ("laser_1028y_level", 1.5), ("atten_1028y", -1.0),
])
def test_invalid_sets_rejected(fake, writable, name, value):
    """Reject values outside the keyword's choices or range before publishing"""
    published = len(fake.published)
    assert not writable[name].handle({"value": value})["ok"]
    assert len(fake.published) == published


def test_laser_stop_allowed_with_writes_disabled(fake, keywords):
    """Stop one laser even with writes disabled"""
    assert keywords["laser_1028y_stop"].handle({"value": True})["ok"]
    assert json.loads(fake.published[-1].payload) == {"name": "1028y", "stop": True}


def test_laserstop_stops_measurements_and_every_laser(fake, keywords):
    """Stop the active measurement and every laser, with writes disabled"""
    fake.replies["status"] = dict(STATUS, activity=["measure_throughput yj: autolevel (1028y)"])
    published = len(fake.published)
    assert keywords["laserstop"].handle({"value": True})["ok"]
    commands = [(request.topic.removeprefix(f"cmd/{DEVICE}/req/"),
                 json.loads(request.payload) if request.payload else None)
                for request in fake.published[published:]]
    assert commands == [("status", None), ("measure_throughput", {"stop": "yj"}),
                        ("laser", {"name": "1028y", "stop": True}),
                        ("laser", {"name": "1270j", "stop": True}),
                        ("laser", {"name": "1430yj", "stop": True})]


def test_rejects_non_positive_laser_run(fake):
    """Refuse to start with a laser run that never ends"""
    with pytest.raises(ValueError, match="laser_off_in_s"):
        start_daemon(fake, laser_off_in_s=0)
