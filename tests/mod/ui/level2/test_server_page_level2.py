"""
The Server preference page holds the Daedalus server's address and token, apart from the LLM providers, and its Test button reports `GET /v1/health`.
"""
import httpx
import pytest

from conftest import NO_QT, QT_APP

pytestmark = pytest.mark.freecad


@pytest.fixture
def page(the_settings_never_reach_the_user_s_freecad):
    if QT_APP is None:
        pytest.skip(NO_QT)
    from ui.server_page import ServerPage

    page = ServerPage()
    yield page
    page.close()
    page.deleteLater()


def test_the_address_and_token_survive_a_save_and_are_no_provider(page):
    import sdk

    page.address_edit.setText("http://gateway:8000")
    page.token_edit.setText("secret")
    page.saveSettings()
    assert sdk.get_server() == ("http://gateway:8000", "secret")
    assert sdk.providers() == [p for p in sdk.providers() if p != "http://gateway:8000"]
    assert sdk.get_base_urls() == {} and sdk.get_api_keys() == []


def test_the_test_button_shows_the_health_status(page, monkeypatch):
    seen = []

    def get(url, headers, timeout):
        seen.append((url, headers["Authorization"]))
        return httpx.Response(200, json={"status": "ok"}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    page.address_edit.setText("http://gateway:8000")
    page.token_edit.setText("secret")
    page._run_test()
    page._thread.quit()
    page._thread.wait()
    QT_APP.processEvents()
    assert seen == [("http://gateway:8000/v1/health", "Bearer secret")]
    assert page.status_lbl.text() == "✓ ok"
