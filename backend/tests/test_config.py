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


@pytest.mark.parametrize(("text", "expect"), [
    ("simulation: [\n", "is not valid YAML at line"),
    ("- 1\n- 2\n", "must hold settings"),
    ("simulation:\n  tickSeconds: -2\n", "simulation.tickSeconds: Input should be greater than 0 (got -2)"),
    ("simulaton:\n  seed: 1\n", "simulaton: unknown setting"),
    ("store:\n  url: mysql://x\n", "use sqlite:///"),
    ("profile: nosuch\n", "profile 'nosuch' not found"),
])
def test_bad_config_files_give_one_clear_line(tmp_path, capsys, text, expect):
    from velocity_sim.cli import main

    f = tmp_path / "c.yaml"
    f.write_text(text)
    for cmd in ("config-check", "serve"):
        assert main(["--config", str(f), cmd]) == 1
        err = capsys.readouterr().err
        assert expect in err and "Traceback" not in err and "pydantic.dev" not in err, err
    assert main(["--config", str(tmp_path / "nope.yaml"), "config-check"]) == 2
    assert "does not exist" in capsys.readouterr().err


def test_reload_of_a_broken_file_is_rejected_not_a_crash(tmp_path, repo_root):
    from fastapi.testclient import TestClient

    from velocity_sim.api.app import create_app

    f = tmp_path / "c.yaml"
    f.write_text(f"store:\n  url: sqlite:///{tmp_path}/x.db\nsimulation:\n  autoStart: false\ningest:\n  enabled: false\n")
    with TestClient(create_app(str(f))) as c:
        f.write_text("simulation: [\n")
        r = c.post("/api/v1/config/reload")
        assert r.status_code == 422 and "not valid YAML" in r.json()["violations"][0]["message"]
        r = c.patch("/api/v1/config", json={"profile": "nosuch"})
        assert r.status_code == 422 and "not found" in r.json()["violations"][0]["message"]
        assert c.get("/api/v1/health").status_code == 200
