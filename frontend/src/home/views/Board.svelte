<script>
  import { t } from '../../lib/i18n.js';
  // The board page: what the dart detection sees. Live pictures of the cameras with the board model drawn in, the state of the
  // board, the last events, and the buttons for a new empty-board picture and the automatic calibration.
  import { onMount } from 'svelte';
  import { apiJson } from '../../lib/api.js';
  import { confirmDialog, alertDialog } from '../../lib/confirm.js';
  import PageHeader from '../../lib/components/PageHeader.svelte';
  import ModelAdjust from './ModelAdjust.svelte';
  import DetectionSettings from './DetectionSettings.svelte';
  import Recordings from './Recordings.svelte';
  import ModelSetup from './ModelSetup.svelte';
  import CalibrateClick from './CalibrateClick.svelte';

  let status = $state(null);
  let tick = $state(Date.now());
  let busy = $state(false);
  let adjusting = $state(false);
  let counters = $state(null);        // the numbers of the corrections: { total, since_reset }
  let labels = $derived(counters?.since_reset ?? null);
  let total = $derived(counters?.total ?? null);

  async function load() {
    try {
      status = await fetch('/api/detection/status').then((r) => r.json());
    } catch (_) {
      status = { enabled: true, reachable: false };
    }
    tick = Date.now();
  }
  async function loadLabels() {
    try {
      const res = await fetch('/api/detection/labels').then((r) => r.json());
      counters = res.error || !res.total ? null : res;
    } catch (_) {
      counters = null;
    }
  }
  let sessions = $state([]);          // the sessions with saved pictures, also while the detection is off
  const savedBytes = $derived(sessions.reduce((sum, s) => sum + s.bytes, 0));
  const fileSize = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(2)} GB` : bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.ceil(bytes / 1e3)} KB`);
  async function loadRecordings(method = 'GET') {
    try {
      sessions = (await apiJson(method, '/api/detection/recordings')).sessions ?? [];
    } catch (_) {
      // the list stays as it was
    }
  }
  async function deletePictures() {
    if (await confirmDialog(t('Delete all saved pictures ({size})? The statistics of the detection stay.', { size: fileSize(savedBytes) }))) loadRecordings('DELETE');
  }
  async function resetCounter() {
    if (!(await confirmDialog(t('Start the correction counter again? The total stays, and the numbers until now are kept in the history.')))) return;
    busy = true;
    const res = await apiJson('POST', '/api/detection/labels/reset', {});
    busy = false;
    if (res.error) await alertDialog(t(res.error));
    loadLabels();
  }
  // A time of the worker (ISO, local time) as day and time.
  const when = (iso) => (iso ? new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : '');
  onMount(() => {
    load();
    loadLabels();
    loadRecordings();
    const id = setInterval(load, 1200);
    const slow = setInterval(loadLabels, 15000);
    return () => { clearInterval(id); clearInterval(slow); };
  });
  const KINDS = { ring: () => t('Other ring'), neighbour: () => t('Next number'), bull: () => t('Bull'), miss: () => t('Miss or phantom'), other: () => t('Something else') };

  async function post(path, confirmText, body = {}) {
    if (confirmText && !confirm(confirmText)) return;
    busy = true;
    const res = await apiJson('POST', path, body);
    busy = false;
    if (res.error) alert(t(res.error));
    load();
  }

  const BOARD_STATE = { ready: () => t('Ready'), takeout: () => t('Takeout'), blocked: () => t('Blocked: something is in the way'), starting: () => t('Starting'), no_cameras: () => t('Camera error'), uncalibrated: () => t('Not calibrated') };
  const CAMERA_ERROR = { 'in use': () => t('in use by another program'), 'not found': () => t('not found') };
  const EVENT_KIND = { dart: () => t('Dart'), removed: () => t('Dart removed'), moved: () => t('Dart moved'), takeout: () => t('Takeout'), baseline: () => t('Reference'), empty: () => t('Empty board'), unclear: () => t('Unclear'), blocked: () => t('Blocked') };
  const NOT_RUNNING = { no_model: () => t('Not calibrated yet: the dart detection cannot start.') };
  let cams = $derived(status?.cameras ?? []);
  let board = $derived(status?.board ?? null);
  const size = (s) => `${s[0]} × ${s[1]}`;
