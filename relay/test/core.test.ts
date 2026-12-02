import { beforeEach, describe, expect, it } from "vitest";
import { MatchCore, Out } from "../src/core";
import { CLOSE, Frame, LIMITS, PROTOCOL_VERSION } from "../src/protocol";

class Room {
  now = 1_000_000;
  n = 0;
  core: MatchCore;
  inbox: Record<string, Frame[]> = {};
  closed: Record<string, number> = {};
  logs: string[] = [];
  private seen = new Set<string>();

  constructor(rules?: Record<string, unknown>) {
    this.core = MatchCore.reserve("K7M2QX", {
      now: () => this.now,
      randomHex: (bytes) => (++this.n).toString(16).padStart(bytes * 2, "0"),
      uuid: () => "00000000-0000-4000-8000-000000000001",
      log: (message) => this.logs.push(message),
    }, rules);
  }

  apply(outs: Out[]): Out[] {
    for (const o of outs) {
      if (o.frame) (this.inbox[o.to] ??= []).push(o.frame);
      if (o.close !== undefined) this.closed[o.to] = o.close;
    }
    return outs;
  }

  async send(conn: string, frame: Frame): Promise<Out[]> {
    if (!this.seen.has(conn)) {
      this.seen.add(conn);
      this.core.connect(conn);
    }
    return this.apply(await this.core.frame(conn, frame));
  }

  async hello(conn: string, mode: string, site: string, extra: Record<string, unknown> = {}) {
    return this.send(conn, { type: "hello", protocol_version: PROTOCOL_VERSION, mode, site, password: "pw", ...extra });
  }

  frames(conn: string, type: string): Frame[] { return (this.inbox[conn] ?? []).filter((f) => f.type === type); }
  last(conn: string, type: string): Frame { const f = this.frames(conn, type); return f[f.length - 1]; }
  token(conn: string): string { return this.last(conn, "welcome").token as string; }

  advance(ms: number) { this.now += ms; return this.apply(this.core.tick()); }
  drop(conn: string) { return this.apply(this.core.disconnect(conn)); }
}

const T20 = { number: 20, multiplier: 3, name: "T20" };
const S1 = { number: 1, multiplier: 1, name: "S1" };

let r: Room;
beforeEach(() => { r = new Room(); });

/** Home (host, players anna + ben) and Club (carl), match started with lives 3. */
async function startedMatch() {
  await r.hello("h", "create", "Home");
  await r.hello("c", "join", "Club");
  await r.send("h", { type: "lobby_set_players", players: ["anna", "ben"] });
  await r.send("c", { type: "lobby_set_players", players: ["carl"] });
  await r.send("h", { type: "lobby_start", lives: 3, order: ["anna", "carl", "ben"] });
}

const turn = (seq: number, player: string, next: string | null, extra: Record<string, unknown> = {}): Frame => ({
  type: "turn", seq, player, throws: [T20], next_player: next, eliminated: [], winner: null, ...extra,
});

describe("the log of the match", () => {
  it("tells who opened and joined the lobby, who started and why it ended", async () => {
    await startedMatch();
    expect(r.logs).toEqual([
      "match K7M2QX: Home opened the lobby",
      "match K7M2QX: Club joined with the password",
      "match K7M2QX: Home started elimination with 3 players at 2 sites",
    ]);
    r.drop("c");
    r.advance(LIMITS.REJOIN_WINDOW_MS + 1000);
    await r.send("h", { type: "decision", choice: "abort" });
    expect(r.logs.slice(3)).toEqual([
      "match K7M2QX: Club lost the connection (playing)",
      "match K7M2QX: Home decided to end the match",
      "match K7M2QX: ended (aborted): the host ended the match",
    ]);
  });

  it("says why a lobby ended: the host lost the connection, or the code expired", async () => {
    await r.hello("h", "create", "Home");
    r.drop("h");
    expect(r.logs.slice(-2)).toEqual(["match K7M2QX: Home lost the connection (lobby)", "match K7M2QX: ended (aborted): the host Home lost the connection in the lobby"]);
    r = new Room();
    await r.hello("h", "create", "Home");
    r.advance(LIMITS.CODE_TTL_MS + 1);
    expect(r.logs.at(-1)).toBe("match K7M2QX: ended (aborted): the code expired");
  });

  it("tells what a site was refused", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club", { password: "wrong" });
    expect(r.logs.at(-1)).toBe("match K7M2QX: refused with 4401: wrong password");
  });
});

