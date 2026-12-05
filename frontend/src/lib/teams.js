// Teams of a turn game (breakfast/turn_match.py): the players of a setup page split into teams of equal size.

export const TEAM_LETTERS = ['A', 'B', 'C', 'D'];
export const MAX_TEAMS = 4;

// The team of every player: the ones already placed keep their team, a new player goes to the smallest team.
export function placePlayers(gamePlayers, teamOf, teamCount) {
  const placed = {};
  const sizes = Array(teamCount).fill(0);
  for (const name of gamePlayers) {
    const team = teamOf[name];
    if (team !== undefined && team < teamCount) { placed[name] = team; sizes[team]++; }
  }
  for (const name of gamePlayers) {
    if (placed[name] !== undefined) continue;
    const team = sizes.indexOf(Math.min(...sizes));
    placed[name] = team;
    sizes[team]++;
  }
  return placed;
}

// The teams as lists of names in the order of the players, or null when they are not of equal size or one is empty.
export function buildTeams(gamePlayers, teamOf, teamCount) {
  const teams = Array.from({ length: teamCount }, () => []);
  for (const name of gamePlayers) teams[teamOf[name] ?? 0].push(name);
  const size = teams[0].length;
  if (!size || teams.some((team) => team.length !== size)) return null;
  return teams;
}

// Put the teams in a random order and the players of every team too ("Random order").
export function shuffled(arr) {
  const result = arr.slice();
  for (let i = result.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}
