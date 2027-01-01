import pytest

from harmonizer.engine import default_rules
from harmonizer.lookahead import Lookahead, likely_next
from harmonizer.rules import HardRule
from harmonizer.types import Chord, Key
from tests.harmonizer.helpers import C, TABLE, ctx


def test_leading_note_expects_tonic():
    assert likely_next(C, 71)[0] == (72, 0.8)


@pytest.mark.parametrize("key,note", [(C, 72), (C, 71), (Key(9, "minor"), 69), (C, 73)])
def test_weights_sum_to_one(key, note):
    assert sum(weight for _, weight in likely_next(key, note)) == pytest.approx(1)


def test_steps_are_scale_steps():
    assert [n for n, _ in likely_next(C, 72)[:3]] == [74, 71, 72]


def test_dead_end_scores_lower():
    class RejectAfterIII(HardRule):
        def check(self, context, candidate):
            return context.previous is None or context.previous.function != "III"

    rule = Lookahead(TABLE, [RejectAfterIII()])
    assert rule.score(ctx(None, 76), Chord("III", 40, (55, 59, 71), 76)) == 0
    assert rule.score(ctx(None, 76), Chord("T", 48, (64, 67, 72), 76)) > 0.5


def test_default_rules_look_ahead():
    assert any(isinstance(p, Lookahead) for p in default_rules(TABLE).preferences)
