"""Tests for the Xeryon keepout and referencing rules, against the hkfam config."""
from pathlib import Path

import pytest
import yaml

# daemons/hsfei, put on the path by conftest
from xeryon_keepout import AxisState, MotionRules  # pylint: disable=import-error

HKFAM = Path(__file__).resolve().parents[2] / "config" / "hsfei" / "hsfei_hkfam.yaml"


def _hkfam_rules():
    """Load the rules from the hkfam config."""
    config = yaml.safe_load(HKFAM.read_text(encoding="utf-8"))
    return MotionRules.from_config(config, config["stages"])


RULES = _hkfam_rules()


def _axes(a=0.0, b=0.0, c=0.0, unreferenced=""):
    """hkfam axis states: A vertical, B horizontal, C focus."""
    return {letter: AxisState(letter not in unreferenced, position)
            for letter, position in (("A", a), ("B", b), ("C", c))}


def test_hkfam_rules_parse():
    """The hkfam config yields its order, directions, preconditions and boxes."""
    assert RULES.homing_order == ("A", "C", "B")
    assert RULES.homing_direction == {"A": 0, "B": 1, "C": 1}
    assert RULES.homing_requires["C"]["A"][1] == 2.0
    assert RULES.homing_requires["B"]["C"][0] == -6.6
    assert len(RULES.boxes) == 2
    assert RULES.serializes_motion


@pytest.mark.parametrize("letter,target,axes", [
    ("C", 11.0, _axes(a=2.5)),            # focus out while vertical is up
    ("A", 3.0, _axes(a=1.0, c=11.0)),     # vertical up while focus is out
    ("C", -8.0, _axes(b=0.0)),            # focus in while horizontal is in the notch
    ("B", 0.0, _axes(b=10.0, c=-8.0)),    # horizontal into the notch while focus is in
    ("B", -20.0, _axes(b=10.0, c=-8.0)),  # horizontal across the notch
    ("C", 10.0, _axes(a=2.0)),            # boundaries belong to the zone
])
def test_moves_into_keepout_are_refused(letter, target, axes):
    """A path that touches a zone is refused, whichever axis moves."""
    assert "keepout" in RULES.check_move(letter, target, axes)


@pytest.mark.parametrize("letter,target,axes", [
    ("C", 11.0, _axes(a=1.0)),
    ("A", 4.0, _axes(c=5.0)),
    ("C", -8.0, _axes(b=10.0)),
    ("B", 7.0, _axes(b=10.0, c=-8.0)),
    ("B", -16.0, _axes(c=-6.0)),
])
def test_moves_clear_of_keepout_are_allowed(letter, target, axes):
    """A path that stays clear of every zone is allowed."""
    assert RULES.check_move(letter, target, axes) is None


def test_moves_inside_a_zone_are_refused():
    """An axis already inside a zone cannot be moved by the daemon."""
    assert RULES.check_move("A", 2.5, _axes(a=4.5, c=12.0)) is not None


@pytest.mark.parametrize("letter", ["A", "B", "C"])
def test_moves_need_every_axis_of_a_zone_referenced(letter):
    """Only zones naming an unreferenced axis block a move."""
    others = "ABC".replace(letter, "")
    for unreferenced in others:
        axes = _axes(b=10.0, unreferenced=unreferenced)
        reason = RULES.check_move(letter, 1.0, axes)
        boxes_with_both = [box for box in RULES.boxes if letter in box and unreferenced in box]
        assert (reason is not None) == bool(boxes_with_both)


def test_unread_position_refuses_the_move():
    """An axis with no reported position blocks moves through its zones."""
    axes = _axes()
    axes["A"] = AxisState(True, None)
    assert RULES.check_move("C", 11.0, axes) is not None


def test_vertical_references_first_with_nothing_required():
    """A is first in the order and needs nothing."""
    assert RULES.check_home("A", _axes(unreferenced="ABC")) is None


@pytest.mark.parametrize("axes", [_axes(unreferenced="AC"), _axes(a=2.5, unreferenced="BC")])
def test_focus_needs_vertical_referenced_and_low(axes):
    """C waits for A referenced and at or below 2."""
    assert RULES.check_home("C", axes) is not None


def test_focus_references_once_vertical_is_low():
    """C may reference with A referenced at 2."""
    assert RULES.check_home("C", _axes(a=2.0, unreferenced="BC")) is None


@pytest.mark.parametrize("axes", [_axes(unreferenced="C"), _axes(unreferenced="AB"),
                                  _axes(c=-7.0, unreferenced="B")])
def test_horizontal_needs_focus_referenced_and_out_of_the_notch(axes):
    """B waits for A and C referenced and C at or above -6.6."""
    assert RULES.check_home("B", axes) is not None


def test_horizontal_references_last():
    """B may reference once A and C are referenced and C is clear."""
    assert RULES.check_home("B", _axes(c=-6.6, unreferenced="B")) is None


def test_homing_sequence_follows_the_order():
    """Referencing all axes follows homing_order."""
    assert RULES.homing_sequence(["A", "B", "C"]) == ("A", "C", "B")


def test_no_rules_allow_everything():
    """A config without rules leaves moves and referencing ungated."""
    rules = MotionRules.from_config({}, [{"axis": "A"}, {"axis": "B"}])
    assert not rules.serializes_motion
    assert rules.check_move("A", 99.0, _axes()) is None
    assert rules.check_home("B", _axes(unreferenced="AB")) is None
    assert rules.homing_sequence(["B", "A"]) == ("B", "A")


@pytest.mark.parametrize("config,stages", [
    ({"keepout": [{"A": [0, 1], "D": [0, 1]}]}, [{"axis": "A"}]),
    ({"keepout": [{"A": [0, 1]}]}, [{"axis": "A"}]),
    ({"keepout": [{"A": [1, 0], "B": [0, 1]}]}, [{"axis": "A"}, {"axis": "B"}]),
    ({"homing_order": ["A", "A"]}, [{"axis": "A"}]),
    ({"homing_order": ["B"]}, [{"axis": "A"}]),
    ({}, [{"axis": "A", "homing_direction": 2}]),
    ({}, [{"axis": "A", "homing_requires": {"B": {"max": 1}}}]),
    ({}, [{"axis": "A", "homing_requires": {"A": {"below": 1}}}]),
])
def test_bad_config_is_rejected(config, stages):
    """Malformed keepout and homing settings fail at startup."""
    with pytest.raises(ValueError):
        MotionRules.from_config(config, stages)
