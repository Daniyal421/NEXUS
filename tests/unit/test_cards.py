"""Answer cards: shapes are validated, the panel gets a 'card' message."""
from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from nexus.tools.base import ToolContext
from nexus.tools.cards import ShowCard
from tests.helpers import FakeProvider, make_services


def test_shapes_are_checked():
    A = ShowCard.Args
    A(kind="table", columns=["Phone", "Price"], rows=[["A", 300], ["B", 420]])
    A(kind="bar", labels=["Mon", "Tue"], values=[2.5, 3])
    A(kind="quiz", questions=[{"question": "2+2?", "options": ["3", "4"], "answer": 1}])
    with pytest.raises(ValidationError):
        A(kind="table", columns=["a", "b"], rows=[["only one"]])
    with pytest.raises(ValidationError):
        A(kind="line", labels=["a"], values=[1, 2])
    with pytest.raises(ValidationError):
        A(kind="quiz", questions=[{"question": "?", "options": ["x", "y"], "answer": 4}])


def test_card_reaches_the_panel():
    from nexus.ui.shell_server import ShellServer

    s = make_services(FakeProvider([]))
    seen = []
    s.bus.subscribe("ui.card", lambda e: seen.append(e.payload))
    tool = ShowCard()
    res = asyncio.run(tool.run(tool.Args(kind="bar", title="Screen time", labels=["Mon"], values=[3], unit="h"),
                               ToolContext(services=s)))
    assert res.ok and seen == [{"kind": "bar", "title": "Screen time", "labels": ["Mon"], "values": [3.0], "unit": "h"}]
    msg = ShellServer._translate(object.__new__(ShellServer), "ui.card", seen[0])
    assert msg["t"] == "card" and msg["card"]["kind"] == "bar"
