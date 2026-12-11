"""
`POST /v1/scans` takes the JSON of a RoomPlan scan as the body and answers 202 with the Run that builds its BIM Document, in a Session of its own; the Run's artifacts are the checkpoint and the scan report at `/v1/runs/{id}/report`.

The scan is stored as the blob `scan.json` and attached to the Run, so the worker finds it where it finds any attachment; a body that is not JSON, or whose `version` is not in `VERSIONS`, is refused before any Session exists.
"""
import json

from fastapi import APIRouter, Depends, Request

from service import api
from service.blobs import store_upload
from service.blobs_api import blob_store
from service.owner import current_owner
from service.problem import Problem
from service.preferences import resolve
from service.scan_format import SCAN_NAME, VERSIONS

router = APIRouter()


@router.post("/scans", response_model=api.Run, status_code=202)
async def start_scan(request: Request, owner=Depends(current_owner), repo=Depends(api.repository), store=Depends(blob_store)):
    data = await request.body()
    try:
        version = json.loads(data).get("version")
    except (ValueError, AttributeError):
        raise Problem(400, "the body is not a scan JSON object") from None
    if version not in VERSIONS:
        raise Problem(422, "unsupported scan version %r; supported: %s" % (version, ", ".join(map(str, VERSIONS))))
    blob = store_upload(repo, store, owner, SCAN_NAME, data)
    settings = resolve(repo.list_preferences(owner), {})
    run, _ = repo.start_run(owner, "Import the scan", [blob["id"]], None, None, False, False)
    request.app.state.pool.submit(owner, run["session_id"], run["id"], run["prompt"], run["attachments"], False, False, settings, scan=True)
    return run
