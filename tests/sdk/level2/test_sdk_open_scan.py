"""
Level 2 -- `sdk.open_scan` downloads the FCStd of a scan from the server named by the `Daedalus` provider and opens it as a Document a Client edits like the one the importer built; `sdk.list_scans` hands back what the server lists.
"""
import json
import os

import FreeCAD
import httpx
import pytest

from core.arch import arch_type
from core.daedalus_server import PROVIDER

pytestmark = pytest.mark.freecad

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scans", "tykha-2026-12-11.json")
LISTED = [{"id": "run_1", "created_at": "2026-12-11T10:00:00Z", "rooms": ["bedroom", "kitchen"]}]


@pytest.fixture
def server(the_settings_never_reach_the_user_s_freecad, tmp_path, monkeypatch):
    from sdk import NO_KERNEL, Client
    from core import settings

    built = Client(kernel=NO_KERNEL, llm=None)
    with open(SAMPLE) as handle:
        built.import_scan(json.load(handle))
    fcstd = open(built.save(str(tmp_path / "scan.FCStd")), "rb").read()
    built.close()

    asked = []

    def get(url, headers, timeout):
        asked.append((url, headers["Authorization"]))
        body = {"data": LISTED} if url.endswith("/v1/scans") else None
        return httpx.Response(200, json=body, content=None if body else fcstd, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(FreeCAD, "getUserAppDataDir", lambda: str(tmp_path) + "/")
    store = settings.instance()
    store.set_base_url_for_provider(PROVIDER, "http://gateway:8000/")
    store.set_api_key_for_provider(PROVIDER, "secret")
    yield asked
    store.set_base_url_for_provider(PROVIDER, "")
    store.set_api_key_for_provider(PROVIDER, "")


def test_the_scans_are_what_the_server_lists(server):
    import sdk

    assert sdk.list_scans() == LISTED
    assert server == [("http://gateway:8000/v1/scans", "Bearer secret")]


def test_an_opened_scan_is_a_document_a_client_edits(server):
    import sdk

    document = sdk.open_scan("run_1")
    try:
        assert server[-1][0] == "http://gateway:8000/v1/runs/run_1/checkpoint"
        assert [o for o in document.Objects if arch_type(o) == "Wall"]
        client = sdk.Client(document=document, kernel=sdk.NO_KERNEL, llm=None)
        assert client.document is document and document.Dimensions.TypeId == "Spreadsheet::Sheet"
    finally:
        FreeCAD.closeDocument(document.Name)


def test_without_the_provider_the_panel_is_told_what_to_add(the_settings_never_reach_the_user_s_freecad):
    import sdk

    with pytest.raises(ValueError, match=PROVIDER):
        sdk.list_scans()
