// Where the badge of each dart marker goes. A dart is a small dot at its exact spot; its number or
// avatar sits in a round badge beside it, joined by a thin leader line. The badges of a group point
// away from the group's center, a lone dart gets its badge up and to the right. Every order of
// placing the darts is tried (a few orders for a crowded board), and for each dart 24 directions at
// two lengths: a leader that crosses another, runs over another dot, a badge on another dot, badge
// or leader, and a badge past the board edge all cost a lot, so the cheapest layout avoids them.
//
// Points are in board units (y down). `r` is the badge radius, `len` the leader length, `dotR`
// the dot radius, `edge` the radius a badge must stay inside. Returns per point { x, y, ux, uy }:
// the badge center and the unit vector from the dot towards it.

const STEP = 15;           // degrees between the directions tried
const MAX_FULL = 5;        // up to this many darts every order is tried

function distSeg(o, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1], l2 = dx * dx + dy * dy || 1;
  const t = Math.max(0, Math.min(1, ((o[0] - a[0]) * dx + (o[1] - a[1]) * dy) / l2));
  return Math.hypot(o[0] - a[0] - t * dx, o[1] - a[1] - t * dy);
}

function ccw(a, b, c) {
  return (c[1] - a[1]) * (b[0] - a[0]) - (b[1] - a[1]) * (c[0] - a[0]);
}

function crosses(a, b, c, d) {
  return (ccw(a, c, d) > 0) !== (ccw(b, c, d) > 0) && (ccw(a, b, c) > 0) !== (ccw(a, b, d) > 0);
}

function permutations(a) {
  if (a.length <= 1) return [a];
  return a.flatMap((x, i) => permutations([...a.slice(0, i), ...a.slice(i + 1)]).map((rest) => [x, ...rest]));
}

// The orders to try: all of them for a few darts, otherwise the given order, its reverse and the
// darts from the most crowded one outwards (and back).
function orders(pts) {
  const idx = [...pts.keys()];
  if (pts.length <= MAX_FULL) return permutations(idx);
  const crowd = idx.map((i) => pts.reduce((s, o, j) => (j === i ? s : s + 1 / (1 + Math.hypot(o[0] - pts[i][0], o[1] - pts[i][1]))), 0));
  const byCrowd = [...idx].sort((a, b) => crowd[b] - crowd[a]);
  return [idx, [...idx].reverse(), byCrowd, [...byCrowd].reverse()];
}

export function placeBadges(pts, { r, len, dotR, edge }) {
  const n = pts.length;
  if (!n) return [];
  const cx = pts.reduce((s, p) => s + p[0], 0) / n, cy = pts.reduce((s, p) => s + p[1], 0) / n;
  const prefs = pts.map((p, i) => {
    let near = Infinity;
    pts.forEach((o, j) => { if (j !== i) near = Math.min(near, Math.hypot(o[0] - p[0], o[1] - p[1])); });
    if (near > 2.5 * len || Math.hypot(p[0] - cx, p[1] - cy) < 1) return -45;
    return (Math.atan2(p[1] - cy, p[0] - cx) * 180) / Math.PI;
  });

  let bestAll = null;
  for (const order of orders(pts)) {
    const out = new Array(n);
    let total = 0;
    for (const i of order) {
      const p = pts[i];
      let best = null;
      [len, len * 1.35].forEach((l, li) => {
        for (let a = 0; a < 360; a += STEP) {
          const u = [Math.cos((a * Math.PI) / 180), Math.sin((a * Math.PI) / 180)];
          const q = [p[0] + u[0] * l, p[1] + u[1] * l];
          const s0 = [p[0] + u[0] * (dotR + 1.5), p[1] + u[1] * (dotR + 1.5)];
          const e = [q[0] - u[0] * r, q[1] - u[1] * r];
          const diff = Math.abs((((a - prefs[i]) % 360) + 540) % 360 - 180);
          let cost = (diff / STEP) * 0.8 + li * 3;
          pts.forEach((o, j) => {
            if (j === i) return;
            const d = Math.hypot(q[0] - o[0], q[1] - o[1]);
            if (d < r + dotR + 3) cost += 60 + (r + dotR + 3 - d) * 8;
            if (distSeg(o, s0, e) < dotR + 3) cost += 60;
          });
          out.forEach((b) => {
            if (!b) return;
            const d = Math.hypot(q[0] - b.q[0], q[1] - b.q[1]);
            if (d < 2 * r + 3) cost += 60 + (2 * r + 3 - d) * 10;
            if (crosses(s0, e, b.s0, b.e)) cost += 80;
            if (distSeg(q, b.s0, b.e) < r + 2) cost += 40;
            if (distSeg(b.q, s0, e) < r + 2) cost += 40;
          });
          if (Math.hypot(q[0], q[1]) > edge - r) cost += 100;
          if (!best || cost < best.cost) best = { cost, q, u, s0, e };
        }
      });
      out[i] = best;
      total += best.cost;
    }
    if (!bestAll || total < bestAll.total) bestAll = { total, out };
  }
  return bestAll.out.map((b) => ({ x: b.q[0], y: b.q[1], ux: b.u[0], uy: b.u[1] }));
}
