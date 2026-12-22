"""Tests for the Xeryon daemon's keepout and referencing gates, with a fake controller."""
import threading
import types
from pathlib import Path

import pytest
import yaml

DAEMON = Path(__file__).resolve().parents[2] / "daemons" / "hsfei" / "xeryon"
HKFAM = Path(__file__).resolve().parents[2] / "config" / "hsfei" / "hsfei_hkfam.yaml"


def _load_daemon():
    """The daemon script as a module, without writing bytecode beside it."""
    module = types.ModuleType("xeryon_daemon")
    module.__file__ = str(DAEMON)
    exec(compile(DAEMON.read_text(encoding="utf-8"), str(DAEMON), "exec"),  # pylint: disable=exec-used
         module.__dict__)
    return module


xeryon_daemon = _load_daemon()
XeryonDaemon = xeryon_daemon.XeryonDaemon  # pylint: disable=no-member
MotionRules = xeryon_daemon.MotionRules  # pylint: disable=no-member
check_serialized_config = xeryon_daemon._check_serialized_config  # pylint: disable=no-member,protected-access


class FakeController:
    """Stands in for XeryonController: moves land at once unless held."""

    def __init__(self, positions, referenced):
        self.positions = dict(positions)
        self.referenced = set(referenced)
        self.moving = set()
        self.hold_moves = False
        self.homed = []
        self.moves = []

    def is_homed(self, letter):
        """Return whether the axis is referenced."""
        return letter in self.referenced

    def get_pos(self, letter):
        """Return the axis position."""
        return self.positions[letter]

    def is_moving(self, letter):
        """Return whether the axis is moving."""
        return letter in self.moving

    def is_loop_closed(self, _letter):
        """Report the loop closed."""
        return True

    def set_pos(self, position, letter):
        """Record the move and land it unless moves are held."""
        self.moves.append((letter, position))
        if not self.hold_moves:
            self.positions[letter] = position

    def home(self, letter, blocking=False, **kwargs):
        """Record the index search and mark the axis referenced."""
        assert blocking
        self.homed.append((letter, kwargs.get("direction")))
        self.referenced.add(letter)
        return True

    def stop(self, letter=None):
        """Stop the axis."""
        self.moving.discard(letter)


def _daemon(config, positions=None, referenced="ABC"):
    """Build the daemon from ``config`` without connecting it."""
    daemon = XeryonDaemon.__new__(XeryonDaemon)
    daemon._config = config  # pylint: disable=protected-access
    daemon._motion_lock = threading.Lock()  # pylint: disable=protected-access
    daemon.stages = daemon._build_stages()  # pylint: disable=protected-access
    daemon.rules = MotionRules.from_config(
        config, [stage.spec for stage in daemon.stages])
    letters = [stage.letter for stage in daemon.stages]
    daemon.controller = FakeController(positions or {letter: 0.0 for letter in letters},
                                       referenced)
    return daemon


def _hkfam(**kwargs):
    return _daemon(yaml.safe_load(HKFAM.read_text(encoding="utf-8")), **kwargs)


def _stage(daemon, letter):
    return next(stage for stage in daemon.stages if stage.letter == letter)


def _move(daemon, letter, target):
    _stage(daemon, letter)._set_position(target)  # pylint: disable=protected-access


def _reference(daemon, letter):
    _stage(daemon, letter)._set_referenced(True)  # pylint: disable=protected-access


def test_reference_all_follows_order_and_directions():
    """isreferenced references A, C, B with their configured directions."""
    daemon = _hkfam(referenced="")
    daemon._set_all_referenced(True)  # pylint: disable=protected-access
    assert daemon.controller.homed == [("A", 0), ("C", 1), ("B", 1)]


def test_reference_all_stops_where_a_precondition_fails():
    """isreferenced stops at the first axis whose precondition fails."""
    daemon = _hkfam(positions={"A": 3.0, "B": 0.0, "C": 0.0}, referenced="")
    with pytest.raises(RuntimeError, match="requires axis A"):
        daemon._set_all_referenced(True)  # pylint: disable=protected-access
    assert daemon.controller.homed == [("A", 0)]


