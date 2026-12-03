from conftest import BlockRail, RegexRail

from guard import Action, Guard
from guard.core.events import EventBus


def test_guard_runs_with_zero_config():
    g = Guard()
    result = g.scan("Mera naam Priya Sharma hai")
    assert result.action is Action.ALLOW  # names need the NER model (Phase 5)
    assert result.receipt.rails_run == ["pii"]
    assert g.config.mode == "lite"


def test_guard_accepts_dict_config_and_custom_rails():
    rail = RegexRail("emp", r"EMP-\d{5}", "EMPLOYEE_ID")
    g = Guard({"actions": {"EMPLOYEE_ID": "block"}}, rails=[rail])
    assert g.scan("id EMP-12345").blocked


def test_register_and_events():
    g = Guard()
    seen = []
    g.on("block", seen.append)
    g.register(BlockRail())
    assert g.scan("x").blocked
    assert seen


def test_unknown_event_rejected():
    try:
        EventBus().on("explode", lambda p: None)
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_failing_event_handler_does_not_break_request():
    g = Guard(rails=[BlockRail()])

    def bad(_):
        raise RuntimeError("handler bug")

    g.on("block", bad)
    assert g.scan("x").blocked


def test_vault_ttl_follows_config():
    g = Guard({"vault": {"ttl_minutes": 2}})
    assert g.vault.ttl == 120
