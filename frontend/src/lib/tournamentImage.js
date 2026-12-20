// The summary of a tournament and its bracket drawn as PNG pictures, like the X01 match summary: on a canvas
// instead of copied from the page, so the pictures do not depend on the glass and blur effects of the screen.
import { shownName } from './util.js';
import { token, round, fit, pageFont, loadCrown, saveCanvas } from './summaryImage.js';

const PAD = 48, SCALE = 2;

function colors() {
  return {
    bg: token('--bg', '#17171f'), text: token('--text', '#e8e8f0'), muted: token('--muted', '#85859e'),
    accent: token('--accent', '#8bc34a'), green: token('--green', '#4ade80'), yellow: token('--yellow', '#fbbf24'),
    line: 'rgba(255, 255, 255, 0.14)', panel: 'rgba(255, 255, 255, 0.06)',
  };
}

function canvasOf(width, height, bg) {
  const canvas = document.createElement('canvas');
  canvas.width = width * SCALE;
  canvas.height = height * SCALE;
  const ctx = canvas.getContext('2d');
  ctx.scale(SCALE, SCALE);
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);
  ctx.textBaseline = 'alphabetic';
  return { canvas, ctx };
}

// The heading of both pictures: the title, the line below it, and the chips on the right.
function heading(ctx, c, font, width, title, sub, chips) {
  ctx.font = font(800, 40);
  ctx.fillStyle = c.text;
  ctx.fillText(fit(ctx, title, width - 2 * PAD - 300), PAD, PAD + 40);
  ctx.font = font(400, 24);
  ctx.fillStyle = c.muted;
  ctx.fillText(fit(ctx, sub, width - 2 * PAD - 300), PAD, PAD + 76);
  let x = width - PAD;
  for (const label of [...chips].reverse()) {
    ctx.font = font(700, 22);
    const w = ctx.measureText(label).width + 36;
    x -= w;
    round(ctx, x, PAD + 6, w, 40, 20);
    ctx.fillStyle = c.panel; ctx.fill(); ctx.strokeStyle = c.line; ctx.lineWidth = 1; ctx.stroke();
    ctx.fillStyle = c.text; ctx.fillText(label, x + 18, PAD + 34);
    x -= 10;
  }
  return PAD + 76 + 36;
}

function footer(ctx, c, font, width, height) {
  ctx.font = font(600, 22);
  ctx.fillStyle = c.muted;
  ctx.textAlign = 'right';
  ctx.fillText('Breakfast', width - PAD, height - PAD / 2 - 6);
  ctx.textAlign = 'left';
}

function crownOver(ctx, crown, left, baseline, size) {
  if (!crown) return;
  const w = 1.3 * size;
  ctx.save();
  ctx.shadowColor = 'rgba(0, 0, 0, 0.55)'; ctx.shadowBlur = 5; ctx.shadowOffsetY = 2;
  ctx.drawImage(crown, left - 0.6 * size, baseline - size - 0.6 * size, w, w * crown.naturalHeight / crown.naturalWidth);
  ctx.restore();
}

