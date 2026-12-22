"""Tests for the TIB driver and its transport, against a fake MQTT client."""

import json
from types import SimpleNamespace

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from hispec.driver.fib import (Attenuation, BankPower, Channel, FibCommandError, FibError,
                               FibTimeoutError, MemsSwitch, OutputStatus, PhotodiodeSettings,
                               PhotodiodeStatus, PowerMode, SwitchState, TrunkInterfaceBox)

DEVICE = "hsfib-tib"

# Replies captured from the TIB, firmware 1ee5bfea36fb
OPTIONS = {"board": "tib", "lasers": ["1028y", "1270j", "1430yj"],
           "route_inputs": ["yj_1430", "yj_cal", "yj_laser", "yj_mm", "yj_sm"],
           "route_outputs": ["yj_ao", "yj_fei", "yj_pd"],
           "routes": [["yj_1430", "yj_ao"], ["yj_sm", "yj_pd"]]}
STATUS = {"device": "hsfib-tib", "fw": "1ee5bfea36fb-dirty", "boots": 58, "utc": 1797966746314,
          "uptime_s": 4020622, "reset_cause": "pin,software", "ambient_c": 21.375,
          "bank": {"power": "on (auto)", "heater": "off (auto)", "idle_tec_avg_c": 25.9167},
          "lasers": {"1028y": "stopped", "1270j": "stopped", "1430yj": "stopped"},
          "outputs": {"yj_ao": {"from": [], "flux_nw": 0},
                      "yj_fei": {"from": ["1028y", "1270j", "1430yj"], "flux_nw": 0},
                      "yj_retro": {"from": [], "flux_nw": 0, "light": "off"}},
          "pd": {"yj": {"power": "off", "from": "yj_sm", "net_mv": None, "power_nw": None,
                        "wavelength_coeff": None}},
          "activity": []}
ATTEN_1028Y = {"mv1": 3299.19, "mv2": 3299.19, "open1_mv": 2200.27, "open2_mv": 1946.48,
               "loss1_db": 78.6816, "loss2_db": 77.5731, "loss_db": 156.255,
               "linear": 2.36883e-16, "flux_nw": 0}
EMISSION_YJ = {"device": "hsfib-tib", "view": "emission", "utc": 1797966746318,
               "uptime_s": 4020622, "reset_cause": "pin,software", "channel": "yj",
               "emission": {"1028y": {"output_state": "stopped", "i_mA": 0, "power_mw": 0,
                                      "tuned_nm": 1030.48, "atten": ATTEN_1028Y,
                                      "routes": {"yj_fei": {"loss_db": 35.897, "flux_nw": 0}}}}}
MEMS = {"yj_forward_retro": {"state": "A"}, "yj_ao_fei": {"state": "B"},
        "hk_forward_retro": {"state": "A", "duty_cycle": 0.4}}
ROUTES = {"active_routes": {"yj_ao": ["no source"], "yj_fei": ["yj_1430", "yj_laser"],
                            "yj_pd": ["yj_sm"]}}
TEMPS = {"ambient_c": 21.375, "laserbank_c": 25.917, "lasers": {"1028y": 26.24, "1270j": None}}
LASER_1028Y = {"name": "1028y", "powered": True, "ready": True, "output_state": "stopped",
               "blocked_reason": None, "tec_on_s": None, "emit_on_s": None,
               "emit_total_s": 18743, "temp_c": 26.23, "tec_temp_set_c": 25.0, "i_mA": 0.0,
               "value": 0.0, "power_mw": 0.0, "wave_ref_nm": 1030.485, "tuned_nm": 1030.485,
               "tune_nm": 0.0, "tec_ma": 0.0, "diode_v": 0.0, "tec_v": 0.0, "off_in_s": None,
               "oc_fault": False}
ATTEN_2330K = {"loss_db": 0.130436, "linear": 0.970412616707, "mv1": 717.041016,
               "mv2": 945.849609, "loss1_db": 0.084865, "loss2_db": 0.04557,
               "linear1": 0.980648695412, "linear2": 0.989561931043, "open1_mv": 717.041,
               "open2_mv": 945.85}
PD_SETTINGS = {"channel": "yj", "noisewarn_mv": 10.0, "responsivity_a_per_w": 0.93,
               "transimpedance_v_per_a": 2.0e10, "power": "auto", "powered": False,
               "autooff_s": 36000}