@pytest.mark.parametrize("letter,referenced", [("C", ""), ("B", "A"), ("B", "C")])
def test_reference_out_of_order_is_refused(letter, referenced):
    """A per-axis reference out of order starts no index search."""
    daemon = _hkfam(referenced=referenced)
    with pytest.raises(RuntimeError, match="first|requires"):
        _reference(daemon, letter)
    assert daemon.controller.homed == []


def test_move_into_keepout_is_refused():
    """A move into a zone is refused before anything is sent."""
    daemon = _hkfam(positions={"A": 3.0, "B": 0.0, "C": 0.0})
    with pytest.raises(RuntimeError, match="keepout"):
        _move(daemon, "C", 11.0)
    assert daemon.controller.moves == []


def test_move_clear_of_keepout_is_sent():
    """A move clear of every zone is sent."""
    daemon = _hkfam(positions={"A": 1.0, "B": 0.0, "C": 0.0})
    _move(daemon, "C", 11.0)
    assert daemon.controller.moves == [("C", 11.0)]


def test_named_position_check_includes_keepout():
    """Named positions see the keepout refusal in their check."""
    daemon = _hkfam(positions={"A": 3.0, "B": 0.0, "C": 0.0})
    assert "keepout" in _stage(daemon, "C")._check_move(11.0)  # pylint: disable=protected-access


def test_second_axis_waits_for_the_first_to_settle():
    """A second axis is refused until the first settles on its target."""
    daemon = _hkfam()
    daemon.controller.hold_moves = True
    _move(daemon, "A", 1.0)
    with pytest.raises(RuntimeError, match="one axis moves at a time"):
        _move(daemon, "B", 1.0)
    daemon.controller.positions["A"] = 1.0
    _move(daemon, "B", 1.0)
    assert daemon.controller.moves == [("A", 1.0), ("B", 1.0)]


def test_halt_releases_an_unsettled_axis():
    """Halting an axis stops it counting as busy."""
    daemon = _hkfam()
    daemon.controller.hold_moves = True
    _move(daemon, "A", 1.0)
    _stage(daemon, "A").halt()
    _move(daemon, "B", 1.0)


def test_reference_is_refused_while_another_axis_moves():
    """No index search starts while another axis moves."""
    daemon = _hkfam()
    daemon.controller.moving.add("B")
    with pytest.raises(RuntimeError, match="moving"):
        _reference(daemon, "A")


def test_multi_axis_named_position_is_refused_under_keepout():
    """A named position moving several axes is a config error under keepout."""
    daemon = _hkfam()
    with pytest.raises(ValueError, match="several axes"):
        check_serialized_config(daemon.rules, daemon.stages, {"science": {"vert": 0.0, "foc": 1.0}})


def test_keepout_needs_position_tolerance():
    """Keepout needs position_tolerance to tell when an axis has settled."""
    config = {"stages": [{"name": "a", "axis": "A", "stage": "XLS_5_3N"},
                         {"name": "b", "axis": "B", "stage": "XLS_5_3N"}],
              "keepout": [{"A": [0, 1], "B": [0, 1]}]}
    daemon = _daemon(config)
    with pytest.raises(ValueError, match="position_tolerance"):
        check_serialized_config(daemon.rules, daemon.stages, None)


def test_without_rules_referencing_uses_the_driver_default():
    """Without rules, axes reference in config order with the driver's direction."""
    config = {"stages": [{"name": "a", "axis": "A", "stage": "XLS_5_3N"},
                         {"name": "b", "axis": "B", "stage": "XLS_5_3N"}]}
    daemon = _daemon(config, referenced="")
    daemon._set_all_referenced(True)  # pylint: disable=protected-access
    assert daemon.controller.homed == [("A", None), ("B", None)]
