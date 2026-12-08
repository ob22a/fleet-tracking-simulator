import json

import pytest
from pydantic import ValidationError

from velocity_sim.config import ConfigManager, SimConfig, env_overrides
from velocity_sim.config.schema import json_schema, markdown_reference


def test_empty_config_is_valid():
    cfg = SimConfig()
    assert cfg.simulation.seed == 42
    assert cfg.default_end_policy == "reverse"
    assert cfg.queueing.enabled is True


def test_repo_config_loads(repo_root):
    cfg = ConfigManager(repo_root / "config" / "simulator.config.yaml").config
    assert cfg.map.center.lat == pytest.approx(9.0108)
    assert cfg.profile == "demo"
    assert cfg.defaults.offline_probability_per_hour == pytest.approx(0.2)  # from the demo profile
    assert cfg.ingest.token  # ${INGEST_TOKEN:-dev-only-secret}


@pytest.mark.parametrize("profile", ["deterministic", "demo", "chaos"])
def test_profiles_load(repo_root, tmp_path, profile):
    f = tmp_path / "c.yaml"
    f.write_text(f"profile: {profile}\n")
    cfg = ConfigManager(f, profiles_dir=repo_root / "config" / "profiles").config
    if profile == "deterministic":
        assert cfg.simulation.deterministic is True
        assert cfg.defaults.speed_jitter_pct == 0


def test_layer_precedence(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("simulation:\n  seed: 1\n  tickSeconds: 3\n")
    m = ConfigManager(f, environ={"VSIM__SIMULATION__SEED": "7"})
    assert m.config.simulation.seed == 7
    assert m.config.simulation.tick_seconds == 3
    m.patch({"simulation": {"seed": 9}})
    assert m.config.simulation.seed == 9
    assert m.origins()["simulation.seed"] == "runtime"
    m.clear_runtime()
    assert m.config.simulation.seed == 7


def test_invalid_values_are_rejected(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("simulation:\n  tickSeconds: -1\n")
    with pytest.raises(ValidationError) as exc:
        ConfigManager(f)
    assert "tickSeconds" in str(exc.value)


def test_unknown_keys_are_rejected():
    with pytest.raises(ValidationError):
        SimConfig.model_validate({"simulaton": {}})


def test_patch_is_atomic(tmp_path):
    m = ConfigManager(tmp_path / "missing.yaml")
    with pytest.raises(ValidationError):
        m.patch({"simulation": {"timeScale": 0}})
    assert m.config.simulation.time_scale == 1.0


def test_save_keeps_comments(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("# top comment\nsimulation:\n  seed: 1  # the seed\n")
    m = ConfigManager(f)
    m.patch({"simulation": {"seed": 5}, "queueing": {"minHeadwaySeconds": 90}})
    m.save()
    text = f.read_text()
    assert "# top comment" in text and "# the seed" in text
    assert "seed: 5" in text
    assert ConfigManager(f).config.queueing.min_headway_seconds == 90


def test_knob_precedence():
    cfg = SimConfig.model_validate({"defaults": {"baseSpeedMps": 7}, "buses": [{"busId": "B1", "baseSpeedMps": 5}]})
    assert cfg.knobs_for("B2").base_speed_mps == 7
    assert cfg.knobs_for("B1").base_speed_mps == 5
    assert cfg.knobs_for("B1", {"baseSpeedMps": 4}).base_speed_mps == 4


def test_route_queueing_override():
    cfg = SimConfig.model_validate({"routes": [{"routeCode": "R1", "queueing": {"minHeadwaySeconds": 5}}]})
    assert cfg.queueing_for("R1").min_headway_seconds == 5
    assert cfg.queueing_for("R1").start_clear_measure == cfg.queueing.start_clear_measure
    assert cfg.queueing_for("R2").min_headway_seconds == 60


def test_env_overrides_parse_types():
    assert env_overrides({"VSIM__QUEUEING__ALLOW_OVERTAKE": "true"}) == {"queueing": {"allowOvertake": True}}


def test_schema_file_is_current(repo_root):
    committed = json.loads((repo_root / "config" / "simulator.config.schema.json").read_text())
    assert committed == json.loads(json.dumps(json_schema())), "run: velocity-sim config-schema"


def test_reference_doc_is_current(repo_root):
    assert (repo_root / "docs" / "config-reference.md").read_text() == markdown_reference(), "run: velocity-sim config-docs"