OK = {"status": "ok"}

# Payloads a query may carry: selectors that change nothing on the board
QUERY_PAYLOADS = (None, {"view": "emission", "channel": "yj"}, {"name": "1028y"})


def status_reply(payload):
    """Answer ``status`` like the board, with the emission view when asked for it."""
    return EMISSION_YJ if payload else STATUS


def laser_reply(payload):
    """Answer ``laser`` with the queried laser's state, whatever else the payload asks."""
    return dict(LASER_1028Y, name=json.loads(payload)["name"])


def unset_callback(*_args):
    """Stand in for a paho callback the transport has not assigned yet."""
    raise AssertionError("callback not assigned")


class FakeMqttClient:  # pylint: disable=too-many-instance-attributes
    """Stand-in for paho's client that answers each request from a reply table."""

    def __init__(self, replies):
        self.replies = replies
        self.published = []
        self.subscriptions = []
        self.connect_error = None
        self.on_connect = self.on_disconnect = self.on_message = unset_callback

    def enable_logger(self, _logger):
        """Accept paho's logger hook."""

    def connect(self, host, port, keepalive):
        """Record the broker address, or fail like an unreachable broker."""
        if self.connect_error is not None:
            raise self.connect_error
        self.address = (host, port, keepalive)  # pylint: disable=attribute-defined-outside-init

    def loop_start(self):
        """Complete the connection the way paho's network thread would."""
        self.on_connect(self, None, None, ReasonCode(PacketTypes.CONNACK, "Success"), None)

    def loop_stop(self):
        """Nothing to stop."""

    def disconnect(self):
        """Nothing to close."""

    def subscribe(self, topics):
        """Record the subscriptions."""
        self.subscriptions.extend(topic for topic, _qos in topics)

    def publish(self, topic, payload, qos, retain, properties):  # pylint: disable=too-many-arguments
        """Record the request and answer it if the table has a reply."""
        self.published.append(SimpleNamespace(topic=topic, payload=payload, qos=qos,
                                              retain=retain, properties=properties))
        reply = self.replies.get(topic.removeprefix(f"cmd/{DEVICE}/req/"))
        if callable(reply):
            reply = reply(payload)
        if reply is not None:
            self.deliver(properties.ResponseTopic, reply, properties.CorrelationData)
        return SimpleNamespace(rc=mqtt.MQTT_ERR_SUCCESS)

    def deliver(self, topic, payload, correlation=None):
        """Hand a message to the transport as paho's network thread would."""
        message = mqtt.MQTTMessage(topic=topic.encode())
        message.payload = json.dumps(payload).encode()
        message.properties = Properties(PacketTypes.PUBLISH)
        if correlation is not None:
            message.properties.CorrelationData = correlation
        self.on_message(self, None, message)

    def last(self):
        """Return the last request's key and decoded payload."""
        request = self.published[-1]
        payload = json.loads(request.payload) if request.payload else None
        return request.topic.removeprefix(f"cmd/{DEVICE}/req/"), payload


@pytest.fixture(name="fake")
def fixture_fake():
    """Return a fake client answering every TIB command the driver sends."""
    return FakeMqttClient({
        "help/options": OPTIONS, "status": status_reply, "time": {"utc": 1, "uptime_s": 2},
        "temps": TEMPS, "mems": MEMS, "mems/route": ROUTES, "laser": laser_reply,
        "mems/yj_forward_retro": {"state": "A"}, "mems/yj_ao_fei": {"state": "B"},
        "laser/bankpower": {"mode": "auto", "powered": True},
        "atten/2330k": ATTEN_2330K, "pd/settings/yj": PD_SETTINGS,
        "measure_throughput": OK,
    })


@pytest.fixture(name="tib")
def fixture_tib(fake):
    """Return a TIB connected through the fake client."""
    box = TrunkInterfaceBox(timeout_s=0.05, client_factory=lambda: fake, log=False)
    box.connect(DEVICE, "broker.example")
    return box


def test_connect_subscribes_to_replies_and_events(fake, tib):
    """Subscribe to replies, warnings and boot events only"""
    assert tib.is_connected()
    assert set(fake.subscriptions) == {f"cmd/{DEVICE}/resp/#", f"dt/{DEVICE}/warning",
                                       f"dt/{DEVICE}/boot"}


