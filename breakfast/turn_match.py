"""Legs, bull-off and teams for the turn games (`turn_game.TurnGame`), shared so that every game can use them.

A match is played between *sides*: a side is one player, or a team of players. Teams have equal sizes and their
players take turns: with teams A and B the order is A1, B1, A2, B2. Each side keeps its own rotation across legs, so
the player who throws next for a side is the one after the player who threw last for it, also in a new leg.

The match goes to the first side that wins `legs` legs. The side that starts a leg alternates from leg to leg.

The order of the sides is the order they were given ("Random order" shuffles them before) or is set by a bull-off:
one player of every side throws one dart at the bull, the closest side starts and the others follow by distance;
sides tied for a place throw again for it.

`SideOrder` only keeps this state; the game decides what a dart does and when a leg is won. Its state is plain data
(`state()`, `load()`), so that the game can put it into its undo history and into the saved match.
"""

import copy

MAX_LEGS = 25
MAX_SIDES = 8
TIE = 1e-9          # bull-off distances closer than this are a tie, as in X01


def make_sides(players, teams=None):
    """The sides of a match: one per player, or the teams. *teams*: a list of teams, each a list of names. Raises
    ValueError for teams that cannot be played (fewer than two, of different sizes, a player twice)."""
    if not teams:
        players = [str(p) for p in players]
        if len(set(players)) != len(players):
            raise ValueError("a player can only play once")
        return [[p] for p in players]
    teams = [[str(p) for p in team] for team in teams]
    if len(teams) < 2:
        raise ValueError("need at least 2 teams")
    if any(not team for team in teams):
        raise ValueError("a team needs at least one player")
    if len({len(team) for team in teams}) != 1:
        raise ValueError("all teams need the same number of players")
    names = [p for team in teams for p in team]
    if len(set(names)) != len(names):
        raise ValueError("a player can only play once")
    return teams


def side_name(side):
    """What a side is called on the screens: the player, or the players of the team joined by ' & '."""
    return " & ".join(side)


class SideOrder:
    """Who throws, the legs won and the bull-off of a match between sides."""

    def __init__(self, sides, legs=1, bull_off=False):
        if not 1 <= int(legs) <= MAX_LEGS:
            raise ValueError(f"legs to win have to be between 1 and {MAX_LEGS}")
        if len(sides) > MAX_SIDES:
            raise ValueError(f"at most {MAX_SIDES} players or teams")
        self.sides = [list(s) for s in sides]
        self.legs = int(legs)
        self.bull_off = bool(bull_off) and len(sides) > 1
        n = len(self.sides)
        self.order = list(range(n))       # the sides in throwing order, as indexes into `sides`
        self.leg = 1
        self.leg_start = 0                # the place in `order` of the side that starts the leg
        self.legs_won = [0] * n
        self.next_in_side = [0] * n       # per side: the player of the side who throws its next turn
        self.at = 0                       # the place in `order` of the side that is up
        self.winner = None                # the side that won the match
        self.phase = "bull_off" if self.bull_off else "playing"
        self._bo = {"todo": [list(range(n))], "final": [], "dist": {}}

    @property
    def is_team(self):
        return any(len(s) > 1 for s in self.sides)

    @property
    def side_up(self):
        """The index of the side that throws now (in the bull-off: the side whose player throws at the bull)."""
        if self.phase == "bull_off":
            group = self._bo["todo"][0]
            return next(s for s in group if str(s) not in self._bo["dist"])
        return self.order[self.at]

    @property
    def player_up(self):
        side = self.side_up
        return self.sides[side][self.next_in_side[side] % len(self.sides[side])]

    def side_of(self, player):
        return next((i for i, s in enumerate(self.sides) if player in s), None)

    def players(self):
        """Every player, in the order of the sides and their places in it."""
        return [p for s in self.sides for p in s]

    # ── the bull-off ─────────────────────────────────────────────────────────

    def bull_off_dart(self, distance):
        """The player of the side that is up threw at the bull, *distance* from the center. Returns what follows:
        "next" (another side throws), "tie" (sides tied for a place throw again), or "done" (the order is set)."""
        bo = self._bo
        bo["dist"][str(self.side_up)] = float(distance)
        group = bo["todo"][0]
        if any(str(s) not in bo["dist"] for s in group):
            return "next"
        split = []
        for s in sorted(group, key=lambda s: bo["dist"][str(s)]):
            if split and abs(bo["dist"][str(split[-1][0])] - bo["dist"][str(s)]) < TIE:
                split[-1].append(s)
            else:
                split.append([s])
        bo["todo"][0:1] = split
        tie = any(len(g) > 1 for g in split)
        for g in split:
            if len(g) > 1:
                for s in g:
                    del bo["dist"][str(s)]          # they throw again
        while bo["todo"] and len(bo["todo"][0]) == 1:
            bo["final"].append(bo["todo"].pop(0)[0])
        if bo["todo"]:
            return "tie" if tie else "next"
        self.order = list(bo["final"])
        self.phase = "playing"
        self.leg_start = self.at = 0
        return "done"

    def bull_off_distance(self, side):
        """The distance of a side's dart at the bull, None when it has not thrown (or throws again)."""
        return self._bo["dist"].get(str(side))

    # ── turns and legs ───────────────────────────────────────────────────────

    def turn_done(self):
        """The side that is up played its turn: its next player throws its next turn, and the next side is up."""
        side = self.side_up
        self.next_in_side[side] = (self.next_in_side[side] + 1) % len(self.sides[side])
        self.at = (self.at + 1) % len(self.order)

    def leg_won(self, side):
        """*side* won the leg (after `turn_done()` of its last turn). Returns True when that won the match; otherwise
        the next leg begins, started by the next side in the order."""
        self.legs_won[side] += 1
        if self.legs_won[side] >= self.legs:
            self.winner = side
            return True
        self.leg += 1
        self.leg_start = (self.leg_start + 1) % len(self.order)
        self.at = self.leg_start
        return False

    def turns_per_round(self):
        return len(self.order)

    # ── saving ───────────────────────────────────────────────────────────────

    def state(self):
        return copy.deepcopy({"sides": self.sides, "legs": self.legs, "bull_off": self.bull_off, "order": self.order,
                              "leg": self.leg, "leg_start": self.leg_start, "legs_won": self.legs_won,
                              "next_in_side": self.next_in_side, "at": self.at, "winner": self.winner,
                              "phase": self.phase, "bo": self._bo})

    def load(self, st):
        st = copy.deepcopy(st)
        self.sides, self.legs, self.bull_off = st["sides"], st["legs"], st["bull_off"]
        self.order, self.leg, self.leg_start = st["order"], st["leg"], st["leg_start"]
        self.legs_won, self.next_in_side, self.at = st["legs_won"], st["next_in_side"], st["at"]
        self.winner, self.phase, self._bo = st["winner"], st["phase"], st["bo"]

    @classmethod
    def from_state(cls, st):
        order = cls(st["sides"], legs=st["legs"])
        order.load(st)
        return order
