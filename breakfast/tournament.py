"""X01 tournaments: single elimination, played with the X01 mode of Breakfast.

The bracket is rounded up to the next power of two. A seat without a player is a bye: the player facing it moves on
without a match. Every tournament has one start score and in/out mode and a number of legs to win per round. After a
match is won the TV shows the winner and how the bracket moves on (`intro`, a few seconds; the scene trigger
`tournament.advanced` fires with it), then its result waits for half a minute (so it can still be undone or corrected), then the next open pairing
starts by itself (unless the automatic start is switched off); the result of the last match waits until it is taken over by hand. Any open
pairing can be chosen as the next match instead. A player who is absent gives a walkover: the other one moves on
without a match, and it can be taken back until that player's next match starts.

A tournament can be played for a prize pot split in percent over up to three places: 1st and 2nd are the winner and the
loser of the final, 3rd is the winner of a third-place match between the two losing semifinalists. That match is added
to the last round (as its second match) only when three places pay; the tournament ends when the final and it are decided.
A player who gives a semifinal walkover does not play for 3rd: the loser of the other semifinal takes it without a match.

A tournament can be paused between its matches: it then frees the board for every other game and waits, stored as
`paused`, until it is resumed. Several tournaments can be paused at the same time; only one runs. Bracket and progress
are stored in `stats.db`, so a tournament survives a restart of the backend (a match that was running does not: its
pairing is played again).

A tournament can start with a group stage: the players are drawn into groups of 3 to 6, everyone plays everyone in
their group (over its own number of legs), and the best 1 or 2 of each group move on into the knockout bracket. The
seats of the bracket are fixed when the tournament starts, as places of the groups ("1st of group A"): the group
winners take the seeded seats in group order, so byes go to them, and the runners-up cross over (1st A against 2nd B,
1st B against 2nd A, ...), each as far as possible from the winner of its own group. The group table ranks by wins, then leg difference, then the wins among the players who are still
level, then the 3-dart average over the group matches. Players still level after that play one deciding leg, all of
them together, when it matters (who moves on, or 1st and 2nd of the group): the winner takes the best of their places,
and the rest play another one while it still matters; otherwise the order of the draw decides. A walkover counts as a
win by the legs to win to nil and in no average.

`Bracket` is the plain logic (draw, seats, rounds, winners), `GroupStage` that of the groups. `TournamentController`
plays them: it starts one match at a time through the X01 controller, learns how the match ended from the callback of
the game, and stores the progress. A match is addressed as (round, index) in the bracket and as ("g", group, index) in
the group stage; the screens get {"round", "index"} and {"group", "index"}.
"""

import logging
import math
import random
import threading
import uuid
from datetime import datetime, timezone

from . import x01_game

log = logging.getLogger(__name__)

MIN_PLAYERS = 2
MAX_PLACES = 3                  # paying places: 1st, 2nd and the winner of the third-place match
MIN_PLAYERS_THIRD = 4           # fewer players leave a semifinal with a bye: no third-place match
MAX_POT = 10_000_000
MAX_CURRENCY = 12
NEXT_MATCH_DELAY_S = 30         # how long the result of a match waits before the next one starts
INTRO_S = 5                     # the winner overlay and the move in the bracket on the TV; the countdown waits for it
GROUP_MIN, GROUP_MAX = 3, 6     # players per group
ADVANCE_CHOICES = (1, 2)        # players per group who move on into the knockout bracket
DECIDER_LEGS = 1                # a deciding leg between players who are level on everything
UNDECIDED, ABSENT = 1_000, 2_000    # table sort keys: not split by a deciding leg / absent from one


def bracket_size(players):
    """The number of seats: the next power of two."""
    size = 2
    while size < players:
        size *= 2
    return size


def round_count(size):
    return int(math.log2(size))