describe("lobby", () => {
  it("the creator becomes the host and gets a token", async () => {
    await r.hello("h", "create", "Home");
    const w = r.last("h", "welcome");
    expect(w).toMatchObject({ code: "K7M2QX", site: "Home", host: true, state: "lobby" });
    expect(w.token).toBeTruthy();
    expect(r.last("h", "lobby")).toMatchObject({ host: "Home" });
  });

  it("never keeps the password in the clear", async () => {
    await r.hello("h", "create", "Home", { password: "correct horse" });
    expect(JSON.stringify(r.core.s)).not.toContain("correct horse");
    expect(r.core.s.passwordHash).toHaveLength(64);
  });

  it("refuses another protocol version loudly", async () => {
    await r.hello("h", "create", "Home", { protocol_version: PROTOCOL_VERSION + 1 });
    expect(r.closed.h).toBe(CLOSE.UPGRADE);
    expect((r.last("h", "error").message as string)).toContain("upgrade");
  });

  it("joining needs the right password and an unused site name", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("x", "join", "Club", { password: "nope" });
    expect(r.closed.x).toBe(CLOSE.UNAUTHORIZED);
    await r.hello("y", "join", "Home");
    expect(r.closed.y).toBe(CLOSE.CONFLICT);
    await r.hello("c", "join", "Club");
    expect(r.last("c", "welcome")).toMatchObject({ host: false });
    expect(r.last("h", "lobby").sites).toHaveLength(2);
  });

  it("joining a code nobody created is unknown", async () => {
    await r.hello("c", "join", "Club");
    expect(r.closed.c).toBe(CLOSE.UNKNOWN_CODE);
  });

  it("locks the code after too many wrong passwords", async () => {
    await r.hello("h", "create", "Home");
    for (let i = 0; i < LIMITS.MAX_FAILED_HELLOS; i++) await r.hello(`x${i}`, "join", "Club", { password: "nope" });
    await r.hello("c", "join", "Club");
    expect(r.closed.c).toBe(CLOSE.RATE_LIMITED);
    r.advance(LIMITS.LOCK_MS + 1);
    await r.hello("d", "join", "Club");
    expect(r.last("d", "welcome")).toBeTruthy();
  });

  it("a name is in the lobby only once", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.send("h", { type: "lobby_set_players", players: ["anna"] });
    await r.send("c", { type: "lobby_set_players", players: ["anna"] });
    expect(r.last("c", "rejected")).toMatchObject({ for: "lobby_set_players" });
    expect(r.last("h", "lobby").sites).toEqual([
      { site: "Home", players: ["anna"], connected: true, ready: true }, { site: "Club", players: [], connected: true, ready: false }]);
  });

  it("caps the number of players", async () => {
    await r.hello("h", "create", "Home");
    const many = Array.from({ length: LIMITS.MAX_PLAYERS + 1 }, (_, i) => `p${i}`);
    await r.send("h", { type: "lobby_set_players", players: many });
    expect(r.last("h", "rejected")).toBeTruthy();
  });

  it("only the host starts, with every player once", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.send("h", { type: "lobby_set_players", players: ["anna"] });
    await r.send("c", { type: "lobby_set_players", players: ["carl"] });
    await r.send("c", { type: "lobby_start", lives: 3, order: ["anna", "carl"] });
    expect(r.last("c", "rejected").reason).toContain("host");
    await r.send("h", { type: "lobby_start", lives: 3, order: ["anna", "ghost"] });
    expect(r.last("h", "rejected")).toBeTruthy();
    await r.send("h", { type: "lobby_start", lives: 3, order: ["anna", "carl"] });
    expect(r.last("c", "started")).toMatchObject({
      match_id: "00000000-0000-4000-8000-000000000001", lives: 3, order: ["anna", "carl"], owners: { anna: "Home", carl: "Club" } });
    expect(r.core.phase).toBe("playing");
  });

  it("a site that leaves the lobby is removed, the host leaving ends it", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.send("c", { type: "leave" });
    expect(r.last("h", "lobby").sites).toHaveLength(1);
    await r.send("h", { type: "leave" });
    expect(r.core.phase).toBe("aborted");
  });

  it("the code expires after ten minutes", async () => {
    await r.hello("h", "create", "Home");
    r.advance(LIMITS.CODE_TTL_MS);
    expect(r.core.phase).toBe("aborted");
    expect(r.last("h", "ended")).toMatchObject({ reason: "aborted" });
  });

  it("a connection that never says hello is closed", async () => {
    r.core.connect("idle");
    r.advance(LIMITS.HELLO_TIMEOUT_MS);
    expect(r.closed.idle).toBe(CLOSE.BAD_REQUEST);
  });

  it("anything but hello first is refused", async () => {
    await r.send("x", { type: "leave" });
    expect(r.closed.x).toBe(CLOSE.BAD_REQUEST);
  });
});

describe("turns", () => {
  it("accepts the turn of the current player and forwards it", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    expect(r.last("h", "turn_ok")).toMatchObject({ seq: 1 });
    expect(r.last("c", "turn")).toMatchObject({ seq: 1, player: "anna", site: "Home", next_player: "carl" });
    expect(r.frames("h", "turn")).toHaveLength(0);
  });

  it("rejects a player the sender does not own, the wrong turn and a wrong seq", async () => {
    await startedMatch();
    await r.send("c", turn(1, "anna", "carl"));
    expect(r.last("c", "turn_rejected").reason).toContain("not yours");
    await r.send("h", turn(1, "ben", "carl"));
    expect(r.last("h", "turn_rejected").reason).toContain("not that player's turn");
    await r.send("h", turn(2, "anna", "carl"));
    expect(r.last("h", "turn_rejected").reason).toContain("expected seq 1");
    expect(r.core.s.seq).toBe(0);
  });

  it("next_player must be an active player", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "nobody"));
    expect(r.last("h", "turn_rejected").reason).toContain("next_player");
    await r.send("h", turn(1, "anna", null));
    expect(r.last("h", "turn_rejected")).toBeTruthy();
  });

  it("passes the turn on to the named player", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben"));
    expect(r.last("c", "turn_ok")).toMatchObject({ seq: 2 });
    await r.send("c", turn(3, "carl", "anna"));
    expect(r.last("c", "turn_rejected")).toBeTruthy();
  });

  it("forwards the live darts of the current player only", async () => {
    await startedMatch();
    await r.send("h", { type: "dart", seq: 1, player: "anna", throws: [T20] });
    expect(r.last("c", "dart")).toMatchObject({ player: "anna", site: "Home" });
    await r.send("c", { type: "dart", seq: 1, player: "carl", throws: [S1] });
    expect(r.frames("h", "dart")).toHaveLength(0);
  });

  it("ends the match with placements when a winner is named", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben", { eliminated: ["carl"] }));
    await r.send("h", turn(3, "ben", null, { eliminated: [], winner: null }));
    expect(r.last("h", "turn_rejected")).toBeTruthy();
    await r.send("h", turn(3, "ben", null, { winner: "ben", eliminated: ["anna"] }));
    const ended = r.last("c", "ended");
    expect(ended).toMatchObject({ reason: "finished" });
    expect(ended.placements).toEqual([
      { player: "ben", placement: 1 }, { player: "anna", placement: 2 }, { player: "carl", placement: 3 }]);
    expect(r.core.phase).toBe("finished");
  });

  it("refuses to eliminate a player who is not active", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl", { eliminated: ["ghost"] }));
    expect(r.last("h", "turn_rejected").reason).toContain("eliminated");
  });
});

