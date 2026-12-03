import pytest
from pydantic import ValidationError

from guard import Action, GuardConfig


def test_zero_config_defaults():
    cfg = GuardConfig()
    assert cfg.mode == "lite"
    assert cfg.monitor is False
    assert cfg.action_for("AADHAAR") is Action.MASK
    assert cfg.action_for("SOMETHING_NEW") is Action.MASK  # default_action
    assert cfg.vault.ttl_minutes == 30
    assert cfg.workers == 4


def test_action_overrides_merge_onto_defaults():
    cfg = GuardConfig.from_dict({"actions": {"card": "block"}})
    assert cfg.action_for("CARD") is Action.BLOCK
    assert cfg.action_for("PAN") is Action.MASK  # untouched default


def test_yaml_loading(tmp_path):
    p = tmp_path / "guard.yaml"
    p.write_text(
        "mode: standard\nmonitor: true\nactions:\n  PERSON: allow\nvault:\n  ttl_minutes: 5\n"
    )
    cfg = GuardConfig.load(p)
    assert cfg.mode == "standard"
    assert cfg.monitor is True
    assert cfg.action_for("PERSON") is Action.ALLOW
    assert cfg.vault.ttl_minutes == 5


def test_empty_yaml_gives_defaults(tmp_path):
    p = tmp_path / "guard.yaml"
    p.write_text("")
    assert GuardConfig.load(str(p)) == GuardConfig()


@pytest.mark.parametrize(
    "bad",
    [{"mode": "turbo"}, {"workers": 0}, {"unknown_key": 1}, {"vault": {"ttl_minutes": -1}}],
)
def test_invalid_config_rejected(bad):
    with pytest.raises(ValidationError):
        GuardConfig.from_dict(bad)


def test_invalid_action_rejected():
    with pytest.raises(ValueError):
        GuardConfig.from_dict({"actions": {"PAN": "explode"}})


def test_allow_list_is_case_and_space_insensitive():
    cfg = GuardConfig(allow=["  Support@Company.com "])
    assert cfg.action_for("EMAIL", "support@company.com") is Action.ALLOW
    assert cfg.action_for("EMAIL", "other@company.com") is Action.MASK
