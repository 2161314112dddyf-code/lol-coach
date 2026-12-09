"""Safety contract for run_review_agent.scoped_sequence (previously untested).

The function must refuse cross-replay/cross-team/cross-player sequences and
non-increasing timestamps before any frame is fed to the model.
"""
import pytest

import scripts.run_review_agent as agent


def _bundle(source="a" * 64, build="16.22.836.1077", team=100,
            player="0x1", at=10.0, frame_id="frame"):
    frame = dict(frame_id=frame_id,
                 decision=dict(build=build, observer_team_id=team,
                               player_entity_id=player, at_seconds=at))
    return dict(source=source, frame=frame)


@pytest.fixture
def bundles(monkeypatch):
    state = {}

    def read(path):
        return state[path]

    monkeypatch.setattr(agent, "read_bundle", read)
    monkeypatch.setattr(agent, "_check_bundle", lambda bundle: bundle["frame"])
    monkeypatch.setattr(agent, "_source", lambda bundle: bundle["source"])
    return state


def test_scoped_sequence_accepts_same_scope_with_increasing_time(bundles):
    bundles.update({"a": _bundle(at=10.0), "b": _bundle(at=20.0)})
    out = list(agent.scoped_sequence(["a", "b"]))
    assert [b["frame"]["decision"]["at_seconds"] for b in out] == [10.0, 20.0]


def test_scoped_sequence_rejects_non_increasing_time(bundles):
    bundles.update({"a": _bundle(at=10.0), "b": _bundle(at=10.0)})
    gen = agent.scoped_sequence(["a", "b"])
    next(gen)
    with pytest.raises(ValueError, match="increasing_time"):
        next(gen)


def test_scoped_sequence_rejects_scope_change(bundles):
    for field, changed in (
        ("source", _bundle(source="b" * 64, at=20.0)),
        ("build", _bundle(build="16.20.824.8524", at=20.0)),
        ("observer_team_id", _bundle(team=200, at=20.0)),
        ("player_entity_id", _bundle(player="0x2", at=20.0)),
    ):
        bundles.update({"a": _bundle(at=10.0), "b": changed})
        gen = agent.scoped_sequence(["a", "b"])
        next(gen)
        with pytest.raises(ValueError, match="same_replay_team_player_and_increasing_time"):
            next(gen)
