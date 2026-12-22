"""The UX audit measures a finished window: it keeps waiting when the controls still move, and says so when they never stop."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


class _Clock:
    """The time of the test: it only passes when the audit sleeps, so a busy machine cannot change the outcome."""

    now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def audit(clock):
    path = Path(__file__).resolve().parents[2] / "scripts" / "audit_ux_certus.py"
    spec = importlib.util.spec_from_file_location("audit_ux_certus_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._CONFIRM_S = 0.3
    module.time = SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep)
    return module


def _window(clock: _Clock, grows_at: list[float]):
    """A false window: one more control at each of the given times."""
    return lambda: ["frame"] + [f"tab {i}" for i, at in enumerate(grows_at) if clock.now >= at]


def test_a_window_that_moves_after_looking_settled_is_measured_when_finished(audit, clock) -> None:
    read = _window(clock, [0.2])
    built = audit.wait_until_built(read, lambda: None, floor_s=0.05, budget_s=5.0, step_s=0.01)
    assert built["stable"], built
    assert built["rounds"] >= 2, "the control added during the pause must send the audit back to waiting"
    assert read() == ["frame", "tab 0"]


def test_a_window_that_never_stops_is_reported_with_what_moved(audit, clock) -> None:
    built = audit.wait_until_built(_window(clock, [0.1 * i for i in range(60)]), lambda: None, floor_s=0.05, budget_s=1.0, step_s=0.01)
    assert not built["stable"]
    assert built["delta"] > 0
    assert built["last_added"]


def test_a_control_replaced_by_another_is_a_movement(audit, clock) -> None:
    def read() -> list[str]:
        return ["old" if clock.now < 0.2 else "new"]

    built = audit.wait_until_built(read, lambda: None, floor_s=0.05, budget_s=5.0, step_s=0.01)
    assert built["stable"], built
    assert built["rounds"] >= 2
