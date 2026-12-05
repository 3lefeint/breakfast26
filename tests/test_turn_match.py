"""Legs, bull-off and teams of the turn games (breakfast/turn_match.py) and the sides in the stats."""

import pytest

from breakfast.stats import StatsDB
from breakfast.turn_match import MAX_LEGS, MAX_SIDES, SideOrder, make_sides, side_name


def test_sides_are_one_per_player_without_teams():
    assert make_sides(["anna", "ben"]) == [["anna"], ["ben"]]


def test_teams_need_equal_sizes():
    with pytest.raises(ValueError):
        make_sides([], [["anna", "ben"], ["carl"]])


def test_teams_need_two_and_no_player_twice():
    with pytest.raises(ValueError):
        make_sides([], [["anna", "ben"]])
    with pytest.raises(ValueError):
        make_sides([], [["anna", "ben"], ["anna", "carl"]])
    with pytest.raises(ValueError):
        make_sides(["anna", "anna"])


def test_side_name_joins_the_team():
    assert side_name(["anna", "ben"]) == "anna & ben"
    assert side_name(["anna"]) == "anna"


def test_limits():
    with pytest.raises(ValueError):
        SideOrder([["a"], ["b"]], legs=MAX_LEGS + 1)
    with pytest.raises(ValueError):
        SideOrder([[str(i)] for i in range(MAX_SIDES + 1)])


def test_team_players_alternate_and_keep_their_rotation():
    order = SideOrder([["anna", "ben"], ["carl", "tom"]], legs=2)
    seen = []
    for _ in range(4):
        seen.append(order.player_up)
        order.turn_done()
    assert seen == ["anna", "carl", "ben", "tom"]
    order.turn_done()                       # anna plays the last turn of the leg ...
    assert order.leg_won(0) is False        # ... and her team wins it
    # The other team starts leg 2, with the player after the one who threw last for it.
    assert order.leg == 2
    assert order.player_up == "carl"
    order.turn_done()
    assert order.player_up == "ben"


def test_start_alternates_per_leg_and_match_ends_at_legs():
    order = SideOrder([["anna"], ["ben"], ["carl"]], legs=2)
    assert order.player_up == "anna"
    assert order.leg_won(1) is False
    assert order.player_up == "ben"
    assert order.leg_won(1) is True
    assert order.winner == 1
    assert order.legs_won == [0, 2, 0]


def test_bull_off_sets_the_order_by_distance():
    order = SideOrder([["anna"], ["ben"], ["carl"]], bull_off=True)
    assert order.phase == "bull_off"
    assert order.player_up == "anna"
    assert order.bull_off_dart(0.5) == "next"
    assert order.player_up == "ben"
    assert order.bull_off_dart(0.1) == "next"
    assert order.bull_off_dart(0.3) == "done"
    assert order.phase == "playing"
    assert [order.sides[s][0] for s in order.order] == ["ben", "carl", "anna"]
    assert order.player_up == "ben"


def test_bull_off_tie_throws_again():
    order = SideOrder([["anna"], ["ben"], ["carl"]], bull_off=True)
    order.bull_off_dart(0.2)
    order.bull_off_dart(0.2)
    assert order.bull_off_dart(0.9) == "tie"
    assert order.player_up == "anna"         # anna and ben throw again for the first place
    order.bull_off_dart(0.4)
    assert order.bull_off_dart(0.1) == "done"
    assert [order.sides[s][0] for s in order.order] == ["ben", "anna", "carl"]


def test_bull_off_with_teams_is_thrown_by_the_player_up():
    order = SideOrder([["anna", "ben"], ["carl", "tom"]], bull_off=True)
    assert order.player_up == "anna"
    order.bull_off_dart(0.5)
    assert order.player_up == "carl"
    assert order.bull_off_dart(0.1) == "done"
    assert order.player_up == "carl"


def test_no_bull_off_for_one_side():
    assert SideOrder([["anna"]], bull_off=True).phase == "playing"


def test_state_round_trip():
    order = SideOrder([["anna", "ben"], ["carl", "tom"]], legs=3, bull_off=True)
    order.bull_off_dart(0.4)
    copy = SideOrder.from_state(order.state())
    assert copy.state() == order.state()
    assert copy.player_up == "carl"


def test_stats_keep_sides_and_team_wins_apart(tmp_path):
    db = StatsDB(str(tmp_path / "stats.db"))
    db.open_match("m1", "Cricket", 0)
    db.record_sides("m1", [["anna", "ben"], ["carl", "tom"]])
    db.record_side_results("m1", [2, 1], 0)
    db.close_match("m1")
    db.open_match("m2", "Cricket", 0)
    db.record_sides("m2", [["anna"], ["carl"]])
    db.record_side_results("m2", [1, 0], 0)
    db.close_match("m2")
    assert db.match_sides("m1") == [{"players": ["anna", "ben"], "legs_won": 2, "won": 1},
                                    {"players": ["carl", "tom"], "legs_won": 1, "won": 0}]
    assert db.team_wins() == {"anna": 1, "ben": 1}
    db.record_side_results("m1", [2, 1], None)
    assert db.match_sides("m1")[0]["won"] is None