// `data`: `title`, `sub`, `chips`, `podium` ([{ label, name, prize }], 1st first), `columns` ({ label, show, best }),
// `rows` (the players in table order), `isBest(column, row)`, `highlights` ({ label, value, unit, names }),
// `walkovers` (lines of text), `walkoverTitle`, `playerLabel`, `crown`.
export function drawTournamentSummary(data) {
  const { title, sub, chips, podium, columns, rows, isBest, highlights, walkovers, walkoverTitle, playerLabel, crown } = data;
  const c = colors();
  const family = pageFont();
  const font = (weight, size) => `${weight} ${size}px ${family}`;
  const WIDTH = 1400, inner = WIDTH - 2 * PAD;

  const podH = podium.length ? 150 : 0;
  const headH = 60, rowH = 56;
  const tableH = headH + rows.length * rowH + 8;
  const hlCols = Math.min(5, Math.max(1, highlights.length));
  const hlW = (inner - (hlCols - 1) * 16) / hlCols;
  const hlRows = Math.ceil(highlights.length / hlCols);
  const woH = walkovers.length ? 44 + walkovers.length * 34 + 16 : 0;
  const height = PAD + 112 + (podH ? podH + 28 : 0) + tableH + 28 + hlRows * 136 + (woH ? woH + 12 : 0) + 24 + PAD / 2;

  const { canvas, ctx } = canvasOf(WIDTH, height, c.bg);
  let y = heading(ctx, c, font, WIDTH, title, sub, chips);

  // The podium: one box per paying or decided place, 1st outlined.
  if (podH) {
    const gap = 16, boxW = (inner - (podium.length - 1) * gap) / podium.length;
    podium.forEach((p, i) => {
      const bx = PAD + i * (boxW + gap);
      round(ctx, bx, y, boxW, podH, 22);
      ctx.fillStyle = i === 0 ? 'rgba(74, 222, 128, 0.12)' : c.panel; ctx.fill();
      ctx.strokeStyle = i === 0 ? c.green : c.line; ctx.lineWidth = i === 0 ? 3 : 1; ctx.stroke();
      ctx.textAlign = 'center';
      ctx.font = font(700, 22); ctx.fillStyle = c.muted;
      ctx.fillText(p.label, bx + boxW / 2, y + 36);
      ctx.font = font(800, 40); ctx.fillStyle = i === 0 ? c.green : c.text;
      const name = fit(ctx, p.name ? shownName(p.name) : '—', boxW - 40);
      ctx.fillText(name, bx + boxW / 2, y + 92);
      if (i === 0 && p.name) crownOver(ctx, crown, bx + boxW / 2 - ctx.measureText(name).width / 2, y + 92, 40);
      if (p.prize) { ctx.font = font(700, 26); ctx.fillStyle = c.yellow; ctx.fillText(p.prize, bx + boxW / 2, y + 130); }
      ctx.textAlign = 'left';
    });
    y += podH + 28;
  }

  // The table: one row per player, one column per figure.
  round(ctx, PAD, y, inner, tableH, 22);
  ctx.fillStyle = c.panel; ctx.fill(); ctx.strokeStyle = c.line; ctx.lineWidth = 1; ctx.stroke();
  const nameW = 200, colW = (inner - 32 - nameW) / Math.max(1, columns.length);
  const colX = (k) => PAD + 16 + nameW + k * colW;
  ctx.font = font(600, 19); ctx.fillStyle = c.muted;
  ctx.fillText(playerLabel, PAD + 16, y + 38);
  columns.forEach((col, k) => ctx.fillText(fit(ctx, col.label, colW - 12), colX(k), y + 38));
  rows.forEach((row, r) => {
    const ry = y + headH + r * rowH;
    ctx.strokeStyle = c.line;
    ctx.beginPath(); ctx.moveTo(PAD + 16, ry); ctx.lineTo(PAD + inner - 16, ry); ctx.stroke();
    ctx.font = font(row.place === 1 ? 800 : 600, 26); ctx.fillStyle = row.place === 1 ? c.green : c.text;
    ctx.fillText(fit(ctx, shownName(row.name), nameW - 16), PAD + 16, ry + 37);
    columns.forEach((col, k) => {
      ctx.font = font(700, 26);
      ctx.fillStyle = isBest(col, row) ? c.accent : row.figures ? c.text : c.muted;
      ctx.fillText(fit(ctx, String(col.show(row)), colW - 12), colX(k), ry + 37);
    });
  });
  y += tableH + 28;

  highlights.forEach((h, i) => {
    const hx = PAD + (i % hlCols) * (hlW + 16), hy = y + Math.floor(i / hlCols) * 136;
    round(ctx, hx, hy, hlW, 120, 18);
    ctx.fillStyle = c.panel; ctx.fill(); ctx.strokeStyle = c.line; ctx.lineWidth = 1; ctx.stroke();
    ctx.font = font(400, 20); ctx.fillStyle = c.muted;
    ctx.fillText(fit(ctx, h.label, hlW - 32), hx + 16, hy + 30);
    ctx.font = font(700, 36); ctx.fillStyle = c.text;
    ctx.fillText(fit(ctx, `${h.value}${h.unit ? ' ' + h.unit : ''}`, hlW - 32), hx + 16, hy + 72);
    ctx.font = font(400, 20); ctx.fillStyle = c.muted;
    ctx.fillText(fit(ctx, h.names.map(shownName).join(', '), hlW - 32), hx + 16, hy + 104);
  });
  y += hlRows * 136;

  if (woH) {
    y += 12;
    round(ctx, PAD, y, inner, woH, 18);
    ctx.fillStyle = c.panel; ctx.fill(); ctx.strokeStyle = c.line; ctx.lineWidth = 1; ctx.stroke();
    ctx.font = font(600, 20); ctx.fillStyle = c.muted;
    ctx.fillText(walkoverTitle, PAD + 16, y + 34);
    ctx.font = font(400, 22); ctx.fillStyle = c.text;
    walkovers.forEach((line, k) => ctx.fillText(fit(ctx, line, inner - 32), PAD + 16, y + 44 + 34 * (k + 1) - 8));
  }

  footer(ctx, c, font, WIDTH, height);
  return canvas;
}

