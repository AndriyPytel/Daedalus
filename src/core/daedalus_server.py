"""
The Daedalus server as the panel reaches it: the scans it lists and the FCStd of one.

The address is the root of the gateway, `/v1/...` is added here; the address and token come from the Daedalus server section of Preferences.
"""
import httpx

TIMEOUT = 60


def _get(address, token, path):
    response = httpx.get(address.rstrip("/") + path, headers={"Authorization": "Bearer " + token}, timeout=TIMEOUT)
    response.raise_for_status()
    return response


def health(address, token):
    """The status the server's `GET /v1/health` reports."""
    return _get(address, token, "/v1/health").json()["status"]


def scans(address, token):
    """The `{id, created_at, rooms}` of each scan the server lists, newest first."""
    return _get(address, token, "/v1/scans").json()["data"]


def download(address, token, scan_id, path):
    """Write the FCStd of scan *scan_id* to *path*."""
    with open(path, "wb") as handle:
        handle.write(_get(address, token, "/v1/runs/%s/checkpoint" % scan_id).content)