/** startedMatch played to the end: ben wins, anna is second, carl third. */
async function finishedMatch() {
  await startedMatch();
  await r.send("h", turn(1, "anna", "carl"));
  await r.send("c", turn(2, "carl", "ben", { eliminated: ["carl"] }));
  await r.send("h", turn(3, "ben", "anna", { eliminated: [] }));
  await r.send("h", turn(4, "anna", null, { eliminated: ["anna"], winner: "ben" }));
}

describe("undo", () => {
  it("takes the last turn back on every site and the player is up again", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben"));
    await r.send("c", { type: "undo", seq: 2 });
    for (const conn of ["h", "c"]) expect(r.last(conn, "undone")).toMatchObject({ seq: 2, player: "carl", site: "Club", epoch: 1 });
    expect(r.core.s).toMatchObject({ seq: 1, current: "carl", epoch: 1 });
    expect(r.core.s.log.map((t) => t.seq)).toEqual([1]);
    await r.send("c", turn(2, "carl", "ben"));                      // the turn can be thrown again
    expect(r.last("c", "turn_ok")).toMatchObject({ seq: 2 });
  });

  it("brings back the players a turn eliminated", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben", { eliminated: ["carl"] }));
    expect(r.core.s.active).toEqual(["anna", "ben"]);
    await r.send("c", { type: "undo", seq: 2 });
    expect(r.core.s.active).toEqual(["anna", "carl", "ben"]);
    expect(r.core.s.eliminated).toEqual([]);
  });

  it("opens a finished match again and takes the result back", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben", { eliminated: ["carl"] }));
    await r.send("h", turn(3, "ben", null, { winner: "ben", eliminated: ["anna"] }));
    expect(r.core.phase).toBe("finished");
    await r.send("h", { type: "undo", seq: 3 });
    expect(r.core.phase).toBe("playing");
    expect(r.core.s.endedAt).toBeNull();
    expect(r.core.s).toMatchObject({ seq: 2, current: "ben" });
    expect(r.core.s.active).toEqual(["anna", "ben"]);
    await r.send("h", turn(3, "ben", null, { winner: "ben", eliminated: ["anna"] }));   // and it can end again
    expect(r.core.phase).toBe("finished");
  });

  it("only the site that threw the last turn, and only the last turn", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben"));
    await r.send("h", { type: "undo", seq: 2 });
    expect(r.last("h", "undo_rejected").reason).toContain("site that threw");
    await r.send("c", { type: "undo", seq: 1 });
    expect(r.last("c", "undo_rejected").reason).toContain("last turn");
    await r.send("c", { type: "undo", seq: 5 });
    expect(r.last("c", "undo_rejected").reason).toContain("last turn");
    expect(r.core.s.seq).toBe(2);
    expect(r.frames("h", "undone")).toHaveLength(0);
  });

  it("is refused before the first turn, in the lobby and while the match is paused", async () => {
    await r.hello("h", "create", "Home");
    await r.send("h", { type: "undo", seq: 1 });
    expect(r.last("h", "undo_rejected").reason).toContain("not being played");
    await r.hello("c", "join", "Club");
    await r.send("h", { type: "lobby_set_players", players: ["anna", "ben"] });
    await r.send("c", { type: "lobby_set_players", players: ["carl"] });
    await r.send("h", { type: "lobby_start", lives: 3, order: ["anna", "carl", "ben"] });
    await r.send("h", { type: "undo", seq: 1 });
    expect(r.last("h", "undo_rejected").reason).toContain("last turn");
    await r.send("h", turn(1, "anna", "carl"));
    r.drop("c");
    await r.send("h", { type: "undo", seq: 1 });
    expect(r.last("h", "undo_rejected").reason).toContain("paused");
  });

  it("is refused for a turn after which sites were dropped", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    r.drop("c");
    r.advance(LIMITS.REJOIN_WINDOW_MS + 1000);
    await r.send("h", { type: "decision", choice: "continue" });
    expect(r.core.phase).toBe("playing");
    await r.send("h", { type: "undo", seq: 1 });
    expect(r.last("h", "undo_rejected").reason).toContain("dropped");
  });

  it("a site that missed a take-back starts again from the log when it rejoins", async () => {
    await startedMatch();
    const token = r.token("c");
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben"));
    await r.send("c", { type: "undo", seq: 2 });          // the frame never reaches Club: its connection broke just then
    r.drop("c");
    r.inbox["c2"] = [];
    await r.hello("c2", "rejoin", "Club", { token, last_seq: 2, epoch: 0 });
    const types = (r.inbox["c2"] ?? []).map((f) => f.type);
    expect(types.indexOf("resync")).toBeGreaterThan(types.indexOf("welcome"));
    expect(types.indexOf("started")).toBeGreaterThan(types.indexOf("resync"));
    expect(r.frames("c2", "turn").map((f) => f.seq)).toEqual([1]);                  // everything of the corrected log
    expect(r.last("c2", "welcome").epoch).toBe(1);
  });

  it("a site that knows the take-back gets only the turns it misses", async () => {
    await startedMatch();
    const token = r.token("c");
    await r.send("h", turn(1, "anna", "carl"));
    r.drop("c");
    await r.hello("c2", "rejoin", "Club", { token, last_seq: 0, epoch: 0 });
    expect(r.frames("c2", "resync")).toHaveLength(0);
    expect(r.frames("c2", "turn").map((f) => f.seq)).toEqual([1]);
  });
});

