from copy import deepcopy

import pytest

from pcw.logic.world import World
from pcw.models import Entry, Snapshot
from pcw.presets import add_items, checks, initial_items
from pcw.service import PCWService, validated


def make_world(items=None):
    entries = [
        validated(
            Entry,
            {
                "id": f"entry_{i}",
                "item": item,
                "source_text": "测试原文",
                "source_path": f"changes[{i}].item",
                "submitted_by": "test-program",
            },
        )
        for i, item in enumerate(initial_items() if items is None else items)
    ]
    return World(Snapshot(world="test", scope="王国", entries=entries))


def payload(svc, items=None, *, changes=None, cap=3, world="test", questions=None):
    view = svc.read(world)
    return {
        "base": view["revision"],
        "scope": view["scope"],
        "source": "测试原文",
        "changes": changes
        if changes is not None
        else add_items(initial_items() if items is None else items),
        "checks": checks(cap, questions),
    }


def accepted(svc, items=None, **kwargs):
    candidate = svc.submit(
        kwargs.get("world", "test"), payload(svc, items, **kwargs), "test-author"
    )
    assert candidate["report"]["eligible"], candidate["report"]["blockers"]
    return svc.accept(kwargs.get("world", "test"), candidate["id"], "test-decider")


@pytest.fixture
def svc(tmp_path):
    result = PCWService(tmp_path / "worlds.sqlite3")
    result.create_world("test", "测试世界", "王国", "test-host")
    return result


@pytest.fixture
def heirs():
    return deepcopy(initial_items())
