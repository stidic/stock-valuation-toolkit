"""The checked-in fixtures must be synthetic, labeled, and in sync with their generator."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from .conftest import FIXTURES


def _load_generator():
    spec = importlib.util.spec_from_file_location("build_fixtures", FIXTURES / "build_fixtures.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json_files(root: Path) -> dict[str, object]:
    return {
        str(path.relative_to(root)): json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(root.rglob("*.json"))
    }


def test_checked_in_fixtures_match_the_generator(tmp_path: Path) -> None:
    _load_generator().main(tmp_path)
    assert _json_files(tmp_path) == _json_files(FIXTURES)


def test_every_entity_is_labeled_synthetic() -> None:
    for name, document in _json_files(FIXTURES).items():
        if name == "company_tickers.json":
            assert all("synthetic" in row["title"] for row in document.values())
        elif name.startswith("companyfacts"):
            assert "synthetic" in document["entityName"]
        else:
            assert "synthetic" in document["name"]


def test_fixture_identifiers_cannot_collide_with_real_filers() -> None:
    tickers = json.loads((FIXTURES / "company_tickers.json").read_text(encoding="utf-8"))
    for row in tickers.values():
        # Real CIKs are far below this range and exchange tickers are at most five letters.
        assert row["cik_str"] >= 9_999_999_990
        assert len(row["ticker"]) > 5


def test_company_facts_have_the_documented_shape() -> None:
    document = json.loads(
        (FIXTURES / "companyfacts" / "CIK9999999991.json").read_text(encoding="utf-8")
    )
    assert set(document) == {"cik", "entityName", "facts"}
    assert set(document["facts"]) == {"dei", "us-gaap"}
    concept = document["facts"]["us-gaap"]["NetIncomeLoss"]
    assert set(concept) == {"label", "description", "units"}
    entry = concept["units"]["USD"][0]
    assert set(entry) == {"start", "end", "val", "accn", "fy", "fp", "form", "filed"}