describe("correcting a turn", () => {
  const corrected = (seq: number, player: string, next: string | null, extra: Record<string, unknown> = {}): Frame => ({
    type: "turn_corrected", seq, player, throws: [S1], next_player: next, eliminated: [], winner: null, ...extra,
  });

  it("replaces the last turn on every other site and the sender hears that it was accepted", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben"));
    await r.send("c", corrected(2, "carl", "ben", { eliminated: ["carl"] }));
    expect(r.last("c", "turn_ok")).toMatchObject({ seq: 2, epoch: 1 });
    expect(r.last("h", "turn_corrected")).toMatchObject({ seq: 2, player: "carl", site: "Club", epoch: 1, eliminated: ["carl"] });
    expect(r.frames("c", "turn_corrected")).toHaveLength(0);
    expect(r.core.s).toMatchObject({ seq: 2, current: "ben", epoch: 1 });
    expect(r.core.s.active).toEqual(["anna", "ben"]);
    expect(r.core.s.eliminated).toEqual(["carl"]);
    expect(r.core.s.log).toHaveLength(2);
    await r.send("h", turn(3, "ben", "anna"));                      // the match goes on from the corrected state
    expect(r.last("h", "turn_ok")).toMatchObject({ seq: 3 });
  });

  it("keeps the total of a corrected turn and brings it back with the turn", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("h", corrected(1, "anna", "carl", { total: 7 }));
    expect(r.last("c", "turn_corrected")).toMatchObject({ seq: 1, total: 7 });
    expect(r.core.s.log[0]).toMatchObject({ total: 7 });
    const token = r.token("c");
    r.drop("c");
    r.inbox["c2"] = [];
    await r.hello("c2", "rejoin", "Club", { token, last_seq: 1, epoch: 0 });
    expect(r.frames("c2", "resync")).toHaveLength(1);
    expect(r.frames("c2", "turn")[0]).toMatchObject({ seq: 1, total: 7 });
  });

  it("opens a finished match again when the corrected turn does not end it, and ends it again differently", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben", { eliminated: ["carl"] }));
    await r.send("h", turn(3, "ben", null, { winner: "ben", eliminated: ["anna"] }));
    expect(r.core.phase).toBe("finished");
    await r.send("h", corrected(3, "ben", "anna", { eliminated: [] }));
    expect(r.core.phase).toBe("playing");
    expect(r.core.s).toMatchObject({ current: "anna", endedAt: null });
    expect(r.core.s.active).toEqual(["anna", "ben"]);
    await r.send("h", turn(4, "anna", null, { winner: "anna", eliminated: ["ben"] }));
    expect(r.last("h", "ended").placements).toEqual([
      { player: "anna", placement: 1 }, { player: "ben", placement: 2 }, { player: "carl", placement: 3 }]);
    await r.send("h", corrected(4, "anna", null, { winner: "anna", eliminated: ["ben"], throws: [T20] }));
    expect(r.frames("h", "ended")).toHaveLength(3);                // the first end, the second end and the result after the correction
    expect(r.core.phase).toBe("finished");
  });

  it("a correction that ends the match tells everybody the result", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben", { eliminated: ["carl"] }));
    await r.send("h", turn(3, "ben", "anna"));
    await r.send("h", corrected(3, "ben", null, { winner: "ben", eliminated: ["anna"] }));
    expect(r.core.phase).toBe("finished");
    for (const conn of ["h", "c"]) expect(r.last(conn, "ended")).toMatchObject({ reason: "finished" });
  });

  it("is refused for another site, another turn, a wrong outcome, a paused match and after dropped sites", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", corrected(1, "anna", "carl"));
    expect(r.last("c", "turn_rejected").reason).toContain("site that threw");
    await r.send("h", corrected(2, "anna", "carl"));
    expect(r.last("h", "turn_rejected").reason).toContain("last turn");
    await r.send("h", corrected(1, "ben", "carl"));
    expect(r.last("h", "turn_rejected").reason).toContain("another player");
    await r.send("h", corrected(1, "anna", "nobody"));
    expect(r.last("h", "turn_rejected").reason).toContain("next_player");
    await r.send("h", corrected(1, "anna", "carl", { eliminated: ["zoe"] }));
    expect(r.last("h", "turn_rejected").reason).toContain("not active");
    expect(r.core.s.epoch).toBe(0);
    r.drop("c");
    await r.send("h", corrected(1, "anna", "carl"));
    expect(r.last("h", "turn_rejected").reason).toContain("paused");
  });
});

