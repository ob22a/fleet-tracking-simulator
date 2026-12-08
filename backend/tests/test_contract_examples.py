import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker

SCHEMAS = ["ingest-batch", "network-package", "ingest-response", "problem", "live-message"]


@pytest.mark.parametrize("name", SCHEMAS)
def test_schema_is_valid(repo_root, name):
    schema = json.loads((repo_root / "contracts" / "schemas" / f"{name}.schema.json").read_text())
    Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("example,schema", [("ingest-batch", "ingest-batch"), ("network-package", "network-package")])
def test_examples_validate(repo_root, example, schema):
    s = json.loads((repo_root / "contracts" / "schemas" / f"{schema}.schema.json").read_text())
    doc = json.loads((repo_root / "contracts" / "examples" / f"{example}.json").read_text())
    Draft202012Validator(s, format_checker=FormatChecker()).validate(doc)