def test_connect_rejects_other_board_profile(fake):
    """Fail connect when the device reports another board profile"""
    fake.replies["help/options"] = dict(OPTIONS, board="as")
    box = TrunkInterfaceBox(timeout_s=0.05, client_factory=lambda: fake, log=False)
    with pytest.raises(FibError, match="expected 'tib'"):
        box.connect(DEVICE, "broker.example")
    assert not box.is_connected()


def test_connect_reports_unreachable_broker(fake):
    """Raise FibError when the broker cannot be reached"""
    fake.connect_error = ConnectionRefusedError("refused")
    box = TrunkInterfaceBox(timeout_s=0.05, client_factory=lambda: fake, log=False)
    with pytest.raises(FibError, match="cannot reach broker.example"):
        box.connect(DEVICE, "broker.example")


def test_every_query_sends_only_selectors(tib, fake):
    """Send queries unretained, with no payload beyond a view or laser selector"""
    for read in (tib.board_status, tib.time, tib.options, tib.temps, tib.mems, tib.active_routes,
                 tib.bank_power, lambda: tib.mems_switch("yj_forward_retro"),
                 lambda: tib.emission(Channel.YJ), lambda: tib.laser("1028y"),
                 lambda: tib.attenuation("2330k"), lambda: tib.photodiode_settings("yj")):
        read()
    for request in fake.published:
        payload = json.loads(request.payload) if request.payload else None
        assert payload in QUERY_PAYLOADS
        assert not request.retain
        assert len(request.properties.CorrelationData) == 16


def test_status(tib):
    """Parse the default status view"""
    status = tib.board_status()
    assert status.firmware == "1ee5bfea36fb-dirty"
    assert status.ambient_c == pytest.approx(21.375)
    assert status.bank.idle_tec_avg_c == pytest.approx(25.9167)
    assert status.lasers["1028y"] == "stopped"
    assert status.outputs["yj_fei"] == OutputStatus(("1028y", "1270j", "1430yj"), 0)
    assert status.outputs["yj_retro"].light == "off"
    assert status.photodiodes["yj"] == PhotodiodeStatus("off", "yj_sm", None, None)
    assert status.activity == ()
    assert status.errors == ()


def test_status_with_sensor_error_and_problems(tib, fake):
    """Read a sensor error string as no temperature and keep the reported problems"""
    fake.replies["status"] = dict(STATUS, ambient_c="sensor read failed",
                                  errors=["relay expander offline"],
                                  activity=["measure_throughput yj: passive (1028y)"])
    status = tib.board_status()
    assert status.ambient_c is None
    assert status.errors == ("relay expander offline",)
    assert status.activity == ("measure_throughput yj: passive (1028y)",)


def test_emission(tib, fake):
    """Request one channel's emission view and parse its lasers"""
    entry = tib.emission(Channel.YJ)["1028y"]
    assert fake.last() == ("status", {"view": "emission", "channel": "yj"})
    assert entry.output_state == "stopped"
    assert entry.off_in_s is None
    assert entry.attenuation == Attenuation(156.255, 78.6816, 77.5731, 3299.19, 3299.19)


def test_laser(tib, fake):
    """Query one laser by name"""
    laser = tib.laser("1028y")
    assert fake.last() == ("laser", {"name": "1028y"})
    assert laser.ready
    assert laser.tec_on_s is None
    assert not laser.overcurrent


def test_mems_and_routes(tib):
    """Parse switch states and drop the no-source marker from routes"""
    assert tib.mems()["hk_forward_retro"] == MemsSwitch("A", 0.4)
    assert tib.mems()["yj_ao_fei"] == MemsSwitch("B")
    assert tib.mems_switch("yj_forward_retro") == MemsSwitch("A")
    routes = tib.active_routes()
    assert routes["yj_ao"] == ()
    assert routes["yj_fei"] == ("yj_1430", "yj_laser")


def test_options(tib):
    """Parse the profile's names"""
    options = tib.options()
    assert options.lasers == ("1028y", "1270j", "1430yj")
    assert options.routes == (("yj_1430", "yj_ao"), ("yj_sm", "yj_pd"))


def test_temps(tib):
    """Parse temperatures with a null laser reading"""
    temps = tib.temps()
    assert temps.laser_bank_c == pytest.approx(25.917)
    assert temps.lasers == {"1028y": 26.24, "1270j": None}