describe("rematch", () => {
  it("opens the lobby again like a local rematch: the first eliminated starts, the winner is last", async () => {
    await finishedMatch();
    expect(r.core.phase).toBe("finished");
    await r.send("h", { type: "rematch" });
    expect(r.core.phase).toBe("lobby");
    expect(r.last("c", "rematch")).toBeTruthy();
    const lobby = r.last("c", "lobby");
    expect(lobby.order).toEqual(["carl", "anna", "ben"]);
    expect(lobby.sites).toEqual([
      { site: "Home", players: ["anna", "ben"], connected: true, ready: true },
      { site: "Club", players: ["carl"], connected: true, ready: false },
    ]);
  });

  it("starts a fresh match from there", async () => {
    await finishedMatch();
    await r.send("h", { type: "rematch" });
    await r.send("c", { type: "lobby_set_players", players: ["carl", "tom"] });
    await r.send("h", { type: "lobby_start", lives: 2, order: ["ben", "anna", "carl", "tom"] });
    expect(r.last("c", "started")).toMatchObject({ lives: 2, order: ["ben", "anna", "carl", "tom"] });
    await r.send("h", turn(1, "ben", "anna"));
    expect(r.last("c", "turn")).toMatchObject({ seq: 1, player: "ben" });
    expect(r.frames("h", "turn_rejected")).toHaveLength(0);
  });

  it("is refused while the match is still running", async () => {
    await startedMatch();
    await r.send("h", { type: "rematch" });
    expect(r.last("h", "rejected")).toMatchObject({ for: "rematch", reason: "the match is not finished" });
    expect(r.core.phase).toBe("playing");
  });

  it("is refused for a site that is not the host", async () => {
    await finishedMatch();
    await r.send("c", { type: "rematch" });
    expect(r.last("c", "rejected")).toMatchObject({ for: "rematch", reason: "only the host can start a rematch" });
    expect(r.core.phase).toBe("finished");
  });

  it("an aborted match has no rematch", async () => {
    await startedMatch();
    await r.send("h", { type: "leave" });
    expect(r.core.phase).toBe("aborted");
    await r.send("c", { type: "rematch" });
    expect(r.core.phase).toBe("aborted");
  });

  it("a site that is gone is dropped from the lobby and can join again", async () => {
    await finishedMatch();
    r.drop("c");
    await r.send("h", { type: "rematch" });
    const lobby = r.last("h", "lobby");
    expect(lobby.sites).toEqual([{ site: "Home", players: ["anna", "ben"], connected: true, ready: true }]);
    expect(lobby.order).toEqual(["anna", "ben"]);
    await r.hello("c2", "join", "Club");
    await r.send("c2", { type: "lobby_set_players", players: ["carl"] });
    await r.send("h", { type: "lobby_start", lives: 3, order: ["carl", "ben", "anna"] });
    expect(r.last("c2", "started")).toBeTruthy();
  });

  it("the lobby expires ten minutes after the rematch, not with the old code", async () => {
    await finishedMatch();
    r.advance(30 * 60 * 1000);
    await r.send("h", { type: "rematch" });
    r.advance(9 * 60 * 1000);
    expect(r.core.phase).toBe("lobby");
    r.advance(2 * 60 * 1000);
    expect(r.core.phase).toBe("aborted");
  });
});

