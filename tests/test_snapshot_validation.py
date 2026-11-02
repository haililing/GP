import copy

import pytest

from platform_app.errors import AppError
from platform_app.validation import validate_frozen_snapshot
from test_queue import queued


def test_worker_revalidates_frozen_schema(assets):
    task = queued(assets)
    snap = task["snapshot"]
    pid = assets["project"]["id"]
    validate_frozen_snapshot(snap, pid)
    for mutate in [
        lambda value: value.update(version=99),
        lambda value: value["cases"][0]["steps"][1]["element"].update(project_id=pid + 1),
        lambda value: value["cases"][0]["steps"][0].update(params={"path": "http://127.0.0.1:1/"}),
        lambda value: value["cases"][0]["steps"][1].update(
            expected_state={
                "id": 1,
                "project_id": pid,
                "enabled": True,
                "rule": {"match": "all", "conditions": []},
            }
        ),
    ]:
        changed = copy.deepcopy(snap)
        mutate(changed)
        with pytest.raises((AppError, ValueError, KeyError)):
            validate_frozen_snapshot(changed, pid)