def test_bank_attenuation_and_photodiode(tib):
    """Parse laser bank power, one attenuator and one photodiode's settings"""
    assert tib.bank_power() == BankPower("auto", True)
    assert tib.attenuation("2330k").loss_db == pytest.approx(0.130436)
    assert tib.photodiode_settings(Channel.YJ) == PhotodiodeSettings("auto", False, 36000)


@pytest.mark.parametrize("command, key, payload", [
    (lambda tib: tib.set_mems_switch("yj_ao_fei", SwitchState.B), "mems/yj_ao_fei",
     {"state": "B"}),
    (lambda tib: tib.toggle_mems_switch("yj_forward_retro", 0.4, 60), "mems/yj_forward_retro",
     {"state": "A", "duty_cycle": 0.4, "off_in_s": 60}),
    (lambda tib: tib.set_route("yj_sm", "yj_pd"), "mems/route",
     {"input": "yj_sm", "output": "yj_pd"}),
    (lambda tib: tib.set_laser("1028y", 0.5, 60), "laser",
     {"name": "1028y", "value": 0.5, "off_in_s": 60}),
    (lambda tib: tib.stop_laser("1028y"), "laser", {"name": "1028y", "stop": True}),
    (lambda tib: tib.set_bank_power(PowerMode.OVERRIDE_OFF), "laser/bankpower",
     {"mode": "override_off"}),
    (lambda tib: tib.set_attenuation_db("2330k", 30.0), "atten/2330k", {"value_db": 30.0}),
    (lambda tib: tib.set_photodiode_power(Channel.YJ, PowerMode.OVERRIDE_ON),
     "pd/settings/yj", {"power": "override_on"}),
    (lambda tib: tib.stop_throughput(Channel.HK), "measure_throughput", {"stop": "hk"}),
])
def test_setters_publish_documented_payloads(tib, fake, command, key, payload):
    """Send each setter as the firmware command reference documents it"""
    command(tib)
    assert fake.last() == (key, payload)


@pytest.mark.parametrize("command", [
    lambda tib: tib.set_laser("1028y", 0.5, 0),
    lambda tib: tib.set_mems_switch("yj_ao_fei", "C"),
    lambda tib: tib.set_bank_power("on"),
    lambda tib: tib.set_photodiode_power("vis", PowerMode.AUTO),
])
def test_invalid_setters_publish_nothing(tib, fake, command):
    """Reject an unbounded laser run or an unknown state before reaching the broker"""
    published = len(fake.published)
    with pytest.raises(ValueError):
        command(tib)
    assert len(fake.published) == published


def test_board_error_raises(tib, fake):
    """Raise the board's error text"""
    fake.replies["temps"] = {"error": "busy"}
    with pytest.raises(FibCommandError, match="temps: busy"):
        tib.temps()


def test_unanswered_query_times_out(tib, fake):
    """Time out and forget the pending query"""
    del fake.replies["time"]
    with pytest.raises(FibTimeoutError):
        tib.time()
    assert not tib._transport._pending  # pylint: disable=protected-access


def test_ignores_replies_to_other_clients(tib, fake):
    """Ignore replies whose correlation data is not ours"""
    fake.replies["time"] = None
    pending = tib._transport.send("time")  # pylint: disable=protected-access
    fake.deliver(f"cmd/{DEVICE}/resp/time", {"utc": 9, "uptime_s": 9}, b"someone else")
    fake.deliver(f"cmd/{DEVICE}/resp/time", {"utc": 9, "uptime_s": 9})
    assert not pending.future.done()
    fake.deliver(f"cmd/{DEVICE}/resp/time", {"utc": 1, "uptime_s": 2}, pending.correlation)
    assert pending.future.result(0) == {"utc": 1, "uptime_s": 2}


def test_warning_reaches_callback(tib, fake):
    """Forward board warnings to the callback"""
    events = []
    tib.on_warning = events.append
    warning = {"severity": "warning", "code": "attenuator_clamped", "msg": "m", "context": "c",
               "uptime_ms": 5}
    fake.deliver(f"dt/{DEVICE}/warning", warning)
    assert events == [warning]


def test_disconnect_fails_waiting_queries(tib, fake):
    """Fail queries still waiting when disconnecting"""
    fake.replies["time"] = None
    pending = tib._transport.send("time")  # pylint: disable=protected-access
    tib.disconnect()
    with pytest.raises(FibError, match="closed"):
        pending.future.result(0)
    assert not tib.is_connected()