describe("an X01 match", () => {
  const rules = { start: 501, in_mode: "straight", out_mode: "double", legs: 2, bull_off: true, max_rounds: null };

  /** Home (host, anna + ben) and Club (carl) in the lobby of an X01 match. */
  async function lobby() {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.send("h", { type: "lobby_set_players", players: ["anna", "ben"] });
    await r.send("c", { type: "lobby_set_players", players: ["carl"] });
  }
  it("starts the lobby with the game of the create request", async () => {
    r = new Room({ game: "x01", rules });
    await r.hello("h", "create", "Home");
    expect(r.last("h", "lobby")).toMatchObject({ game: "x01", rules });
    expect(r.logs.join("\n")).not.toContain("elimination");
  });

  it("starts the lobby with elimination when the create request names no game", async () => {
    r = new Room(null as never);
    await r.hello("h", "create", "Home");
    expect(r.last("h", "lobby")).toMatchObject({ game: "elimination" });
  });

  async function started() {
    await lobby();
    await r.send("h", { type: "lobby_start", game: "x01", rules, order: ["anna", "carl", "ben"] });
  }

  it("shows the rules to every site while the host sets them", async () => {
    await lobby();
    await r.send("h", { type: "lobby_set_rules", game: "x01", rules });
    expect(r.last("c", "lobby")).toMatchObject({ game: "x01", rules });
    await r.send("c", { type: "lobby_set_rules", game: "x01", rules: { ...rules, legs: 5 } });
    expect(r.last("c", "rejected")).toMatchObject({ for: "lobby_set_rules", reason: "only the host can set the rules" });
    expect(r.last("h", "lobby")).toMatchObject({ rules });
  });

  it("starts with the game and its rules, without lives", async () => {
    await started();
    const f = r.last("c", "started");
    expect(f).toMatchObject({ game: "x01", rules, order: ["anna", "carl", "ben"] });
    expect(f).not.toHaveProperty("lives");
    expect(r.core.s.current).toBe("anna");
  });

  it("tells the game in the status that the list of open matches shows", async () => {
    await lobby();
    await r.send("h", { type: "lobby_set_rules", game: "x01", rules });
    expect(r.core.status().game).toBe("x01");
  });

  it("an Elimination match still starts with lives", async () => {
    await startedMatch();
    expect(r.last("c", "started")).toMatchObject({ game: "elimination", lives: 3 });
    expect(r.last("c", "started")).not.toHaveProperty("rules");
  });

  it("refuses rules that are not rules", async () => {
    await lobby();
    const out = await r.send("h", { type: "lobby_start", game: "x01", rules: { ...rules, start: 1 }, order: ["anna", "carl", "ben"] });
    expect(out[0].close).toBe(CLOSE.BAD_REQUEST);
  });

  it("takes turns where nobody is eliminated and the next player is any player of the match", async () => {
    await started();
    await r.send("h", turn(1, "anna", "carl"));
    expect(r.last("c", "turn")).toMatchObject({ seq: 1, player: "anna", next_player: "carl" });
    await r.send("c", turn(2, "carl", "ben"));
    expect(r.frames("c", "turn_rejected")).toHaveLength(0);
    await r.send("h", turn(3, "ben", "nobody"));
    expect(r.last("h", "turn_rejected")).toMatchObject({ reason: "next_player must be a player of the match" });
    await r.send("h", turn(3, "ben", "anna", { eliminated: ["carl"] }));
    expect(r.last("h", "turn_rejected")).toMatchObject({ reason: "nobody is eliminated in X01" });
    expect(r.core.s.current).toBe("ben");
  });

  it("the turn that ends the bull-off sets the play order", async () => {
    await started();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben"));
    await r.send("h", turn(3, "ben", "carl", { order: ["carl", "ben", "anna"] }));
    expect(r.last("c", "turn").order).toEqual(["carl", "ben", "anna"]);
    expect(r.core.s.order).toEqual(["carl", "ben", "anna"]);
    await r.send("c", turn(4, "carl", "ben", { order: ["carl", "ben"] }));
    expect(r.last("c", "turn_rejected")).toMatchObject({ reason: "order must list the players of the match once" });
  });

  it("taking a turn back also takes back the order it set", async () => {
    await started();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("c", turn(2, "carl", "ben"));
    await r.send("h", turn(3, "ben", "carl", { order: ["carl", "ben", "anna"] }));
    await r.send("h", { type: "undo", seq: 3 });
    expect(r.core.s.order).toEqual(["anna", "carl", "ben"]);
    expect(r.core.s.current).toBe("ben");
  });

  it("a winner ends the match and ranks the others in the order", async () => {
    await started();
    await r.send("h", turn(1, "anna", null, { winner: "anna", rematch_order: ["carl", "ben", "anna"] }));
    expect(r.core.phase).toBe("finished");
    expect(r.last("c", "ended")).toMatchObject({ reason: "finished", placements: [
      { player: "anna", placement: 1 }, { player: "carl", placement: 2 }, { player: "ben", placement: 3 }] });
  });

  it("a rematch keeps the game and its rules and proposes the order of the last turn", async () => {
    await started();
    await r.send("h", turn(1, "anna", null, { winner: "anna", rematch_order: ["carl", "ben", "anna"] }));
    await r.send("h", { type: "rematch" });
    expect(r.core.phase).toBe("lobby");
    expect(r.last("c", "lobby")).toMatchObject({ game: "x01", rules, order: ["carl", "ben", "anna"] });
  });

  it("does not drop the players of a lost site, the match can only be ended", async () => {
    await started();
    await r.send("h", turn(1, "anna", "carl"));
    r.drop("c");
    r.advance(LIMITS.REJOIN_WINDOW_MS + 1000);
    expect(r.last("h", "decision_needed")).toBeTruthy();
    await r.send("h", { type: "decision", choice: "continue" });
    expect(r.last("h", "rejected")).toMatchObject({ for: "decision", reason: "players cannot be dropped from an X01 match, end it instead" });
    await r.send("h", { type: "decision", choice: "abort" });
    expect(r.core.phase).toBe("aborted");
  });
});

describe("state hashes", () => {
  it("equal hashes pass, differing hashes abort the match", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    await r.send("h", { type: "ack", seq: 1, hash: "aa" });
    await r.send("c", { type: "ack", seq: 1, hash: "aa" });
    expect(r.core.phase).toBe("playing");
    await r.send("c", turn(2, "carl", "ben"));
    await r.send("h", { type: "ack", seq: 2, hash: "aa" });
    await r.send("c", { type: "ack", seq: 2, hash: "bb" });
    expect(r.last("h", "desync")).toMatchObject({ seq: 2, hashes: { Home: "aa", Club: "bb" } });
    expect(r.last("h", "ended")).toMatchObject({ reason: "desync" });
    expect(r.core.phase).toBe("aborted");
  });
});

