<script>
  import { t } from '../i18n.js';
  // Dartboard. By default a click turns into the same field string the
  // correction endpoints already accept (`T20`, `D16`, `25`, `50`, `0`), plus the point
  // that was hit ({ x, y }, unit = outer edge of the double ring, y up; null for a miss).
  // With `loupe` a pressed board shows a magnified piece around the finger above it and the
  // dart is placed where the press is let go.
  // With `readonly` it only displays `darts` ({ n, x, y }, unit = outer edge
  // of the double ring, y up): each dart is a small dot at its spot, its number sits in a badge beside
  // it on a thin leader line. With `small` (the correction board) the darts are dots with a small
  // number, and the one with `current` gets a highlighted ring.
  import { SEGMENT_ORDER, RINGS_MM, fieldAtMm } from '../dartboard.js';
  import { placeBadges } from '../dartMarkers.js';
  import AvatarArt from './AvatarArt.svelte';

  // Optional extras for games that play on the board: a dart can carry its own `color` (and a
  // `ring` of { color, dash } to tell players of similar colors apart, and a `label` instead of the
  // number, or `dot` for a small dot without a badge, `scored` makes it the accent color, or `avatar`
  // ({ name, color }) to show the avatar of the player in the badge, with the `label` in its center), `highlight` marks the
  // field of one number and dims the rest, `pointer` ({ angle, ms }) draws a needle from the
  // center that turns to `angle` degrees clockwise from the top in `ms` milliseconds.
  //
  // `zones` colors parts of the board: [{ n, color, parts, level }], `parts` any of 'double',
  // 'outerSingle', 'innerSingle', 'triple' (or 'all'), `level` 'strong' (what is open, pulses),
  // 'owned' (the field of a number that belongs to a player), 'danger' (a hit costs you, red
  // dashed) or 'dead' (darkened). `n` 25 and 50 are the outer bull and the bullseye.
  let { onSelect, disabled = false, readonly = false, loupe = false, darts = [], highlight = null, pointer = null,
        zones = [], small = false } = $props();

  const HALF = 200;           // viewBox is -200..200 on both axes
  const BOARD_R = 165;        // rendered radius of the double ring's outer edge
  const K = BOARD_R / RINGS_MM.DOUBLE_OUT;

  // Dart markers, sizes in mm on the real board.
  const DOT_R = 2.3 * K;
  const BADGE_R = 10 * K;
  const AVATAR_R = BADGE_R * 1.15;
  const LEAD = 36 * K;
  const EDGE = HALF - 4;      // a badge stays inside the picture
  const TAG_R = 5;            // the small number of the correction board
  const TAG_AVATAR_R = 7;

  let hover = $state('');
  let press = $state(null);   // while the board is pressed: { x, y } in mm (y down) and { px, py } in pixels inside the wrapper
  let wrap = $state(null);

  const LOUPE_SIZE = 120;     // px
  const LOUPE_MM = 30;        // the piece of the board the magnifier shows, in mm

  function point(rMm, deg) {
    const a = (deg * Math.PI) / 180;
    return [rMm * K * Math.sin(a), -rMm * K * Math.cos(a)];
  }

  function band(rInMm, rOutMm, a0, a1) {
    const [x0, y0] = point(rOutMm, a0);
    const [x1, y1] = point(rOutMm, a1);
    const [x2, y2] = point(rInMm, a1);
    const [x3, y3] = point(rInMm, a0);
    const rOut = rOutMm * K, rIn = rInMm * K;
    return `M${x0},${y0} A${rOut},${rOut} 0 0 1 ${x1},${y1} L${x2},${y2} A${rIn},${rIn} 0 0 0 ${x3},${y3} Z`;
  }

  const segments = SEGMENT_ORDER.map((n, i) => {
    const a0 = i * 18 - 9, a1 = i * 18 + 9;
    const dark = i % 2 === 0;
    const [tx, ty] = point(RINGS_MM.DOUBLE_OUT + 14, i * 18);
    return {
      n, tx, ty,
      single: dark ? '#1d1d22' : '#e6dcc0',
      ring: dark ? '#b8372c' : '#2f8a5a',
      outer: band(RINGS_MM.DOUBLE_IN, RINGS_MM.DOUBLE_OUT, a0, a1),
      triple: band(RINGS_MM.TRIPLE_IN, RINGS_MM.TRIPLE_OUT, a0, a1),
      outerSingle: band(RINGS_MM.TRIPLE_OUT, RINGS_MM.DOUBLE_IN, a0, a1),
      innerSingle: band(RINGS_MM.OUTER_BULL, RINGS_MM.TRIPLE_IN, a0, a1),
    };
  });

  const R = BOARD_R + 4;
  const disc = `M${-R},0 A${R},${R} 0 1 0 ${R},0 A${R},${R} 0 1 0 ${-R},0 Z`;
  let highlightPath = $derived.by(() => {
    const i = SEGMENT_ORDER.indexOf(highlight);
    return i < 0 ? null : band(RINGS_MM.OUTER_BULL, RINGS_MM.DOUBLE_OUT, i * 18 - 9, i * 18 + 9);
  });

  // Dark text on a light marker, light text on a dark one.
  function labelColor(color) {
    if (!color || !/^#[0-9a-f]{6}$/i.test(color)) return '#0c0c0f';
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16));
    return 0.299 * r + 0.587 * g + 0.114 * b > 140 ? '#0c0c0f' : '#ffffff';
  }

  // The darts with their badge (or small tag) placed: { d, px, py, bx, by, ux, uy, r }.
  let placed = $derived.by(() => {
    const list = darts.filter((d) => d.x != null && !d.dot);
    if (!list.length) return [];
    const pts = list.map((d) => [d.x * BOARD_R, -d.y * BOARD_R]);
    const r = small ? (list.some((d) => d.avatar) ? TAG_AVATAR_R : TAG_R) : (list.some((d) => d.avatar) ? AVATAR_R : BADGE_R);
    const len = small ? DOT_R + r + 3 : LEAD;
    const spots = placeBadges(pts, { r, len, dotR: DOT_R, edge: EDGE });
    return list.map((d, i) => ({ d, px: pts[i][0], py: pts[i][1], bx: spots[i].x, by: spots[i].y, ux: spots[i].ux, uy: spots[i].uy, r }));
  });
  let plainDots = $derived(darts.filter((d) => d.x != null && d.dot));

  const PARTS = ['double', 'outerSingle', 'triple', 'innerSingle'];

  // The zones as paths to draw: one per part of every zone.
  const BULL_PATHS = {
    25: `M${-RINGS_MM.OUTER_BULL * K},0 A${RINGS_MM.OUTER_BULL * K},${RINGS_MM.OUTER_BULL * K} 0 1 0 ${RINGS_MM.OUTER_BULL * K},0 A${RINGS_MM.OUTER_BULL * K},${RINGS_MM.OUTER_BULL * K} 0 1 0 ${-RINGS_MM.OUTER_BULL * K},0 Z `
      + `M${-RINGS_MM.BULL * K},0 A${RINGS_MM.BULL * K},${RINGS_MM.BULL * K} 0 1 1 ${RINGS_MM.BULL * K},0 A${RINGS_MM.BULL * K},${RINGS_MM.BULL * K} 0 1 1 ${-RINGS_MM.BULL * K},0 Z`,
    50: `M${-RINGS_MM.BULL * K},0 A${RINGS_MM.BULL * K},${RINGS_MM.BULL * K} 0 1 0 ${RINGS_MM.BULL * K},0 A${RINGS_MM.BULL * K},${RINGS_MM.BULL * K} 0 1 0 ${-RINGS_MM.BULL * K},0 Z`,
  };

  let zonePaths = $derived(zones.flatMap((z) => {
    if (z.n === 25 || z.n === 50) {
      return [{ key: `${z.n}-${z.level || 'strong'}`, d: BULL_PATHS[z.n], color: z.color, level: z.level || 'strong' }];
    }
    const seg = segments[SEGMENT_ORDER.indexOf(z.n)];
    if (!seg) return [];
    const parts = z.parts === 'all' || !z.parts ? PARTS : z.parts;
    const map = { double: seg.outer, outerSingle: seg.outerSingle, triple: seg.triple, innerSingle: seg.innerSingle };
    return parts.map((part) => ({ key: `${z.n}-${z.level || "strong"}-${part}`, d: map[part], color: z.color, level: z.level || 'strong' }));
  }));

  function mmFromEvent(e) {
    const rect = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - rect.left) / rect.width) * (2 * HALF) - HALF;
    const y = ((e.clientY - rect.top) / rect.height) * (2 * HALF) - HALF;
    return { x: x / K, y: y / K };
  }

  function track(e) {
    const mm = mmFromEvent(e);
    const box = wrap.getBoundingClientRect();
    press = { ...mm, px: e.clientX - box.left, py: e.clientY - box.top };
    hover = fieldAtMm(mm.x, mm.y);
  }

  function down(e) {
    if (readonly || disabled) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    track(e);
  }

  function move(e) {
    if (press) track(e);
    else if (!readonly && !disabled) { const { x, y } = mmFromEvent(e); hover = fieldAtMm(x, y); }
    else hover = '';
  }

  function up(e) {
    if (!press) return;
    const { x, y } = mmFromEvent(e);
    press = null;
    const field = fieldAtMm(x, y);
    onSelect(field, field === '0' ? null : { x: x / RINGS_MM.DOUBLE_OUT, y: -y / RINGS_MM.DOUBLE_OUT });
  }

  // The magnifier sits above the finger, below it when there is no room above.
  const loupeBox = $derived.by(() => {
    if (!loupe || !press || !wrap) return null;
    const left = Math.min(Math.max(press.px, LOUPE_SIZE / 2), wrap.clientWidth - LOUPE_SIZE / 2) - LOUPE_SIZE / 2;
    const above = press.py - LOUPE_SIZE - 28;
    return { left, top: above > -LOUPE_SIZE / 2 ? above : press.py + 36 };
  });

  function labelFor(field) {
    if (!field) return '';
    if (field === '0') return t('Miss');
    if (field === '25') return t('Bull (25)');
    if (field === '50') return t('D-Bull (50)');
    return field;
  }