def draw(players, rng=None):
    """Random seats for the players, byes included. Seats 2k and 2k+1 face each other in the first round. The byes
    are placed in different pairs, so no bye faces a bye."""
    players = list(players)
    n = len(players)
    if n < MIN_PLAYERS:
        raise ValueError(f"a tournament needs at least {MIN_PLAYERS} players")
    rng = rng or random.Random()
    size = bracket_size(n)
    byes = size - n
    seats = [None] * size
    bye_seats = set()
    for pair in rng.sample(range(size // 2), byes):
        bye_seats.add(pair * 2 + rng.randint(0, 1))
    free = [i for i in range(size) if i not in bye_seats]
    shuffled = players[:]
    rng.shuffle(shuffled)
    for seat, name in zip(free, shuffled):
        seats[seat] = name
    return seats


def validate_seats(seats):
    """The players of a list of seats. Raises ValueError when it cannot be played."""
    size = len(seats)
    if size < 2 or size & (size - 1):
        raise ValueError("the seats have to be a power of two")
    names = [s for s in seats if s]
    if len(names) < MIN_PLAYERS:
        raise ValueError(f"a tournament needs at least {MIN_PLAYERS} players")
    if len({n.lower() for n in names}) != len(names):
        raise ValueError("a player can only play once")
    for k in range(0, size, 2):
        if not seats[k] and not seats[k + 1]:
            raise ValueError("a bye cannot face a bye")
    if size != bracket_size(len(names)):
        raise ValueError("the seats have to match the number of players")
    return names


def validate_rules(start, in_mode, out_mode, legs_by_round, rounds, max_rounds=None):
    if not x01_game.MIN_START <= int(start) <= x01_game.MAX_START:
        raise ValueError(f"the start score has to be between {x01_game.MIN_START} and {x01_game.MAX_START}")
    if in_mode not in x01_game.IN_MODES or out_mode not in x01_game.OUT_MODES:
        raise ValueError("in and out mode have to be straight, double or master")
    if len(legs_by_round) != rounds:
        raise ValueError(f"the legs to win are needed for {rounds} rounds")
    if any(not 1 <= int(n) <= x01_game.MAX_LEGS for n in legs_by_round):
        raise ValueError(f"legs to win have to be between 1 and {x01_game.MAX_LEGS}")
    if max_rounds is not None and not 1 <= int(max_rounds) <= x01_game.MAX_ROUNDS:
        raise ValueError(f"max rounds have to be between 1 and {x01_game.MAX_ROUNDS}")


def validate_prize(prize, players):
    """The prize settings {pot, currency, split} in a clean form, or None for a tournament without prize money. *split*
    is the percent per paying place, 1st first. Raises ValueError for settings that cannot be used."""
    if not prize:
        return None
    try:
        pot = int(prize.get("pot"))
        split = [int(p) for p in prize.get("split") or []]
    except (TypeError, ValueError):
        raise ValueError("the prize pot and the split have to be whole numbers") from None
    currency = str(prize.get("currency") or "").strip()[:MAX_CURRENCY]
    if not 1 <= pot <= MAX_POT:
        raise ValueError("the prize pot has to be at least 1")
    if not 1 <= len(split) <= MAX_PLACES:
        raise ValueError(f"between 1 and {MAX_PLACES} places can be paid")
    if any(p < 1 for p in split) or sum(split) != 100:
        raise ValueError("the split has to add up to 100 %")
    if len(split) == 3 and players < MIN_PLAYERS_THIRD:
        raise ValueError("a third place needs at least four players")
    return {"pot": pot, "currency": currency, "split": split}


def prize_amounts(prize):
    """The amount per paying place in whole units: each share rounded down, the remainder goes to 1st so the amounts
    add up to the pot. None without prize money."""
    if not prize:
        return None
    amounts = [prize["pot"] * p // 100 for p in prize["split"]]
    amounts[0] += prize["pot"] - sum(amounts)
    return amounts


def group_name(g):
    return chr(ord("A") + g)


def group_counts(players):
    """The numbers of groups this many players can be split into, with 3 to 6 players in every group."""
    return [g for g in range(1, players // GROUP_MIN + 1)
            if players // g >= GROUP_MIN and -(-players // g) <= GROUP_MAX]


def draw_groups(players, count, rng=None):
    """The players drawn at random into *count* groups, as evenly as possible."""
    players = list(players)
    if count not in group_counts(len(players)):
        raise ValueError(f"{len(players)} players cannot be split into {count} groups of {GROUP_MIN} to {GROUP_MAX}")
    rng = rng or random.Random()
    rng.shuffle(players)
    groups = [[] for _ in range(count)]
    for k, name in enumerate(players):
        groups[k % count].append(name)
    return groups


def validate_groups(groups, advance):
    """The players of the groups. Raises ValueError when they cannot be played."""
    if advance not in ADVANCE_CHOICES:
        raise ValueError("1 or 2 players per group can move on")
    if not groups:
        raise ValueError("a group stage needs at least one group")
    if any(not GROUP_MIN <= len(g) <= GROUP_MAX for g in groups):
        raise ValueError(f"a group has {GROUP_MIN} to {GROUP_MAX} players")
    names = [n for g in groups for n in g]
    if any(not n for n in names):
        raise ValueError("a group cannot have an empty seat")
    if len({n.lower() for n in names}) != len(names):
        raise ValueError("a player can only play once")
    if len(groups) * advance < MIN_PLAYERS:
        raise ValueError("at least two players have to move on into the knockout round")
    return names


def seed_positions(size):
    """The seat of every seed in a bracket of *size* seats, seed 1 first: 1 and 2 meet only in the final, 1 to 4 only
    in the semifinals, and so on; seed k faces seed size + 1 - k in the first round."""
    order = [1]
    while len(order) < size:
        n = len(order) * 2
        order = [s for k in order for s in (k, n + 1 - k)]
    seats = [0] * size
    for seat, seed in enumerate(order):
        seats[seed - 1] = seat
    return seats


def _meets(a, b):
    """The round (0 = first) in which the players on seats *a* and *b* can meet."""
    return (a ^ b).bit_length() - 1


def seed_layout(count, advance, rng=None):
    """The seats of the knockout bracket as group places, None for a bye: {"group", "place"} with place 1 or 2. Fixed,
    no draw: the group winners take seeds 1 to *count* in group order (byes face the first seeds). With two moving on
    the runners-up cross over: groups pair up (A with B, C with D, ...) and the winner of one faces the runner-up of
    the other in the first round where the bracket allows it; any runner-up left is placed so that it meets its own
    group winner as late as possible. *rng* is not used (kept for callers that pass one)."""
    size = bracket_size(count * advance)
    seat_of = seed_positions(size)
    seats = [None] * size
    for g in range(count):
        seats[seat_of[g]] = {"group": g, "place": 1}
    if advance == 2:
        home = {g: seat_of[g] for g in range(count)}
        free = [seat_of[count + k] for k in range(count)]
        partner = {g: g ^ 1 for g in range(count) if g ^ 1 < count}
        crossed = {}
        for seat in free:
            opp = seat ^ 1                                       # the seat it faces in the first round
            winner = next((g for g, s in home.items() if s == opp), None)
            if winner is not None and winner in partner and partner[winner] not in crossed:
                crossed[partner[winner]] = seat
        rest_groups = [g for g in range(count) if g not in crossed]
        rest_seats = [seat for seat in free if seat not in crossed.values()]
        # best[mask] = (sum of the meeting rounds, assignment) for the first groups of rest_groups on the seats in mask
        best = {0: (0, [])}
        for g in rest_groups:
            nxt = {}
            for mask, (score, assigned) in best.items():
                for j, seat in enumerate(rest_seats):
                    if mask & (1 << j):
                        continue
                    cand = (score + _meets(home[g], seat), assigned + [seat])
                    key = mask | (1 << j)
                    if key not in nxt or cand[0] > nxt[key][0]:
                        nxt[key] = cand
            best = nxt
        crossed.update(zip(rest_groups, best[(1 << len(rest_seats)) - 1][1]))
        for g, seat in crossed.items():
            seats[seat] = {"group": g, "place": 2}
    return seats


def validate_seeds(seeds, count, advance):
    """Seeds as `seed_layout` makes them, checked against the groups. Raises ValueError when they do not fit."""
    size = bracket_size(count * advance)
    if not isinstance(seeds, list) or len(seeds) != size:
        raise ValueError("the knockout seats do not match the groups")
    found = []
    for s in seeds:
        if s is None:
            continue
        try:
            found.append((int(s["group"]), int(s["place"])))
        except (KeyError, TypeError, ValueError):
            raise ValueError("the knockout seats do not match the groups") from None
    if sorted(found) != sorted((g, p) for g in range(count) for p in range(1, advance + 1)):
        raise ValueError("the knockout seats do not match the groups")
    for k in range(0, size, 2):
        if seeds[k] is None and seeds[k + 1] is None:
            raise ValueError("a bye cannot face a bye")
    return [None if s is None else {"group": int(s["group"]), "place": int(s["place"])} for s in seeds]


def round_robin(n):
    """The pairings of everyone against everyone among n players, by round (circle method): a list of rounds, each a
    list of (i, j) index pairs."""
    seats = list(range(n)) + ([None] if n % 2 else [])
    m = len(seats)
    rounds = []
    for _ in range(m - 1):
        pairs = [(seats[k], seats[m - 1 - k]) for k in range(m // 2)]
        rounds.append([(a, b) if a < b else (b, a) for a, b in pairs if a is not None and b is not None])
        seats = [seats[0], seats[-1]] + seats[1:-1]
    return rounds


class GroupStage:
    """The groups of a tournament. `groups` are the names per group in the order of the draw; `matches[g]` the matches
    of group g, each {a, b, round, winner, walkover, match_id, legs, stats}: round is the round of the group schedule,
    legs {name: legs won}, stats {name: {avg3, darts}} of a match that was played. `legs` is the number of legs to win
    in every group match, `advance` how many per group move on.

    A deciding leg is a match of the group too, after its schedule, with `decider` True and `players` (all who play
    it; a and b are its first two), `out` (the players who were absent: they rank last among the level ones, the one absent first lowest). It is
    added by itself once every other match of the group is decided and players level on everything stand across a
    place that matters. `announced` are the players a scene was fired for as sure to move on."""

    def __init__(self, groups, legs, advance, matches=None, announced=None):
        self.groups = [list(g) for g in groups]
        self.legs = int(legs)
        self.advance = int(advance)
        self.announced = list(announced or [])
        if matches is None:
            matches = []
            for names in self.groups:
                found = []
                for rnd, pairs in enumerate(round_robin(len(names))):
                    for a, b in pairs:
                        found.append({"a": names[a], "b": names[b], "round": rnd, "winner": None, "walkover": None,
                                      "match_id": None, "legs": None, "stats": None})
                matches.append(found)
        self.matches = matches

    def _order(self):
        """(group, index) of every match in the order they are played: round by round, group by group."""
        keys = [(m["round"], g, i) for g, found in enumerate(self.matches) for i, m in enumerate(found)]
        return [(g, i) for _, g, i in sorted(keys)]

    def open_matches(self):
        return [(g, i) for g, i in self._order() if not self.matches[g][i]["winner"]]

    @property
    def done(self):
        return not self.open_matches()

    def _check(self, g, i):
        if not (0 <= g < len(self.matches) and 0 <= i < len(self.matches[g])):
            raise ValueError("no such group match")
        return self.matches[g][i]

    @staticmethod
    def players_of(match):
        """The players of a match: both of a group match, those still in a deciding leg."""
        return list(match["players"]) if match.get("decider") else [match["a"], match["b"]]

    def legs_of(self, g, i):
        return DECIDER_LEGS if self.matches[g][i].get("decider") else self.legs

    def record(self, g, i, winner, match_id=None, legs=None, stats=None):
        match = self._check(g, i)
        if winner not in self.players_of(match) or match["winner"]:
            raise ValueError("not a match to record that winner for")
        match.update(winner=winner, match_id=match_id, legs=legs, stats=stats, walkover=None)
        self._settle(g)

    def walkover(self, g, i, absent):
        """*absent* does not come. In a group match the other one wins; in a deciding leg the absent player ranks
        last among the level ones and the others play it without them (the last one left wins it)."""
        match = self._check(g, i)
        if match["winner"]:
            raise ValueError("not a match that can be given as a walkover")
        if absent not in self.players_of(match):
            raise ValueError("the absent player is not in that match")
        if match.get("decider"):
            left = [n for n in match["players"] if n != absent]
            match["out"] = list(match.get("out") or []) + [absent]
            match.update(players=left, a=left[0], b=left[1] if len(left) > 1 else None)
            if len(left) == 1:
                match.update(winner=left[0], walkover=absent)
        else:
            winner = match["b"] if absent == match["a"] else match["a"]
            match.update(winner=winner, walkover=absent, legs={winner: self.legs, absent: 0}, match_id=None, stats=None)
        self._settle(g)

    def can_undo_walkover(self, g, i):
        """A walkover can be taken back until the group stage is over (the bracket is filled then), and not once a
        deciding leg of its group has been started; one in a deciding leg cannot be taken back."""
        if not (0 <= g < len(self.matches) and 0 <= i < len(self.matches[g])):
            return False
        match = self.matches[g][i]
        if match.get("decider") or not match["walkover"] or self.done:
            return False
        return not any(m["winner"] or m["match_id"] or m.get("out") for m in self.matches[g] if m.get("decider"))

    def undo_walkover(self, g, i):
        if not self.can_undo_walkover(g, i):
            raise ValueError("the walkover cannot be undone any more")
        self.matches[g][i].update(winner=None, walkover=None, legs=None)
        self.matches[g] = [m for m in self.matches[g] if not m.get("decider")]   # none of them started (see above)

    def _settle(self, g):
        """Add a deciding leg to group g when all its matches are decided and players level on everything stand
        across a place that matters (1st/2nd, or the last place that moves on)."""
        if any(not m["winner"] for m in self.matches[g]):
            return
        found = self._level_to_decide(g)
        if found:
            last = max(m["round"] for m in self.matches[g])
            self.matches[g].append({"a": found[0], "b": found[1], "players": found, "out": [], "decider": True,
                                    "round": last + 1, "winner": None, "walkover": None, "match_id": None,
                                    "legs": None, "stats": None})
            log.info("Group %s: deciding leg between %s", group_name(g), ", ".join(found))

    def _level_to_decide(self, g):
        """The players (in table order) who are level on everything, not yet split by a deciding leg, and stand
        across a place that matters; None when there are none."""
        ranked = self._ranked(g)
        cuts = {c for c in (1, self.advance) if c < len(ranked)}
        k = 0
        while k < len(ranked):
            j = k
            while (j + 1 < len(ranked) and ranked[j + 1]["_key"] == ranked[k]["_key"]
                   and ranked[k]["_dec"] == ranked[j + 1]["_dec"] == UNDECIDED):
                j += 1
            # places k+1 .. j+1 are level; a cut c lies between place c and c+1
            if j > k and any(k + 1 <= c < j + 1 for c in cuts):
                return [r["name"] for r in ranked[k:j + 1]]
            k = j + 1
        return None

    def complete(self, g):
        """Group g is decided: every match and deciding leg is, and no deciding leg is still needed."""
        return all(m["winner"] for m in self.matches[g]) and not self._level_to_decide(g)

    def through(self, g):
        """The players of group g who are sure to move on: once the group is complete, those on the places that move
        on; before, a player whom fewer than `advance` others can still reach on wins."""
        names = self.groups[g]
        if self.complete(g):
            return {r["name"] for r in self.table(g)[:self.advance]}
        wins = {n: 0 for n in names}
        left = {n: 0 for n in names}
        for m in self.matches[g]:
            if m.get("decider"):
                continue
            if m["winner"]:
                wins[m["winner"]] += 1
            else:
                left[m["a"]] += 1
                left[m["b"]] += 1
        return {n for n in names
                if sum(1 for o in names if o != n and wins[o] + left[o] >= wins[n]) < self.advance}

    def table(self, g):
        """The table of group g, best first: {name, played, won, lost, legs_for, legs_against, diff, avg3}."""
        ranked = self._ranked(g)
        for row in ranked:
            del row["_key"], row["_dec"]
        return ranked

    def table_with(self, g, i, winner, legs=None, stats=None):
        """The table of group g as if match i were already recorded with this result. Nothing is changed."""
        matches = list(self.matches)
        matches[g] = [dict(m, winner=winner, legs=legs, stats=stats) if k == i else m for k, m in enumerate(matches[g])]
        return GroupStage(self.groups, self.legs, self.advance, matches=matches).table(g)

    def _ranked(self, g):
        """The table with the internal sort keys: `_key` (wins, leg difference, wins among the level, average) and
        `_dec` (the place won in a deciding leg, UNDECIDED when none decided it)."""
        names = self.groups[g]
        rows = {n: {"name": n, "played": 0, "won": 0, "lost": 0, "legs_for": 0, "legs_against": 0,
                    "score": 0.0, "darts": 0} for n in names}
        decided = [m for m in self.matches[g] if m["winner"] and not m.get("decider")]
        for m in decided:
            for me, other in ((m["a"], m["b"]), (m["b"], m["a"])):
                row = rows[me]
                row["played"] += 1
                row["won" if m["winner"] == me else "lost"] += 1
                legs = m["legs"] or {}
                row["legs_for"] += legs.get(me, 0)
                row["legs_against"] += legs.get(other, 0)
                st = (m.get("stats") or {}).get(me)
                if st and st.get("darts"):
                    row["score"] += st["avg3"] * st["darts"] / 3
                    row["darts"] += st["darts"]
        for row in rows.values():
            row["diff"] = row["legs_for"] - row["legs_against"]
            row["avg3"] = round(row["score"] / row["darts"] * 3, 1) if row["darts"] else 0.0
        # Wins among the players who are level on wins and leg difference.
        level = {}
        for row in rows.values():
            level.setdefault((row["won"], row["diff"]), set()).add(row["name"])
        for row in rows.values():
            tied = level[(row["won"], row["diff"])]
            row["h2h"] = sum(1 for m in decided if m["winner"] == row["name"] and m["a"] in tied and m["b"] in tied)
        dec = {}
        for k, m in enumerate(m for m in self.matches[g] if m.get("decider")):
            if m["winner"]:
                dec[m["winner"]] = k
            out = m.get("out") or []
            for n, name in enumerate(out):
                dec[name] = ABSENT + 100 * k + len(out) - n        # absent later ranks above absent earlier
        for row in rows.values():
            row["_key"] = (row["won"], row["diff"], row["h2h"], row["avg3"])
            row["_dec"] = dec.get(row["name"], UNDECIDED)
        ranked = sorted(rows.values(), key=lambda r: (-r["won"], -r["diff"], -r["h2h"], -r["avg3"], r["_dec"],
                                                      names.index(r["name"])))
        for row in ranked:
            del row["score"], row["darts"], row["h2h"]
        return ranked

    def qualified(self, g, place):
        """The name on *place* (1-based) of group g; only once the group stage is over."""
        return self.table(g)[place - 1]["name"] if self.done else None

    def to_dict(self):
        return {"groups": [list(g) for g in self.groups], "legs": self.legs, "advance": self.advance,
                "announced": list(self.announced),
                "matches": [[dict(m, legs=dict(m["legs"]) if m["legs"] else None,
                                  **({"players": list(m["players"]), "out": list(m.get("out") or [])}
                                     if m.get("decider") else {}))
                             for m in found] for found in self.matches]}

    @classmethod
    def from_dict(cls, data):
        return cls(data["groups"], data["legs"], data["advance"], matches=data["matches"],
                   announced=data.get("announced"))


def _key_json(key):
    """A match address for the screens."""
    if key is None:
        return None
    return {"group": key[1], "index": key[2]} if len(key) == 3 else {"round": key[0], "index": key[1]}


def summary(row, stats_db):
    """The summary of a stored tournament: places and prize money, the figures of every player over the matches
    played (group matches included, a deciding leg only in the figures; a walkover and a bye count in none of them; a
    player who played none has `figures` None), the walkovers, the group tables, and the rounds for the bracket. *row* is the tournament as
    `StatsDB.get_tournament` returns it."""
    data = row["data"]
    config = data["config"]
    bracket = Bracket.from_dict(data["bracket"]) if data.get("bracket") else None
    stage = GroupStage.from_dict(data["groups"]) if data.get("groups") else None
    ko = [m for matches in bracket.rounds for m in matches] if bracket else []
    grp = [m for found in stage.matches for m in found] if stage else []
    played = [m for m in ko + grp if m["winner"] and m["match_id"] and not m.get("walkover") and not m.get("bye")]
    figures = stats_db.x01_figures([m["match_id"] for m in played]) if stats_db else {}
    places = bracket.places() if bracket else []
    players = [{"name": name, "bot": name in (config.get("bots") or {}),
                "place": places.index(name) + 1 if name in places else None,
                "played": sum(1 for m in played if not m.get("decider") and name in (m["a"], m["b"])),
                "won": sum(1 for m in played if not m.get("decider") and m["winner"] == name),
                "figures": figures.get(name)} for name in config["players"]]
    walkovers = []
    if stage:
        walkovers += [{"group": g, "index": i, "absent": m["walkover"], "winner": m["winner"]}
                      for g, found in enumerate(stage.matches) for i, m in enumerate(found) if m.get("walkover")]
    if bracket:
        walkovers += [{"round": r, "index": i, "absent": m["walkover"], "winner": m["winner"]}
                      for r, matches in enumerate(bracket.rounds) for i, m in enumerate(matches) if m.get("walkover")]
    return {"id": row["id"], "created_at": row["created_at"], "ended_at": row["ended_at"], "status": row["status"],
            "config": config, "winner": bracket.winner if bracket else None, "places": places,
            "prizes": prize_amounts(config.get("prize")), "players": players, "walkovers": walkovers,
            "groups": [{"name": group_name(g), "table": stage.table(g)} for g in range(len(stage.groups))] if stage else None,
            "rounds": bracket.to_dict()["rounds"] if bracket else []}


class Bracket:
    """The rounds of a tournament. Round 0 is made from the seats, each later round from the winners of the one
    before. A match is {a, b, winner, bye, walkover, match_id, legs}; a and b are names or None, walkover is the name
    of the player who was absent (None for a match that was played). Matches stored before walkovers existed have no
    walkover key.

    *third*: the last round gets a second match, the third-place match; the losers of the semifinals play it. It is
    addressed like any match, (last round, 1), and is played with the legs of the semifinals."""

    def __init__(self, seats, legs_by_round, rounds=None, third=False):
        validate_seats(seats)
        self.seats = list(seats)
        self.legs_by_round = [int(n) for n in legs_by_round]
        size = len(seats)
        if rounds is None:
            self.rounds = [[self._match() for _ in range(size >> (r + 1))] for r in range(round_count(size))]
            if third and len(self.rounds) >= 2:
                self.rounds[-1].append(self._match())
            for i, match in enumerate(self.rounds[0]):
                match["a"], match["b"] = seats[2 * i], seats[2 * i + 1]
            for i, match in enumerate(self.rounds[0]):
                if bool(match["a"]) != bool(match["b"]):          # a bye: the other player moves on
                    self._set_winner(0, i, match["a"] or match["b"], bye=True)
        else:
            self.rounds = rounds

    @staticmethod
    def _match():
        return {"a": None, "b": None, "winner": None, "bye": False, "walkover": None, "match_id": None, "legs": None}

    def legs_of(self, r, i):
        """The legs to win in match (r, i): those of its round; the third-place match those of the semifinals."""
        return self.legs_by_round[r - 1] if self.has_third and (r, i) == (len(self.rounds) - 1, 1) else self.legs_by_round[r]

    @property
    def has_third(self):
        return len(self.rounds) >= 2 and len(self.rounds[-1]) == 2

    @property
    def third(self):
        return self.rounds[-1][1] if self.has_third else None

    def _is_semi(self, r):
        return self.has_third and r == len(self.rounds) - 2

    def _set_winner(self, r, i, winner, bye=False, match_id=None, legs=None, walkover=None):
        match = self.rounds[r][i]
        match.update(winner=winner, bye=bye, match_id=match_id, legs=legs, walkover=walkover)
        side = "a" if i % 2 == 0 else "b"
        if r + 1 < len(self.rounds):
            self.rounds[r + 1][i // 2][side] = winner
        if self._is_semi(r):
            # a player who gave a semifinal walkover does not play for 3rd place
            self.third[side] = None if walkover else (match["b"] if winner == match["a"] else match["a"])
            self._settle_third()

    def third_direct(self):
        """3rd place is given without a match: a semifinal was decided by a walkover, so its loser does not play
        for it and the loser of the other semifinal takes 3rd."""
        return self.has_third and any(m.get("walkover") for m in self.rounds[-2])

    def _settle_third(self):
        """With a semifinal walkover, 3rd goes to the loser of the other semifinal as soon as that one is decided
        (marked as a bye: no match was played); taken back when that walkover is undone."""
        third = self.third
        if not self.third_direct() or self._third_void():
            if third["bye"]:
                third.update(winner=None, bye=False)
            return
        semis = self.rounds[-2]
        if all(m["winner"] for m in semis):
            losers = [third["a"], third["b"]]
            found = [x for x in losers if x]
            third.update(winner=found[0] if len(found) == 1 else None, bye=len(found) == 1)

    def _third_void(self):
        """3rd place cannot be given: a semifinal is decided without a second player (a bye), or both semifinals
        by walkovers."""
        semis = self.rounds[-2]
        return (any(m["winner"] and not (m["a"] and m["b"]) for m in semis)
                or all(m.get("walkover") for m in semis))

    def _order(self):
        """(round, index) of every match in bracket order; in the last round the third-place match comes before the
        final."""
        for r, matches in enumerate(self.rounds):
            last = r == len(self.rounds) - 1
            for i in (reversed(range(len(matches))) if last else range(len(matches))):
                yield r, i

    def open_matches(self):
        """(round, index) of every match that can be played now: both players known, no winner yet, in bracket
        order."""
        return [(r, i) for r, i in self._order()
                if self.rounds[r][i]["a"] and self.rounds[r][i]["b"] and not self.rounds[r][i]["winner"]]

    def undecided(self):
        """(round, index) of every match that still has to be decided (a third-place match that cannot be played is
        not counted)."""
        return [(r, i) for r, i in self._order() if not self.rounds[r][i]["winner"]
                and not (self.has_third and (r, i) == (len(self.rounds) - 1, 1) and self._third_void())]

    @property
    def done(self):
        return not self.undecided()

    def places(self):
        """The names on 1st, 2nd and 3rd place as far as they are decided (None where not); 3rd only with a
        third-place match."""
        final = self.rounds[-1][0]
        first = final["winner"]
        second = (final["b"] if first == final["a"] else final["a"]) if first else None
        found = [first, second]
        if self.has_third:
            found.append(self.third["winner"])
        return found

    def next_match(self):
        """(round, index) of the first match that can be played. None when there is none (the tournament is
        over)."""
        found = self.open_matches()
        return found[0] if found else None

    def walkover(self, r, i, absent):
        """*absent* does not play the match (r, i): the other player moves on without one."""
        if (r, i) not in self.open_matches():
            raise ValueError("not a match that can be given as a walkover")
        match = self.rounds[r][i]
        if absent not in (match["a"], match["b"]):
            raise ValueError("the absent player is not in that match")
        self._set_winner(r, i, match["b"] if absent == match["a"] else match["a"], walkover=absent)

    def can_undo_walkover(self, r, i):
        """A walkover can be taken back while the next match of the player who moved on has not started."""
        if not 0 <= r < len(self.rounds) or not 0 <= i < len(self.rounds[r]):
            return False
        if not self.rounds[r][i].get("walkover"):
            return False
        if r + 1 == len(self.rounds):
            return True
        later = [self.rounds[r + 1][i // 2]]
        if self._is_semi(r) and not self.third["bye"]:     # a 3rd place given directly is taken back with it
            later.append(self.third)
        return all(not m["winner"] and not m["match_id"] for m in later)

    def undo_walkover(self, r, i):
        if not self.can_undo_walkover(r, i):
            raise ValueError("the walkover cannot be undone any more")
        self.rounds[r][i].update(winner=None, walkover=None)
        side = "a" if i % 2 == 0 else "b"
        if r + 1 < len(self.rounds):
            self.rounds[r + 1][i // 2][side] = None
        if self._is_semi(r):
            self.third[side] = None
            self._settle_third()

    def record(self, r, i, winner, match_id=None, legs=None):
        match = self.rounds[r][i]
        if winner not in (match["a"], match["b"]) or match["winner"]:
            raise ValueError("not a match to record that winner for")
        self._set_winner(r, i, winner, match_id=match_id, legs=legs)

    @property
    def winner(self):
        return self.rounds[-1][0]["winner"]

    def to_dict(self):
        return {"seats": list(self.seats), "legs_by_round": list(self.legs_by_round),
                "rounds": [[dict(m, legs=dict(m["legs"]) if m["legs"] else None) for m in matches]
                           for matches in self.rounds]}

    @classmethod
    def from_dict(cls, data):
        return cls(data["seats"], data["legs_by_round"], rounds=data["rounds"])


class TournamentController:
    def __init__(self, x01_ctrl, stats_db=None, on_change=None, next_delay=NEXT_MATCH_DELAY_S,
                 timer_factory=threading.Timer, intro=INTRO_S, scenes=None, board_darts=None):
        self.x01 = x01_ctrl
        self.stats_db = stats_db
        self._on_change = on_change
        self._next_delay = next_delay
        self._intro = intro
        self.board_darts = board_darts      # the darts on the board now (BoardDarts)
        self.scenes = scenes        # the SceneEngine: `tournament.advanced` when a match is won
        self._timer_factory = timer_factory
        self._timer = None
        self._lock = threading.RLock()
        self.t = None               # {"id", "created_at", "config", "bracket", "groups", "status"} of the tournament on
                                    # screen; bracket is None until the group stage is over, groups None without one
        self.phase = None           # None, "idle" (between matches), "practice" (throws before a match), "match",
                                    # "pending" (a result waits), "finished"
        self.current = None         # the key of the match in play: (round, index) or ("g", group, index)
        self.pending = None         # {"round" or "group", "index", "winner", "legs", "next_in", "intro", "at", "last"};
                                    # intro: seconds of the winner overlay left, the countdown next_in starts after it
        self._pending_stats = None  # the figures of the group match whose result waits, see _match_stats()
        self.paused = []            # the paused tournaments, newest pause first: like `t`, plus "paused_at"
        self._restore()

    # ── state ────────────────────────────────────────────────────────────────

    @property
    def running(self):
        """A tournament is on: it blocks the other games, also between its matches."""
        return self.t is not None and self.t["status"] == "running"

    @staticmethod
    def _entry(row, status):
        data = row["data"]
        return {"id": row["id"], "created_at": row["created_at"], "config": data["config"],
                "bracket": Bracket.from_dict(data["bracket"]) if data.get("bracket") else None,
                "groups": GroupStage.from_dict(data["groups"]) if data.get("groups") else None,
                "status": status, "paused_at": data.get("paused_at")}

    def _restore(self):
        if not self.stats_db:
            return
        self.paused = [self._entry(row, "paused") for row in self.stats_db.paused_tournaments()]
        row = self.stats_db.running_tournament()
        if not row:
            return
        self.t = self._entry(row, "running")
        self.phase = "idle"
        log.info("Tournament %s resumed", row["id"])

    def _persist(self, entry=None):
        entry = entry or self.t
        if not (self.stats_db and entry):
            return
        bracket = entry["bracket"]
        data = {"config": entry["config"], "bracket": bracket.to_dict() if bracket else None,
                "winner": bracket.winner if bracket else None}
        if entry.get("groups"):
            data["groups"] = entry["groups"].to_dict()
        if entry.get("paused_at"):
            data["paused_at"] = entry["paused_at"]
        self.stats_db.save_tournament(entry["id"], entry["status"], data, created_at=entry["created_at"])

    def _changed(self):
        if self._on_change:
            self._on_change()

    # ── the two stages ───────────────────────────────────────────────────────

    @staticmethod
    def _in_groups(entry):
        """The group stage is still on."""
        return entry.get("groups") is not None and entry["bracket"] is None

    @classmethod
    def _open(cls, entry):
        """The keys of every match that can be played now, in playing order."""
        if cls._in_groups(entry):
            return [("g", g, i) for g, i in entry["groups"].open_matches()]
        return entry["bracket"].open_matches()

    @classmethod
    def _undecided(cls, entry):
        """The keys of every match still to be decided; during the group stage the bracket counts as one more."""
        if cls._in_groups(entry):
            return [("g", g, i) for g, i in entry["groups"].open_matches()] + [None]
        return entry["bracket"].undecided()

    @classmethod
    def _done(cls, entry):
        return not cls._undecided(entry)

    @staticmethod
    def _match(entry, key):
        if len(key) == 3:
            return entry["groups"].matches[key[1]][key[2]]
        return entry["bracket"].rounds[key[0]][key[1]]

    @staticmethod
    def _legs(entry, key):
        return entry["groups"].legs_of(key[1], key[2]) if len(key) == 3 else entry["bracket"].legs_of(*key)

    @staticmethod
    def _undoable(entry):
        found = []
        if entry.get("groups"):
            stage = entry["groups"]
            found += [("g", g, i) for g, matches in enumerate(stage.matches) for i, _ in enumerate(matches)
                      if stage.can_undo_walkover(g, i)]
        if entry["bracket"]:
            bracket = entry["bracket"]
            found += [(r, i) for r, matches in enumerate(bracket.rounds) for i, _ in enumerate(matches)
                      if bracket.can_undo_walkover(r, i)]
        return found

    @staticmethod
    def _fill_bracket(entry):
        """The group stage is over: the bracket is made from the seats of the group places."""
        stage, cfg = entry["groups"], entry["config"]
        seats = [stage.qualified(s["group"], s["place"]) if s else None for s in cfg["seeds"]]
        prize = cfg.get("prize")
        entry["bracket"] = Bracket(seats, cfg["legs_by_round"], third=bool(prize and len(prize["split"]) == 3))
        log.info("Group stage over, knockout bracket filled: %s", seats)

    def _stage_changed(self, entry):
        """After a group match is decided: fill the bracket once the last one is."""
        if self._in_groups(entry) and entry["groups"].done:
            self._fill_bracket(entry)

    @staticmethod
    def _preview_rounds(entry):
        """The bracket during the group stage: empty matches, byes marked, the seats named by `seeds`."""
        seeds = entry["config"]["seeds"]
        size = len(seeds)
        rounds = []
        for r in range(round_count(size)):
            rounds.append([Bracket._match() for _ in range(size >> (r + 1))])
        for i, m in enumerate(rounds[0]):
            m["bye"] = (seeds[2 * i] is None) != (seeds[2 * i + 1] is None)
        prize = entry["config"].get("prize")
        if prize and len(prize["split"]) == 3 and len(rounds) >= 2:
            rounds[-1].append(Bracket._match())
        return rounds

    @classmethod
    def _bracket_view(cls, entry):
        """What the screens need of a tournament: the rounds of the bracket, the groups with their tables, the open
        pairings, the next one, and the walkovers that can still be taken back."""
        bracket = entry["bracket"]
        opened = cls._open(entry)
        nxt = opened[0] if opened else None
        match = cls._match(entry, nxt) if nxt else None
        prize = entry["config"].get("prize")
        stage = entry.get("groups")
        view = {
            "id": entry["id"],
            "created_at": entry["created_at"],
            "status": entry["status"],
            "config": entry["config"],
            "stage": "groups" if cls._in_groups(entry) else "knockout",
            "rounds": bracket.to_dict()["rounds"] if bracket else cls._preview_rounds(entry),
            "seeds": entry["config"].get("seeds"),
            "groups": [{"name": group_name(g), "players": list(names),
                        "matches": [dict(m, legs=dict(m["legs"]) if m["legs"] else None) for m in stage.matches[g]],
                        "table": stage.table(g)} for g, names in enumerate(stage.groups)] if stage else None,
            "open": [_key_json(k) for k in opened],          # the match in play is taken out later
            "undoable": [_key_json(k) for k in cls._undoable(entry)],
            "next": dict(_key_json(nxt), a=match["a"], b=match["b"],
                         **({"players": GroupStage.players_of(match)} if match.get("decider") else {})) if match else None,
            "winner": bracket.winner if bracket else None,
            "places": bracket.places() if bracket else [None] * (3 if prize and len(prize["split"]) == 3 else 2),
            "prizes": prize_amounts(prize),      # amount per paying place, 1st first
        }
        return view

    def snapshot(self):
        with self._lock:
            paused = [dict(self._bracket_view(p), active=True, phase="paused", current=None, pending=None,
                           paused_at=p.get("paused_at")) for p in self.paused]
            if not self.t:
                return {"active": False, "paused": paused}
            view = self._bracket_view(self.t)
            busy = [_key_json(self.current)] + ([_key_json(self._pending_key())] if self.pending else [])
            view["open"] = [m for m in view["open"] if m not in busy]
            if self.practicing:
                view["undoable"] = []       # an undone walkover could take a player out of the match that is about to start
            view.update({
                "active": True,
                "phase": self.phase,
                "current": _key_json(self.current),
                "pending": dict(self.pending) if self.pending else None,
                "paused": paused,
            })
            if self.pending and "group" in self.pending:
                self._show_pending(view)
            return view

    def _show_pending(self, view):
        """Put the group result that waits into the table and the match list of the view; it is recorded later.
        `ends_groups`: it is the last one of the group stage, the bracket follows and not a match."""
        p = self.pending
        trial = GroupStage.from_dict(self.t["groups"].to_dict())
        trial.record(p["group"], p["index"], p["winner"], legs=p["legs"], stats=self._pending_stats)
        view["pending"]["ends_groups"] = trial.done
        g, i = p["group"], p["index"]
        view["groups"][g]["table"] = self.t["groups"].table_with(g, i, p["winner"], legs=p["legs"],
                                                                 stats=self._pending_stats)
        view["groups"][g]["matches"][i]["legs"] = dict(p["legs"]) if p["legs"] else None

    def _pending_key(self):
        p = self.pending
        return ("g", p["group"], p["index"]) if "group" in p else (p["round"], p["index"])

    # ── playing it ───────────────────────────────────────────────────────────

    def start(self, seats=None, start=501, in_mode="straight", out_mode="double", legs_by_round=None, bull_off=True,
              max_rounds=None, bots=None, auto_next=True, prize=None, groups=None, advance=1, group_legs=1,
              seeds=None, practice=True):
        """Start a tournament with these seats (None is a bye). It waits in the phase `idle` until the first match is
        chosen with next(). *bull_off*: a bull-off decides who throws first in the first leg of every match, else it is drawn. *max_rounds*: after this many rounds without a checkout a bull-off
        decides the leg, None is no limit. *bots*: {name: level} of the seats the computer plays. *auto_next*: the next
        match starts by itself after a result, else only when it is chosen. *practice*: the players throw freely before
        every match until begin(). *prize*: {pot, currency, split} (percent per
        paying place), None for no prize money; three paying places add a third-place match.

        *groups*: the names per group for a group stage instead of *seats*; *advance* (1 or 2) move on per group,
        *group_legs* are the legs to win in a group match, *seeds* the seats of the bracket as group places (drawn
        when not given, see `seed_layout`); *legs_by_round* are then those of the knockout bracket. Raises ValueError
        for a setup that cannot be played."""
        with self._lock:
            if self.running:
                raise ValueError("a tournament is already running")
            stage = None
            if groups:
                advance = int(advance)
                names = validate_groups(groups, advance)
                seeds = validate_seeds(seeds, len(groups), advance) if seeds is not None \
                    else seed_layout(len(groups), advance)
                size, qualifiers = len(seeds), len(groups) * advance
                if not 1 <= int(group_legs) <= x01_game.MAX_LEGS:
                    raise ValueError(f"legs to win have to be between 1 and {x01_game.MAX_LEGS}")
                stage = GroupStage(groups, group_legs, advance)
            else:
                names = validate_seats(seats)
                size, qualifiers = len(seats), len(names)
            rounds = round_count(size)
            legs_by_round = list(legs_by_round) if legs_by_round is not None else [1] * rounds
            validate_rules(start, in_mode, out_mode, legs_by_round, rounds, max_rounds)
            prize = validate_prize(prize, qualifiers)
            config = {"start": int(start), "in_mode": in_mode, "out_mode": out_mode,
                      "legs_by_round": [int(n) for n in legs_by_round], "bull_off": bool(bull_off),
                      "max_rounds": int(max_rounds) if max_rounds is not None else None,
                      "players": names, "bots": {p: lv for p, lv in (bots or {}).items() if p in names},
                      "auto_next": bool(auto_next), "practice": bool(practice), "prize": prize}
            if stage:
                config.update(format="groups", group_legs=stage.legs, advance=stage.advance, seeds=seeds)
                bracket = None
            else:
                bracket = Bracket(seats, legs_by_round, third=bool(prize and len(prize["split"]) == 3))
            self.t = {"id": uuid.uuid4().hex, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "config": config, "bracket": bracket, "groups": stage, "status": "running"}
            self.phase, self.current, self.pending = "idle", None, None
            self._persist()
        log.info("Tournament started: %d players%s", len(names), f" in {len(groups)} groups" if groups else "")
        self._changed()
        return self.t["id"]

    def _start_next(self, pick=None):
        """Start the pairing *pick* (a key), or the next open one, with its practice throws when they are on and somebody
        human plays; end the tournament when there is none."""
        with self._lock:
            if not self.running:
                return False
            opened = self._open(self.t)
            if not opened:
                self._finish()
                return False
            nxt = opened[0]
            if pick is not None:
                if tuple(pick) not in opened:
                    self._changed()
                    return False
                nxt = tuple(pick)
            cfg = self.t["config"]
            bots = cfg.get("bots") or {}
            # a tournament stored before the option has no key: it goes on without
            practice = cfg.get("practice", False) and any(p not in bots for p in self._players(nxt))
            self.current, self.pending, self.phase = nxt, None, "practice" if practice else "match"
        if practice:
            self._changed()
        else:
            self._play_current()
        return True

    def _players(self, key):
        match = self._match(self.t, key)
        return GroupStage.players_of(match) if len(key) == 3 else [match["a"], match["b"]]

    def _play_current(self, on_board=0):
        """Start the X01 match of the pairing `current`. *on_board*: practice throws still on the board; they are no
        darts of the match, it waits until they are pulled."""
        with self._lock:
            key = self.current
            match, players, legs, cfg = self._match(self.t, key), self._players(key), self._legs(self.t, key), self.t["config"]
        game = self.x01.start(players, start=cfg["start"], in_mode=cfg["in_mode"],
                              out_mode=cfg["out_mode"], legs=legs, bull_off=cfg.get("bull_off", True), max_rounds=cfg.get("max_rounds"),
                              tournament_id=self.t["id"], on_end=self._on_match_end, bots=cfg.get("bots"))
        if on_board:
            game._board_count, game._await_pull = on_board, True
        with self._lock:
            match["match_id"] = game.match_id
            self._persist()
        self._changed()

    @property
    def practicing(self):
        """The players of a match throw freely before it starts."""
        return self.phase == "practice"

    def begin(self):
        """End the practice throws and start the match. False when there are none."""
        with self._lock:
            if not self.practicing:
                return False
            self.phase = "match"
        self._play_current(on_board=self.board_darts.count() if self.board_darts else 0)
        return True

    def back(self):
        """Leave the practice throws without a match: the pairing stays open and no countdown runs. False when there
        are none."""
        with self._lock:
            if not self.practicing:
                return False
            self.phase, self.current = "idle", None
        self._changed()
        return True

    def _all_keys(self, entry):
        keys = []
        if entry.get("groups"):
            keys += [("g", g, i) for g, matches in enumerate(entry["groups"].matches) for i, _ in enumerate(matches)]
        if entry["bracket"]:
            keys += [(r, i) for r, matches in enumerate(entry["bracket"].rounds) for i, _ in enumerate(matches)]
        return keys

    def adopt(self, game):
        """The match that was in play when the program ended was resumed: it is the match in play again. A match that
        was already won waits for its result to be taken over."""
        with self._lock:
            if not self.running or game.tournament_id != self.t["id"]:
                return False
            found = next((k for k in self._all_keys(self.t)
                          if self._match(self.t, k)["match_id"] == game.match_id and not self._match(self.t, k)["winner"]),
                         None)
            if not found:
                return False
            self.current, self.pending, self.phase = found, None, "match"
        if game.state == "finished":
            self._on_match_end(game.winner, quiet=True)
        self._changed()
        return True

    def _finish(self):
        self.t["status"] = "finished"
        self.phase, self.current, self.pending = "finished", None, None
        self._persist()
        log.info("Tournament finished, winner %s", self.t["bracket"].winner)

    def _on_match_end(self, winner, quiet=False):
        """The game of the match in play was won (winner), or opened again by an undo (None). *quiet*: a match that was
        won before a restart: no overlay and no scene. A group match fires the scene for every player of its group
        whom this result makes sure to move on (`pending.announced`, taken over when the result is recorded)."""
        advanced = []
        with self._lock:
            if self.phase not in ("match", "pending") or not self.current:
                return
            self._cancel_timer()
            if winner is None:
                self.phase, self.pending = "match", None
            else:
                key = self.current
                group = len(key) == 3
                last = self._undecided(self.t) == [key]       # its result ends the tournament: it waits to be taken over
                auto = not last and self.t["config"].get("auto_next", True)
                game = self.x01.game
                intro = 0 if quiet else self._intro
                self.pending = dict(_key_json(key), winner=winner,
                                    legs=dict(game.legs_won) if game else None,
                                    next_in=self._next_delay if auto else None, intro=intro, last=last,
                                    at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
                self.phase = "pending"
                self._pending_stats = self._match_stats(self._match(self.t, key)["match_id"]) if group else None
                if intro > 0 or (auto and self._next_delay > 0):
                    self._arm_timer()
                if not quiet and group:
                    stage, g = self.t["groups"], key[1]
                    trial = GroupStage.from_dict(stage.to_dict())
                    trial.record(g, key[2], winner, legs=self.pending["legs"], stats=self._pending_stats)
                    new = sorted(trial.through(g) - set(stage.announced))
                    self.pending["announced"] = new
                    advanced = [{"player": n, "round": 0, "final": 0, "group": 1} for n in new]
                elif not quiet:
                    r, i = key
                    final = (r, i) == (len(self.t["bracket"].rounds) - 1, 0)
                    advanced = [{"player": winner, "round": r + 1, "final": 1 if final else 0, "group": 0}]
        self._changed()
        if self.scenes:
            for event in advanced:
                self.scenes.fire("tournament.advanced", event)

    def _arm_timer(self):
        self._timer = self._timer_factory(1.0, self._tick)
        self._timer.daemon = True
        self._timer.start()

    def _cancel_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _tick(self):
        with self._lock:
            p = self.pending
            if self.phase != "pending" or not p:
                return
            due = False
            if p.get("intro", 0) > 0:
                p["intro"] -= 1
            elif p["next_in"] is not None:
                p["next_in"] -= 1
                due = p["next_in"] <= 0
            if not due and (p["intro"] > 0 or (p["next_in"] is not None and self._next_delay > 0)):
                self._arm_timer()
        if due:
            self.next()
        else:
            self._changed()

    def _match_stats(self, match_id):
        """{name: {avg3, darts}} of a played match, for the average in the group table."""
        if not (self.stats_db and match_id):
            return None
        figures = self.stats_db.x01_figures([match_id])
        return {name: {"avg3": f["avg3"], "darts": f["darts_thrown"]} for name, f in figures.items()} or None

    def _record_pending(self):
        """Record the result that waits. True when it ended the tournament."""
        self._cancel_timer()
        p, key = self.pending, self._pending_key()
        match = self._match(self.t, key)
        if len(key) == 3:
            stage = self.t["groups"]
            stage.record(key[1], key[2], p["winner"], match_id=match["match_id"], legs=p["legs"],
                         stats=self._match_stats(match["match_id"]))
            stage.announced += [n for n in p.get("announced") or [] if n not in stage.announced]
            self._stage_changed(self.t)
        else:
            self.t["bracket"].record(key[0], key[1], p["winner"], match_id=match["match_id"], legs=p["legs"])
        self.pending, self.current = None, None
        if self._done(self.t):
            self._finish()
            return True
        self.phase = "idle"
        self._persist()
        return False

    def next(self, pick=None):
        """Go on at once: record a waiting result and start the next match (or end the tournament after its last match),
        or start the next match when none is in play (after a restart). *pick* (a key) chooses the match to start
        instead of the next one in playing order. The result that ends the group stage starts no match: the bracket is
        filled then and waits in the phase `idle` until its first match is chosen. False when there is nothing to do
        or *pick* is not an open pairing (a waiting result is recorded all the same)."""
        filled = False
        with self._lock:
            if self.phase == "pending":
                in_groups = self._in_groups(self.t)
                done = self._record_pending()
                filled = in_groups and not self._in_groups(self.t)
            elif self.phase == "idle":
                done = False
            else:
                return False
        self.x01.stop()            # the match that was won, for the screens
        started = True
        if not done and not filled:
            started = self._start_next(pick)
        self._changed()
        return started or pick is None

    def pause(self):
        """Pause the tournament between its matches: a waiting result is recorded first, then the board is free for
        other games until it is resumed. False while a match is in play or when no tournament runs."""
        with self._lock:
            if not self.running or self.phase not in ("idle", "pending"):
                return False
            if self.phase == "pending" and self._record_pending():
                done = True
            else:
                done = False
                entry = self.t
                entry["status"] = "paused"
                entry["paused_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self._persist(entry)
                self.paused.insert(0, entry)
                self.t, self.phase, self.current, self.pending = None, None, None, None
        self.x01.stop()
        self._changed()
        if not done:
            log.info("Tournament %s paused", entry["id"])
        return True

    def resume(self, tournament_id):
        """Play on a paused tournament. Raises ValueError while another one runs or for an unknown id."""
        with self._lock:
            if self.running:
                raise ValueError("a tournament is already running")
            entry = next((p for p in self.paused if p["id"] == tournament_id), None)
            if entry is None:
                raise ValueError("no such paused tournament")
            self.paused.remove(entry)
            entry["status"] = "running"
            entry.pop("paused_at", None)
            self.t, self.phase, self.current, self.pending = entry, "idle", None, None
            self._persist()
        log.info("Tournament %s resumed", tournament_id)
        self._changed()
        return True

    def _check_free(self, key):
        if not self.running:
            raise ValueError("no tournament is running")
        if self.current == key or (self.pending and self._pending_key() == key):
            raise ValueError("that match is in play")
        if len(key) == 3 and not self.t.get("groups"):
            raise ValueError("this tournament has no group stage")
        if len(key) == 2 and not self.t["bracket"]:
            raise ValueError("the knockout round has not started")

    def walkover(self, key, absent):
        """*absent* does not come: the other player of the open pairing *key* wins without a match (in the bracket:
        moves on). A walkover in the last match that is open ends the tournament. Raises ValueError for a match that
        cannot be given."""
        key = tuple(key)
        with self._lock:
            self._check_free(key)
            if len(key) == 3:
                if not self._in_groups(self.t):
                    raise ValueError("the group stage is over")
                stage = self.t["groups"]
                stage.walkover(key[1], key[2], absent)
                # a walkover fires no scene; who it makes sure to move on is not announced later either
                stage.announced += sorted(stage.through(key[1]) - set(stage.announced))
                self._stage_changed(self.t)
            else:
                self.t["bracket"].walkover(key[0], key[1], absent)
            if self._done(self.t):
                self._finish()
            else:
                self._persist()
        log.info("Tournament walkover: %s absent in match %s", absent, key)
        self._changed()

    def undo_walkover(self, key):
        """Take a walkover back while the next match of the player who moved on has not started (in the group stage:
        until it is over)."""
        key = tuple(key)
        with self._lock:
            self._check_free(key)
            if self.practicing:
                raise ValueError("a match is about to start")
            if len(key) == 3:
                self.t["groups"].undo_walkover(key[1], key[2])
            else:
                self.t["bracket"].undo_walkover(key[0], key[1])
            self._persist()
        self._changed()

    def abort(self, tournament_id=None):
        """End the tournament and mark it as aborted; the played matches and their statistics stay, a match in
        play is discarded. *tournament_id* of a paused tournament aborts that one. False when there is no such
        tournament."""
        with self._lock:
            if tournament_id is not None and not (self.running and self.t["id"] == tournament_id):
                entry = next((p for p in self.paused if p["id"] == tournament_id), None)
                if entry is None:
                    return False
                self.paused.remove(entry)
                entry["status"] = "aborted"
                entry.pop("paused_at", None)
                self._persist(entry)
                self._changed()
                log.info("Paused tournament %s aborted", tournament_id)
                return True
            if not self.running:
                return False
            self._cancel_timer()
            self.t["status"] = "aborted"
            self._persist()
            self.t, self.phase, self.current, self.pending = None, None, None, None
        self.x01.stop()
        self._changed()
        log.info("Tournament aborted")
        return True

    def close(self):
        """Clear a finished tournament from the screens."""
        with self._lock:
            if not self.t or self.t["status"] == "running":
                return False
            self.t, self.phase, self.current, self.pending = None, None, None, None
        self._changed()
        return True