describe("disconnects", () => {
  it("pauses, then resumes when the site rejoins and replays missed turns", async () => {
    await startedMatch();
    const token = r.token("c");
    r.drop("c");
    expect(r.core.phase).toBe("paused");
    expect(r.last("h", "paused")).toMatchObject({ site: "Club", reason: "disconnect" });
    await r.send("h", turn(2, "anna", "carl"));
    expect(r.last("h", "turn_rejected").reason).toContain("paused");
    await r.hello("c2", "rejoin", "Club", { token, last_seq: 0, epoch: 0 });
    expect(r.last("c2", "welcome")).toMatchObject({ site: "Club", host: false });
    expect(r.last("c2", "started")).toBeTruthy();
    expect(r.last("h", "resumed")).toMatchObject({ site: "Club" });
    expect(r.core.phase).toBe("playing");
  });

  it("replays the turns the site missed", async () => {
    await startedMatch();
    const token = r.token("c");
    await r.send("h", turn(1, "anna", "carl"));
    r.drop("c");
    await r.hello("c2", "rejoin", "Club", { token, last_seq: 0, epoch: 0 });
    expect(r.frames("c2", "turn")).toHaveLength(1);
    expect(r.last("c2", "turn")).toMatchObject({ seq: 1, player: "anna" });
  });

  it("refuses a rejoin with the wrong token", async () => {
    await startedMatch();
    r.drop("c");
    await r.hello("c2", "rejoin", "Club", { token: "wrong", last_seq: 0, epoch: 0 });
    expect(r.closed.c2).toBe(CLOSE.UNAUTHORIZED);
  });

  it("asks the host after the window and continues without the site", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    r.drop("c");
    r.advance(LIMITS.REJOIN_WINDOW_MS);
    expect(r.last("h", "decision_needed")).toMatchObject({ sites: [{ site: "Club", players: ["carl"] }] });
    await r.send("h", { type: "decision", choice: "continue" });
    expect(r.last("h", "site_dropped")).toMatchObject({ next_player: "ben", sites: [{ site: "Club", players: ["carl"] }] });
    expect(r.core.phase).toBe("playing");
    await r.send("h", turn(2, "ben", "anna"));
    expect(r.last("h", "turn_ok")).toBeTruthy();
  });

  it("the match ends when the dropped site's players were all but one", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.send("h", { type: "lobby_set_players", players: ["anna"] });
    await r.send("c", { type: "lobby_set_players", players: ["carl"] });
    await r.send("h", { type: "lobby_start", lives: 3, order: ["anna", "carl"] });
    r.drop("c");
    r.advance(LIMITS.REJOIN_WINDOW_MS);
    await r.send("h", { type: "decision", choice: "continue" });
    expect(r.last("h", "ended")).toMatchObject({ reason: "finished", placements: [{ player: "anna", placement: 1 }, { player: "carl", placement: 2 }] });
  });

  it("the host can abort instead", async () => {
    await startedMatch();
    r.drop("c");
    r.advance(LIMITS.REJOIN_WINDOW_MS);
    await r.send("h", { type: "decision", choice: "abort" });
    expect(r.last("h", "ended")).toMatchObject({ reason: "aborted", placements: [] });
    expect(r.core.phase).toBe("aborted");
  });

  it("only the host decides", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.hello("d", "join", "Third");
    await r.send("h", { type: "lobby_set_players", players: ["anna"] });
    await r.send("c", { type: "lobby_set_players", players: ["carl"] });
    await r.send("d", { type: "lobby_set_players", players: ["ben"] });
    await r.send("h", { type: "lobby_start", lives: 3, order: ["anna", "carl", "ben"] });
    r.drop("c");
    r.advance(LIMITS.REJOIN_WINDOW_MS);
    await r.send("d", { type: "decision", choice: "continue" });
    expect(r.last("d", "rejected")).toBeTruthy();
  });

  it("a dropped host ends the match once the window is over", async () => {
    await startedMatch();
    r.drop("h");
    r.advance(LIMITS.REJOIN_WINDOW_MS);
    expect(r.core.phase).toBe("aborted");
  });

  it("a site that leaves is dropped without waiting for the window", async () => {
    await startedMatch();
    await r.send("c", { type: "leave" });
    r.advance(0);
    expect(r.last("h", "decision_needed")).toBeTruthy();
  });
});

describe("persistence", () => {
  it("a restored state behaves the same", async () => {
    await startedMatch();
    await r.send("h", turn(1, "anna", "carl"));
    const restored = new MatchCore(JSON.parse(JSON.stringify(r.core.s)), (r.core as unknown as { deps: never }).deps);
    r.core = restored;
    await r.send("c", turn(2, "carl", "ben"));
    expect(r.last("c", "turn_ok")).toMatchObject({ seq: 2 });
  });
});

