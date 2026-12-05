"""The front end's mock data must be exactly what the API returns for the recorded fixtures."""

import asyncio
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_web_mock_matches_api_output():
    spec = importlib.util.spec_from_file_location("export_mock", ROOT / "tools" / "export_mock.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    committed = json.loads(mod.OUT.read_text())
    assert committed == asyncio.run(mod.build()), "web mock is stale: run `make mock`"