</script>

<PageHeader title={t('Board')} subtitle={t('Cameras and dart detection')} />

{#if !status}
  <div class="section muted">{t('Waiting for the camera images…')}</div>
{:else if !status.enabled}
  <div class="section muted">{t('The page of the dart detection is switched off ([cameras] diag_port = 0 in config.toml).')}</div>
{:else if !status.reachable}
  <div class="section warn">{(NOT_RUNNING[status.status] ?? (() => t('The dart detection is not reachable.')))()}</div>
{:else if status.setup}
  <ModelSetup {status} {tick} onchange={load} />
{:else}
  <div class="section">
    <div class="state-row">
      <span class="pill" class:ok={board.status === 'ready'} class:warn={board.status === 'blocked' || board.status === 'no_cameras' || board.status === 'uncalibrated'}>{(BOARD_STATE[board.status] ?? (() => board.status))()}</span>
      <span class="darts">{t('Darts detected')}: <b>{board.count}</b> {#if board.throws.length}<span class="muted">({board.throws.join(', ')})</span>{/if}</span>
      <span class="spacer"></span>
      <button class="btn" disabled={busy} onclick={() => post('/api/detection/reset')}>{t('Reset board')}</button>
      <button class="btn" disabled={status.busy} onclick={() => (adjusting = !adjusting)}>{adjusting ? t('Back') : t('Manual calibration')}</button>
      <a class="btn" href="/diagnostics/" target="_blank" rel="noopener">{t('Diagnostics')}</a>
    </div>
    {#if status.calibrate?.click?.length}
      <CalibrateClick cams={status.calibrate.click} {tick} onchange={load} />
    {/if}
    {#if status.uncalibrated?.length && !status.busy}
      <div class="drift" role="alert">
        <span>{t('No calibration for the resolution of {cams}: the dart detection pauses until it is calibrated. Empty the board and click Auto calibrate, or use Manual calibration.', { cams: status.uncalibrated.map((u) => `${t('Camera')} ${u.cam + 1} (${size(u.size)})`).join(', ') })}</span>
        <button class="btn" disabled={busy} onclick={() => post('/api/detection/calibrate')}>{t('Auto calibrate')}</button>
      </div>
    {/if}
    {#if Object.keys(status.drift?.warned ?? {}).length && !adjusting}
      <div class="drift" role="alert">
        <span>{t('A camera has moved or turned since it was calibrated: darts may be counted wrong.')}
          {#each Object.entries(status.drift.warned) as [c, w] (c)}
            <b>{w.mismatch ? t('Camera {n}: picture does not match', { n: Number(c) + 1 }) : t('Camera {n}: {mm} mm', { n: Number(c) + 1, mm: w.mm })}</b>{' '}
          {/each}</span>
        <span class="actions">
          {#each Object.keys(status.drift.warned) as c (c)}
            <button class="btn" disabled={busy || status.busy || board.count > 0} onclick={() => post('/api/detection/calibrate', null, { cam: Number(c) })}>{t('Recalibrate camera {n}', { n: Number(c) + 1 })}</button>
          {/each}
          <button class="btn" disabled={busy || board.count > 0} onclick={() => post('/api/detection/drift/accept', t('Take the empty board as it is now as the reference? Do this only if the calibration still fits the camera images.'))}>{t('The calibration still fits')}</button>
        </span>
      </div>
    {/if}
    {#if status.busy && !adjusting}
      <div class="progress" role="progressbar" aria-valuenow={Math.round((status.progress?.fraction ?? 0) * 100)} aria-valuemin="0" aria-valuemax="100">
        <span class="spinner" aria-hidden="true"></span>
        <div class="track"><div class="fill" style="width: {Math.round((status.progress?.fraction ?? 0) * 100)}%"></div></div>
        <span class="pct">{Math.round((status.progress?.fraction ?? 0) * 100)} %</span>
        <span class="muted">{status.progress?.text ?? ''}</span>
      </div>
    {/if}
    {#if adjusting}
      <ModelAdjust onclose={() => (adjusting = false)} />
    {:else}
    <div class="cams">
      {#each cams as c, i (i)}
        <figure>
          <img src={`/api/detection/frame/${i}?t=${tick}`} alt={`${t('Camera')} ${i + 1}`}>
          <figcaption class:bad={c.error}>{t('Camera')} {i + 1}: {c.error ? (CAMERA_ERROR[c.error]?.() ?? c.error) : `${c.fps} fps`}{#if status.model?.sizes?.[i]} · {size(status.model.sizes[i])}{/if}</figcaption>
        </figure>
      {/each}
    </div>
    {/if}
  </div>

  {#if !adjusting}
  <div class="two">
    <div class="section">
      <div class="section-title">{t('Detected events')}</div>
      <table>
        <tbody>
          {#each status.events.slice(0, 12) as e, i (i)}
            <tr class={`k-${e.kind}`}><td class="mono">{e.t}</td><td>{(EVENT_KIND[e.kind] ?? (() => e.kind))()}</td><td>{e.count}</td><td>{e.field ?? ''}</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
    <div class="section">
      <div class="section-title">{t('Log')}</div>
      {#each status.notes as n, i (i)}<p class="note"><span class="mono">{n.t}</span> {n.text}</p>{/each}
      <div class="section-title" style="margin-top:1rem">{t('Performance')}</div>
      <p class="note">{status.load.looks_per_s} / s · {status.load.feed_ms} ms</p>
    </div>
  </div>
  <div class="section">
    <div class="section-title">{t('Corrections')}</div>
    {#snippet counterLine(c)}
      {t('Darts counted')}: <b>{c.darts}</b> · {t('right')}: <b>{c.right}</b> · {t('corrected')}: <b>{c.wrong}</b>
      {#if c.wrong_share != null}({Math.round(c.wrong_share * 100)} %){/if}
      · {t('entered manually')}: <b>{c.unseen}</b>
    {/snippet}
    {#if total && total.darts != null}
      <p class="note"><span class="muted">{t('Total')}{#if total.since} ({t('since {time}', { time: when(total.since) })}){/if}:</span> {@render counterLine(total)}</p>
    {/if}
    <div class="counter-head">
      <span class="muted">{labels?.start ? t('Since last reset: {time}', { time: when(labels.start) }) : t('Since last reset: never')}</span>
      <button class="btn" disabled={busy || !counters} onclick={resetCounter}>{t('Reset counter')}</button>
    </div>
    {#if labels && labels.darts != null}
      <p class="note">{@render counterLine(labels)}</p>
    {/if}
    {#if !labels || !labels.looked_at}
      <p class="note muted">{t('No corrections yet. Every corrected dart is counted here.')}</p>
    {:else}
      {#if labels.offset_mm}
        <p class="note">{t('Distance to the correction (mm)')}: {t('mean')} <b>{labels.offset_mm.mean}</b> · {t('median')} <b>{labels.offset_mm.median}</b> · 90 % <b>{labels.offset_mm.p90}</b> · max <b>{labels.offset_mm.max}</b> ({labels.offset_mm.n})
          {#if labels.bias_mm}· {t('shift')} x {labels.bias_mm.x}, y {labels.bias_mm.y}{/if}</p>
      {/if}
      {#if Object.keys(labels.mistakes).length}
        <p class="note">{t('Error types')}: {#each Object.entries(labels.mistakes) as [k, n], i (k)}{i ? ' · ' : ''}{(KINDS[k] ?? (() => k))()} <b>{n}</b>{/each}</p>
      {/if}
      <table>
        <thead><tr><td class="muted">{t('Distance to wire')}</td><td class="muted">{t('Darts counted')}</td><td class="muted">{t('corrected')}</td></tr></thead>
        <tbody>
          {#each labels.by_margin as m (m.from_mm)}
            <tr><td>{m.from_mm}{m.to_mm != null ? ` – ${m.to_mm}` : '+'} mm</td><td>{m.darts ?? '—'}</td><td>{m.wrong}</td></tr>
          {/each}
        </tbody>
      </table>
    {/if}
  </div>
  <details class="section" ontoggle={(e) => e.currentTarget.open && loadRecordings()}>
    <summary class="section-title">{t('Settings')}</summary>
    <DetectionSettings savedSize={sessions.length ? fileSize(savedBytes) : null} ondelete={deletePictures} />
  </details>
  {/if}
{/if}

{#if sessions.length && !adjusting}
  <details class="section" ontoggle={(e) => e.currentTarget.open && loadRecordings()}>
    <summary class="section-title">{t('Recordings')}</summary>
    <Recordings {sessions} size={fileSize} ondelete={status?.reachable && !status.setup ? null : deletePictures} />
  </details>
{/if}

<style>
  .section { background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); border-radius: 16px; padding: 1.25rem; margin-bottom: 1rem; }
  .section-title { font-size: 0.8rem; color: var(--muted); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 0.7rem; }
  details > summary { cursor: pointer; margin-bottom: 0; }
  details[open] > summary { margin-bottom: 0.9rem; }
  .muted { color: var(--muted); }
  .warn { color: var(--yellow, #e0a73a); }
  .counter-head { display: flex; align-items: center; justify-content: space-between; gap: 0.9rem; flex-wrap: wrap; margin: 0.6rem 0 0.4rem; font-size: 0.9rem; }
  .state-row { display: flex; align-items: center; gap: 0.9rem; flex-wrap: wrap; margin-bottom: 1rem; }
  .spacer { flex: 1; }
  .pill { border-radius: 999px; padding: 0.2rem 0.8rem; background: var(--glass); border: 1px solid var(--glass-border); font-weight: 700; }
  .pill.ok { color: var(--green); border-color: var(--green); }
  .pill.warn { color: var(--yellow, #e0a73a); border-color: var(--yellow, #e0a73a); }
  a.btn { text-decoration: none; }
  .btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 10px; padding: 0.45rem 1rem; font: inherit; cursor: pointer; }
  .btn:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .btn:disabled { opacity: 0.5; cursor: default; }
  .drift { display: flex; align-items: center; gap: 0.9rem; flex-wrap: wrap; justify-content: space-between; border: 1px solid var(--yellow, #e0a73a); color: var(--yellow, #e0a73a); border-radius: 10px; padding: 0.6rem 0.9rem; margin: -0.2rem 0 1rem; font-size: 0.9rem; }
  .drift .actions { display: flex; gap: 0.6rem; flex-wrap: wrap; }
  .progress { display: flex; align-items: center; gap: 0.8rem; margin: -0.2rem 0 1rem; }
  .progress .track { flex: 1; height: 10px; border-radius: 5px; background: var(--glass); border: 1px solid var(--glass-border); overflow: hidden; }
  .progress .fill { height: 100%; background: var(--accent); transition: width 0.4s; }
  .progress .pct { font-variant-numeric: tabular-nums; min-width: 3rem; text-align: right; }
  .spinner { width: 1.1rem; height: 1.1rem; border-radius: 50%; border: 2px solid var(--glass-border); border-top-color: var(--accent); animation: spin 0.9s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .cams { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.8rem; }
  @media (max-width: 900px) { .cams { grid-template-columns: 1fr; } }
  figure { margin: 0; }
  img { width: 100%; display: block; border-radius: 10px; border: 1px solid var(--glass-border); background: #000; aspect-ratio: auto 4 / 3; object-fit: contain; }
  figcaption { color: var(--muted); font-size: 0.8rem; margin-top: 0.3rem; }
  figcaption.bad { color: var(--red); }
  .two { display: grid; grid-template-columns: 3fr 2fr; gap: 1rem; }
  @media (max-width: 900px) { .two { grid-template-columns: 1fr; } }
  table { border-collapse: collapse; width: 100%; font-size: 0.85rem; }
  td { padding: 0.25rem 0.5rem; border-bottom: 1px solid var(--glass-border); }
  .mono { font-family: ui-monospace, Menlo, monospace; color: var(--muted); }
  tr.k-dart td:nth-child(2) { color: var(--green); }
  tr.k-unclear td:nth-child(2), tr.k-moved td:nth-child(2) { color: var(--yellow, #e0a73a); }
  .note { margin: 0 0 0.3rem; font-size: 0.85rem; }
</style>