describe("linked locations", () => {
  it("a ticket lets a site join without the password, once", async () => {
    await r.hello("h", "create", "Home");
    const ticket = (await r.core.issueTicket()) as string;
    expect(ticket).toHaveLength(32);
    await r.hello("c", "join", "Club", { password: undefined, ticket });
    expect(r.last("c", "welcome")).toMatchObject({ host: false });
    await r.hello("d", "join", "Other", { password: undefined, ticket });
    expect(r.closed.d).toBe(CLOSE.UNAUTHORIZED);
  });

  it("a ticket survives a name that is already taken", async () => {
    await r.hello("h", "create", "Home");
    const ticket = (await r.core.issueTicket()) as string;
    await r.hello("x", "join", "Home", { password: undefined, ticket });
    expect(r.closed.x).toBe(CLOSE.CONFLICT);
    await r.hello("c", "join", "Club", { password: undefined, ticket });
    expect(r.last("c", "welcome")).toMatchObject({ host: false });
  });

  it("a ticket runs out and a wrong one counts as a failed hello", async () => {
    await r.hello("h", "create", "Home");
    const ticket = (await r.core.issueTicket()) as string;
    r.advance(LIMITS.TICKET_TTL_MS + 1);
    await r.hello("c", "join", "Club", { password: undefined, ticket });
    expect(r.closed.c).toBe(CLOSE.UNAUTHORIZED);
    await r.hello("d", "join", "Club", { password: undefined, ticket: "f".repeat(32) });
    expect(r.core.s.failedHellos).toBe(2);
  });

  it("tickets are only issued while the match is in the lobby, and only a few at a time", async () => {
    expect(await r.core.issueTicket()).toBeNull();               // reserved
    await r.hello("h", "create", "Home");
    for (let i = 0; i < LIMITS.MAX_TICKETS; i++) expect(await r.core.issueTicket()).not.toBeNull();
    expect(await r.core.issueTicket()).toBeNull();
    await startedMatch();
    expect(await r.core.issueTicket()).toBeNull();               // playing
  });

  it("reports what the list of open matches shows", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.send("h", { type: "lobby_set_players", players: ["anna", "ben"] });
    expect(r.core.status()).toEqual({ phase: "lobby", host: "Home", game: "elimination", sites: 2, players: 2 });
  });
});

describe("ready", () => {
  it("is passed on to everybody, the host always counts as ready", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    expect(r.last("h", "lobby").sites).toEqual([
      { site: "Home", players: [], connected: true, ready: true },
      { site: "Club", players: [], connected: true, ready: false },
    ]);
    await r.send("c", { type: "lobby_set_ready", ready: true });
    expect((r.last("h", "lobby").sites as { ready: boolean }[]).map((x) => x.ready)).toEqual([true, true]);
    await r.send("c", { type: "lobby_set_ready", ready: false });
    expect((r.last("h", "lobby").sites as { ready: boolean }[])[1].ready).toBe(false);
  });

  it("is withdrawn when the site changes its players", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.send("c", { type: "lobby_set_ready", ready: true });
    await r.send("c", { type: "lobby_set_players", players: ["carl"] });
    expect((r.last("h", "lobby").sites as { ready: boolean }[])[1].ready).toBe(false);
  });

  it("only counts in the lobby, and does not hold the start back", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    await r.send("h", { type: "lobby_set_players", players: ["anna", "ben"] });
    await r.send("h", { type: "lobby_start", lives: 3, order: ["anna", "ben"] });
    expect(r.last("h", "started")).toBeDefined();                 // the guest was not ready
    await r.send("c", { type: "lobby_set_ready", ready: true });
    expect(r.last("c", "rejected")).toMatchObject({ for: "lobby_set_ready" });
  });
});

describe("voice tickets", () => {
  it("a site gets one with its match token, and it opens the voice room for that site only", async () => {
    await r.hello("h", "create", "Home");
    await r.hello("c", "join", "Club");
    const ticket = (await r.core.issueVoiceTicket("Club", r.token("c"))) as string;
    expect(ticket).toHaveLength(32);
    expect(await r.core.voiceTicketOk("Club", ticket)).toBe(true);
    expect(await r.core.voiceTicketOk("Home", ticket)).toBe(false);
    expect(await r.core.voiceTicketOk("Club", "f".repeat(32))).toBe(false);
    expect(JSON.stringify(r.core.s)).not.toContain(ticket);           // only its hash is kept
  });

  it("a new ticket replaces the old one", async () => {
    await r.hello("h", "create", "Home");
    const first = (await r.core.issueVoiceTicket("Home", r.token("h"))) as string;
    const second = (await r.core.issueVoiceTicket("Home", r.token("h"))) as string;
    expect(await r.core.voiceTicketOk("Home", first)).toBe(false);
    expect(await r.core.voiceTicketOk("Home", second)).toBe(true);
  });

  it("is refused for a wrong token, an unknown site or a match that is over, and wrong tries count", async () => {
    await r.hello("h", "create", "Home");
    expect(await r.core.issueVoiceTicket("Home", "nope")).toBeNull();
    expect(await r.core.issueVoiceTicket("Nobody", r.token("h"))).toBeNull();
    expect(r.core.s.failedHellos).toBe(2);
    const ticket = (await r.core.issueVoiceTicket("Home", r.token("h"))) as string;
    await r.send("h", { type: "leave" });
    expect(await r.core.voiceTicketOk("Home", ticket)).toBe(false);   // the lobby ended with its host
    expect(await r.core.issueVoiceTicket("Home", r.token("h"))).toBeNull();
  });

  it("locks after too many wrong tokens", async () => {
    await r.hello("h", "create", "Home");
    for (let i = 0; i < LIMITS.MAX_FAILED_HELLOS; i++) await r.core.issueVoiceTicket("Home", "nope");
    expect(await r.core.issueVoiceTicket("Home", r.token("h"))).toBeNull();
    r.advance(LIMITS.LOCK_MS + 1);
    expect(await r.core.issueVoiceTicket("Home", r.token("h"))).not.toBeNull();
  });
});