</script>

{#snippet boardArt()}
    <circle r={BOARD_R + 4} fill="#0c0c0f" />
    {#each segments as s}
      <path d={s.innerSingle} fill={s.single} />
      <path d={s.outerSingle} fill={s.single} />
      <path d={s.triple} fill={s.ring} />
      <path d={s.outer} fill={s.ring} />
      <text x={s.tx} y={s.ty} class="num">{s.n}</text>
    {/each}
    <circle r={RINGS_MM.OUTER_BULL * K} fill="#2f8a5a" />
    <circle r={RINGS_MM.BULL * K} fill="#b8372c" />
    <g class="wires" fill="none">
      {#each [RINGS_MM.TRIPLE_IN, RINGS_MM.TRIPLE_OUT, RINGS_MM.DOUBLE_IN, RINGS_MM.DOUBLE_OUT, RINGS_MM.OUTER_BULL] as r}
        <circle r={r * K} />
      {/each}
    </g>
{/snippet}

<div class="board-wrap" class:disabled class:readonly bind:this={wrap}>
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <svg viewBox="{-HALF} {-HALF} {2 * HALF} {2 * HALF}" class="dartboard" class:interactive={!readonly && !disabled}
       aria-label={readonly ? t('Dartboard: darts on the board') : t('Dartboard: click where the dart landed')}
       onpointerdown={down} onpointermove={move} onpointerup={up}
       onpointercancel={() => (press = null)}
       onpointerleave={() => { if (!press) hover = ''; }}>
    {@render boardArt()}
    {#each zonePaths as z (z.key)}
      <path class="zone {z.level}" d={z.d} fill-rule="evenodd" style="--zone: {z.color || 'var(--accent)'}" />
    {/each}
    {#if highlightPath}
      <path class="dim" d="{disc} {highlightPath}" fill-rule="evenodd" />
      <path class="highlight" d={highlightPath} />
    {/if}
    {#if pointer}
      <g class="pointer" style="transform: rotate({pointer.angle}deg); transition: transform {pointer.ms}ms cubic-bezier(0.15, 0.7, 0.15, 1)">
        <line x1="0" y1="0" x2="0" y2={-(BOARD_R - 10)} />
        <path d="M-10,{-(BOARD_R + 16)} L10,{-(BOARD_R + 16)} L0,{-(BOARD_R - 6)} Z" />
        <circle r="9" />
      </g>
    {/if}
    {#each plainDots as d (d.n)}
      <g class="dart" style="transform: translate({d.x * BOARD_R}px, {-d.y * BOARD_R}px)">
        <circle class="dart-dot" class:scored={d.scored > 0} r="5" />
      </g>
    {/each}
    {#if small}
      {#each placed as m (m.d.n)}
        <g class="mark tag" style="transform: translate({m.bx}px, {m.by}px)">
          {#if m.d.avatar}
            <circle class="avatar-back" r={m.r} />
            <svg x={-(m.r - 1)} y={-(m.r - 1)} width={2 * (m.r - 1)} height={2 * (m.r - 1)} viewBox="-50 -50 100 100"><AvatarArt name={m.d.avatar.name} color={m.d.avatar.color} /></svg>
          {:else}
            <text class="tag-n">{m.d.label ?? m.d.n}</text>
          {/if}
        </g>
      {/each}
    {:else}
      {#each placed as m (m.d.n)}
        <g class="mark" style="transform: translate({m.px}px, {m.py}px)">
          <line class="lead-back" x1={m.ux * (DOT_R + 1.5)} y1={m.uy * (DOT_R + 1.5)} x2={m.bx - m.px - m.ux * m.r} y2={m.by - m.py - m.uy * m.r} />
          <line class="lead" x1={m.ux * (DOT_R + 1.5)} y1={m.uy * (DOT_R + 1.5)} x2={m.bx - m.px - m.ux * m.r} y2={m.by - m.py - m.uy * m.r} />
        </g>
      {/each}
      {#each placed as m (m.d.n)}
        <g class="mark badge" style="transform: translate({m.bx}px, {m.by}px)">
          {#if m.d.ring}
            <circle class="dart-ring" r={m.r + 3} style="stroke: {m.d.ring.color}" stroke-dasharray={m.d.ring.dash ? '5 3' : null} />
          {/if}
          {#if m.d.avatar}
            <circle class="avatar-back" r={m.r} />
            <svg x={-(m.r - 1.5)} y={-(m.r - 1.5)} width={2 * (m.r - 1.5)} height={2 * (m.r - 1.5)} viewBox="-50 -50 100 100"><AvatarArt name={m.d.avatar.name} color={m.d.avatar.color} /></svg>
            {#if m.d.label != null && m.d.label !== ''}
              <text class="avatar-n">{m.d.label}</text>
            {/if}
          {:else}
            <circle class="badge-back" r={m.r} style={m.d.color ? `fill: ${m.d.color}` : null} />
            <text class="dart-n" style={m.d.color ? `fill: ${labelColor(m.d.color)}` : null}>{m.d.label ?? m.d.n}</text>
          {/if}
        </g>
      {/each}
    {/if}
    {#each placed as m (m.d.n)}
      <g class="mark" style="transform: translate({m.px}px, {m.py}px)">
        {#if small && m.d.current}
          <circle class="current-ring" r={DOT_R + 5} />
        {/if}
        <circle class="dot-halo" r={DOT_R + 1.1} />
        <circle class="dot" class:current={small && m.d.current} r={DOT_R} />
      </g>
    {/each}
  </svg>
  {#if loupeBox}
    <div class="loupe" style="left: {loupeBox.left}px; top: {loupeBox.top}px; width: {LOUPE_SIZE}px; height: {LOUPE_SIZE}px" aria-hidden="true">
      <svg viewBox="{press.x * K - LOUPE_MM * K / 2} {press.y * K - LOUPE_MM * K / 2} {LOUPE_MM * K} {LOUPE_MM * K}">
        {@render boardArt()}
      </svg>
      <span class="cross"></span>
    </div>
  {/if}
  {#if !readonly}<div class="hover-label">{labelFor(hover) || ' '}</div>{/if}
</div>

<style>
  .board-wrap { position: relative; display: flex; flex-direction: column; align-items: center; width: 100%; }
  .dartboard { width: 100%; max-width: var(--board-max, 380px); height: auto; cursor: crosshair; touch-action: manipulation; overflow: visible; }
  .dartboard.interactive { touch-action: none; }
  .loupe { position: absolute; z-index: 5; border-radius: 50%; overflow: hidden; border: 3px solid #fff; box-sizing: border-box; pointer-events: none; background: #0c0c0f; box-shadow: 0 4px 18px rgba(0, 0, 0, 0.5); }
  .loupe svg { width: 100%; height: 100%; display: block; }
  .loupe .cross { position: absolute; left: 50%; top: 50%; width: 14px; height: 14px; transform: translate(-50%, -50%); background:
    linear-gradient(var(--accent), var(--accent)) center / 2px 100% no-repeat, linear-gradient(var(--accent), var(--accent)) center / 100% 2px no-repeat; }
  .disabled .dartboard { cursor: default; opacity: 0.4; }
  .readonly .dartboard { cursor: default; }
  .num { fill: var(--muted); font-size: 16px; font-weight: 600; text-anchor: middle; dominant-baseline: central; pointer-events: none; }
  .wires circle { stroke: rgba(255, 255, 255, 0.18); stroke-width: 0.6; pointer-events: none; }
  .dart { transition: transform 0.25s ease-out; pointer-events: none; }
  .dart circle { fill: var(--accent); stroke: #0c0c0f; stroke-width: 1.5; }
  .mark { transition: transform 0.25s ease-out; pointer-events: none; }
  .lead-back { stroke: #0c0c0f; stroke-width: 3; stroke-linecap: round; }
  .lead { stroke: #fff; stroke-width: 1.2; stroke-linecap: round; }
  .badge-back { fill: var(--accent); stroke: #0c0c0f; stroke-width: 1.5; }
  .dart-ring { fill: none; stroke-width: 3; }
  .avatar-back { fill: #0c0c0f; stroke: rgba(255, 255, 255, 0.85); stroke-width: 1.5; }
  .avatar-n { fill: #fff; stroke: #0c0c0f; stroke-width: 3px; paint-order: stroke; stroke-linejoin: round; font-size: 12px; font-weight: 900; text-anchor: middle; dominant-baseline: central; }
  .dot-halo { fill: #fff; }
  .dot { fill: #0c0c0f; }
  .dot.current { fill: var(--accent); }
  .current-ring { fill: none; stroke: var(--accent); stroke-width: 1.6; stroke-dasharray: 3 2; }
  .tag-n { fill: #fff; stroke: #0c0c0f; stroke-width: 3px; paint-order: stroke; stroke-linejoin: round; font-size: 11px; font-weight: 800; text-anchor: middle; dominant-baseline: central; }
  .dart .dart-dot { fill: rgba(255, 255, 255, 0.7); stroke-width: 1; opacity: 0.8; }
  .dart .dart-dot.scored { fill: var(--accent); }
  .dim { fill: rgba(8, 8, 12, 0.45); pointer-events: none; }
  .highlight { fill: rgba(255, 255, 255, 0.16); stroke: var(--accent); stroke-width: 3; pointer-events: none; }
  .zone { pointer-events: none; stroke: var(--zone); stroke-width: 3; fill: color-mix(in srgb, var(--zone) 80%, transparent); filter: drop-shadow(0 0 5px var(--zone)); }
  .zone.owned { fill: color-mix(in srgb, var(--zone) 50%, transparent); stroke-width: 0; filter: none; }
  .zone.dead { fill: rgba(8, 8, 12, 0.6); stroke: none; }
  .zone.danger { fill: rgba(239, 68, 68, 0.2); stroke: #ef4444; stroke-dasharray: 5 3; }
  .zone.strong { animation: zone-pulse 1.6s ease-in-out infinite; }
  @keyframes zone-pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.55; } }
  .pointer { pointer-events: none; }
  .pointer line { stroke: var(--accent); stroke-width: 4; stroke-linecap: round; }
  .pointer path { fill: var(--accent); stroke: #0c0c0f; stroke-width: 1.5; stroke-linejoin: round; }
  .pointer circle { fill: var(--accent); stroke: #0c0c0f; stroke-width: 2; }
  .dart-n { fill: #0c0c0f; font-size: 12px; font-weight: 800; text-anchor: middle; dominant-baseline: central; }
  .hover-label { margin-top: 0.3rem; font-size: 0.85rem; color: var(--muted); min-height: 1.2em; }
</style>