// `data`: `title`, `sub`, `chips`, `rounds` (as the snapshot has them), `roundTitle(r, i)`, `legsTitle(r, i)`,
// `seatText(m, name, r)` (the name, or Bye / … for an empty seat), `markOf(m, name)` (absent / Walkover or ''),
// `prizeLine(r, i)` (the amounts a match pays, or ''), `wonOf(r, i, m, name)` (the amount a player won, or ''),
// `thirdTitle` and `thirdNote` (after a semi-final walkover 3rd is given without a match: a plain box, no lines);
// with a group stage `groups` ([{ title, table }]), `advance`, `groupColumns` ({ label, show }) and `groupStageTitle`:
// the final group tables below the bracket.
export function drawBracket(data) {
  const { title, sub, chips, rounds, roundTitle, legsTitle, seatText, markOf, prizeLine, wonOf, thirdTitle, thirdNote,
    groups = [], advance = 1, groupColumns = [], groupStageTitle = '' } = data;
  const c = colors();
  const family = pageFont();
  const font = (weight, size) => `${weight} ${size}px ${family}`;
  const COL = 290, GAP = 70, SEAT = 46, CARD = 2 * SEAT, SLOT = CARD + 30;
  const last = rounds.length - 1;
  const third = rounds.length >= 2 && rounds[last].length === 2 ? rounds[last][1] : null;
  const thirdDirect = !!third && rounds[last - 1].some((m) => m.walkover);
  const WIDTH = Math.max(900, 2 * PAD + rounds.length * COL + (rounds.length - 1) * GAP);

  const top0 = PAD + 112 + 64;              // below the heading and the round titles
  const centers = [rounds[0].map((_, i) => top0 + i * SLOT + CARD / 2)];
  for (let r = 1; r < rounds.length; r++) {
    centers.push(rounds[r].slice(0, r === last ? 1 : undefined).map((_, i) => (centers[r - 1][2 * i] + centers[r - 1][2 * i + 1]) / 2));
  }
  const finalY = centers[last][0];
  const thirdTop = third ? finalY + CARD / 2 + 40 + 64 : 0;   // below the final's prize line, with its own title
  if (third) centers[last].push(thirdTop + CARD / 2);
  const bottom = Math.max(top0 + rounds[0].length * SLOT, third ? thirdTop + CARD + 40 : 0);
  // The group tables: as many side by side as fit, each a panel with a row per player.
  const G_W = 520, G_GAP = 24, G_HEAD = 76, G_ROW = 40;
  const perRow = Math.max(1, Math.floor((WIDTH - 2 * PAD + G_GAP) / (G_W + G_GAP)));
  const gRows = Math.ceil(groups.length / perRow);
  const gMax = Math.max(0, ...groups.map((g) => g.table.length));
  const gPanel = G_HEAD + gMax * G_ROW + 12;
  const groupsH = groups.length ? 52 + gRows * (gPanel + G_GAP) : 0;
  const height = bottom + groupsH + 24 + PAD / 2;

  const { canvas, ctx } = canvasOf(WIDTH, height, c.bg);
  heading(ctx, c, font, WIDTH, title, sub, chips);
  const colX = (r) => PAD + r * (COL + GAP);

  // The lines first, so the cards cover their ends.
  ctx.strokeStyle = 'rgba(232, 232, 240, 0.3)';
  ctx.lineWidth = 1.5;
  for (let r = 0; r < last; r++) {
    rounds[r].forEach((_, i) => {
      const x0 = colX(r) + COL, x1 = colX(r + 1), xm = (x0 + x1) / 2;
      ctx.beginPath();
      ctx.moveTo(x0, centers[r][i]); ctx.lineTo(xm, centers[r][i]); ctx.lineTo(xm, centers[r + 1][Math.floor(i / 2)]);
      ctx.lineTo(x1, centers[r + 1][Math.floor(i / 2)]);
      ctx.stroke();
    });
  }
  if (third && !thirdDirect) {
    // From where the line of the lower semi-final turns up to the final, down to the third-place match.
    const xm = (colX(last - 1) + COL + colX(last)) / 2;
    ctx.save();
    ctx.setLineDash([6, 6]);
    ctx.beginPath(); ctx.moveTo(xm, centers[last - 1][1]); ctx.lineTo(xm, centers[last][1]); ctx.lineTo(colX(last), centers[last][1]); ctx.stroke();
    ctx.restore();
  }

  rounds.forEach((matches, r) => {
    ctx.font = font(600, 20); ctx.fillStyle = c.muted;
    ctx.fillText(fit(ctx, roundTitle(r, 0).toUpperCase(), COL), colX(r), top0 - 38);
    ctx.font = font(400, 18);
    ctx.fillText(fit(ctx, legsTitle(r), COL), colX(r), top0 - 14);
    matches.forEach((m, i) => {
      const x = colX(r), cy = centers[r][i], y = cy - CARD / 2;
      if (r === last && i === 1) {
        ctx.font = font(600, 20); ctx.fillStyle = c.muted;
        ctx.fillText(fit(ctx, (thirdDirect ? thirdTitle : roundTitle(r, 1)).toUpperCase(), COL), x, y - 38);
        ctx.font = font(400, 18);
        ctx.fillText(fit(ctx, thirdDirect ? thirdNote : legsTitle(r, 1), COL), x, y - 14);
      }
      if (r === last && i === 1 && thirdDirect) {
        // 3rd without a match: one seat with the player who takes it.
        ctx.save();
        ctx.globalAlpha = 0.6;
        round(ctx, x, y, COL, SEAT, 12);
        ctx.fillStyle = m.winner ? 'rgba(74, 222, 128, 0.12)' : c.panel; ctx.fill();
        ctx.strokeStyle = c.line; ctx.lineWidth = 1; ctx.stroke();
        ctx.restore();
        const amount = wonOf(r, i, m, m.winner);
        ctx.font = font(700, 22); ctx.textAlign = 'right'; ctx.fillStyle = c.yellow;
        if (amount) ctx.fillText(amount, x + COL - 14, y + 31);
        ctx.textAlign = 'left';
        ctx.font = m.winner ? font(700, 22) : `italic 400 22px ${family}`;
        ctx.fillStyle = m.winner ? c.green : c.muted;
        ctx.fillText(fit(ctx, m.winner ? shownName(m.winner) : '…', COL - 40 - (amount ? ctx.measureText(amount).width : 0)), x + 14, y + 31);
        const prize = prizeLine(r, i);
        if (prize) {
          ctx.font = font(700, 18); ctx.fillStyle = c.yellow; ctx.textAlign = 'center';
          ctx.fillText(fit(ctx, prize, COL), x + COL / 2, y + SEAT + 26);
          ctx.textAlign = 'left';
        }
        return;
      }
      ctx.save();
      if (m.bye) ctx.globalAlpha = 0.6;
      round(ctx, x, y, COL, CARD, 12);
      ctx.fillStyle = c.panel; ctx.fill();
      ctx.save(); ctx.clip();
      [m.a, m.b].forEach((name, side) => {
        const sy = y + side * SEAT;
        const won = m.winner && name && name === m.winner;
        if (won) { ctx.fillStyle = 'rgba(74, 222, 128, 0.12)'; ctx.fillRect(x, sy, COL, SEAT); }
        if (side) { ctx.strokeStyle = c.line; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(x, sy); ctx.lineTo(x + COL, sy); ctx.stroke(); }
        const mark = markOf(m, name);
        const amount = wonOf(r, i, m, name);
        const legs = !mark && name && m.legs && m.legs[name] != null ? String(m.legs[name]) : '';
        ctx.textAlign = 'right';
        let right = x + COL - 14;
        if (mark) {
          ctx.font = `italic 400 18px ${family}`; ctx.fillStyle = c.muted;
          ctx.fillText(mark, right, sy + 30);
          right -= ctx.measureText(mark).width + 12;
        } else {
          ctx.font = font(700, 22); ctx.fillStyle = won ? c.green : c.muted;
          if (legs) { ctx.fillText(legs, right, sy + 31); right -= ctx.measureText(legs).width + 12; }
          if (amount) {
            ctx.fillStyle = c.yellow; ctx.fillText(amount, right, sy + 31);
            right -= ctx.measureText(amount).width + 12;
          }
        }
        ctx.textAlign = 'left';
        if (name) { ctx.font = font(won ? 700 : 400, 22); ctx.fillStyle = won ? c.green : m.winner ? c.muted : c.text; }
        else { ctx.font = `italic 400 22px ${family}`; ctx.fillStyle = c.muted; }
        ctx.fillText(fit(ctx, seatText(m, name, r), right - x - 26), x + 14, sy + 31);
      });
      ctx.restore();
      round(ctx, x, y, COL, CARD, 12);
      ctx.strokeStyle = c.line; ctx.lineWidth = 1; ctx.stroke();
      ctx.restore();
      const prize = prizeLine(r, i);
      if (prize) {
        ctx.font = font(700, 18); ctx.fillStyle = c.yellow; ctx.textAlign = 'center';
        ctx.fillText(fit(ctx, prize, COL), x + COL / 2, y + CARD + 26);
        ctx.textAlign = 'left';
      }
    });
  });

  if (groups.length) {
    let gy = bottom + 20;
    ctx.font = font(600, 20); ctx.fillStyle = c.muted;
    ctx.fillText(groupStageTitle.toUpperCase(), PAD, gy + 20);
    gy += 40;
    const nameW = 150, colW = (G_W - 32 - 30 - nameW) / Math.max(1, groupColumns.length);
    groups.forEach((g, k) => {
      const gx = PAD + (k % perRow) * (G_W + G_GAP), top = gy + Math.floor(k / perRow) * (gPanel + G_GAP);
      round(ctx, gx, top, G_W, gPanel, 16);
      ctx.fillStyle = c.panel; ctx.fill(); ctx.strokeStyle = c.line; ctx.lineWidth = 1; ctx.stroke();
      ctx.font = font(600, 18); ctx.fillStyle = c.muted;
      ctx.fillText(g.title.toUpperCase(), gx + 16, top + 30);
      ctx.textAlign = 'right';
      ctx.font = font(600, 16);
      groupColumns.forEach((col, j) => ctx.fillText(col.label, gx + 16 + 30 + nameW + (j + 1) * colW, top + 60));
      g.table.forEach((row, n) => {
        const ry = top + G_HEAD + n * G_ROW;
        ctx.strokeStyle = c.line;
        ctx.beginPath(); ctx.moveTo(gx + 16, ry); ctx.lineTo(gx + G_W - 16, ry); ctx.stroke();
        const through = n < advance;
        ctx.textAlign = 'left';
        ctx.font = font(600, 18); ctx.fillStyle = through ? c.green : c.muted;
        ctx.fillText(String(n + 1), gx + 16, ry + 27);
        ctx.font = font(through ? 700 : 400, 20); ctx.fillStyle = through ? c.green : c.text;
        ctx.fillText(fit(ctx, shownName(row.name), nameW - 8), gx + 16 + 30, ry + 27);
        ctx.textAlign = 'right';
        ctx.font = font(600, 18);
        groupColumns.forEach((col, j) => ctx.fillText(String(col.show(row)), gx + 16 + 30 + nameW + (j + 1) * colW, ry + 27));
      });
      ctx.textAlign = 'left';
    });
  }

  footer(ctx, c, font, WIDTH, height);
  return canvas;
}

export async function saveTournamentSummaryImage(data, name) {
  await saveCanvas(drawTournamentSummary({ ...data, crown: await loadCrown() }), name);
}

export async function saveBracketImage(data, name) {
  await saveCanvas(drawBracket(data), name);
}
