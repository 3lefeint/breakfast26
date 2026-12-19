<script>
  import { t } from '../../lib/i18n.js';
  // The own dart detection found a camera that has moved or turned since it was calibrated (or whose picture no longer matches): a
  // pop-up on the TV screen, also during a match. OK closes it (it comes back when another camera moves or an offset grows by 3 mm);
  // "Recalibrate camera N" calibrates that camera alone and uses the result at once. It needs an empty board, and when the calibration
  // from before does not tell where the 20 is, the camera's picture is shown here for a click on the 20.
  import { gameState } from '../../lib/stores/gameState.js';
  import { apiJson } from '../../lib/api.js';
  import CalibrateClick from '../../home/views/CalibrateClick.svelte';

  const alert = $derived($gameState.detection?.enabled ? ($gameState.detection.drift_alert ?? null) : null);
  const darts = $derived(($gameState.detection?.count ?? 0) > 0);
  let working = $state(null);       // the camera being calibrated anew
  let status = $state(null);        // the status of the detection while it is calibrated
  let tick = $state(Date.now());
  let problem = $state('');

  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  async function ok() {
    problem = '';
    await apiJson('POST', '/api/detection/drift/dismiss', {});
  }
  async function recalibrate(cam) {
    problem = '';
    const res = await apiJson('POST', '/api/detection/calibrate', { cam });
    if (res.error) { problem = t(res.error); return; }
    working = cam;
    for (;;) {
      await wait(1000);
      status = await fetch('/api/detection/status').then((r) => r.json()).catch(() => null);
      tick = Date.now();
      if (!status || !status.busy) break;
    }
    if (status?.drift?.warned?.[String(cam)]) problem = t('Camera {n} was not calibrated. Empty the board and try again, or use the Board page.', { n: cam + 1 });
    working = null;
    status = null;
  }
  const line = (a) => (a.mismatch ? t('The picture of camera {n} no longer matches its calibration.', { n: a.cam + 1 })
    : t('Camera {n} has moved ({mm} mm).', { n: a.cam + 1, mm: a.mm }));
  const pct = $derived(Math.round((status?.progress?.fraction ?? 0) * 100));
</script>

{#if alert || working !== null}
  <div class="overlay">
    <div class="box" role="alertdialog" aria-modal="true" aria-label={t('Camera moved')}>
      {#if working !== null}
        <p class="text">{t('Calibrating camera {n}…', { n: working + 1 })}</p>
        {#if status?.calibrate?.click?.includes(working)}
          <CalibrateClick cams={[working]} {tick} />
        {:else}
          <div class="progress"><div class="track"><div class="fill" style="width: {pct}%"></div></div><span class="pct">{pct} %</span></div>
          <p class="muted">{status?.progress?.text ?? ''}</p>
        {/if}
      {:else}
        {#each alert.cams as a (a.cam)}<p class="text">{line(a)}</p>{/each}
        <p class="text">{t('Darts may be counted wrong.')}</p>
        {#if problem}<p class="warn">{problem}</p>{/if}
        {#if darts}<p class="muted">{t('Pull the darts to recalibrate.')}</p>{/if}
        <div class="actions">
          <button type="button" class="btn yes" onclick={ok}>{t('OK')}</button>
          {#each alert.cams as a (a.cam)}
            <button type="button" class="btn" disabled={darts} onclick={() => recalibrate(a.cam)}>{t('Recalibrate camera {n}', { n: a.cam + 1 })}</button>
          {/each}
        </div>
      {/if}
    </div>
  </div>
{/if}

<style>
  .overlay { position: fixed; inset: 0; z-index: 350; display: flex; align-items: center; justify-content: center; padding: 1.5rem 1rem;
    background: rgba(3, 8, 20, 0.6); backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px); }
  .box { position: relative; width: 100%; max-width: 720px; padding: 1.5rem 1.5rem 1.25rem; border-radius: 20px;
    background: var(--surface); border: 1px solid var(--yellow, #e0a73a); box-shadow: var(--glass-shadow); }
  .text { margin: 0 0 0.6rem; font-size: 1.25rem; font-weight: 600; line-height: 1.4; color: var(--text); }
  .muted { color: var(--muted); margin: 0.4rem 0; }
  .warn { color: var(--yellow, #e0a73a); margin: 0.4rem 0; }
  .actions { display: flex; gap: 0.8rem; flex-wrap: wrap; margin-top: 1.2rem; }
  .btn { flex: 1; padding: 0.75rem 1rem; border-radius: 999px; font-family: inherit; font-size: 1rem; font-weight: 600; cursor: pointer;
    background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); white-space: nowrap; }
  .btn:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .btn.yes { background: #166534; border-color: transparent; color: #fff; }
  .btn.yes:hover { background: #15803d; color: #fff; }
  .btn:disabled { opacity: 0.5; cursor: default; }
  .progress { display: flex; align-items: center; gap: 0.8rem; margin: 0.8rem 0 0.4rem; }
  .track { flex: 1; height: 10px; border-radius: 5px; background: var(--glass); border: 1px solid var(--glass-border); overflow: hidden; }
  .fill { height: 100%; background: var(--accent); transition: width 0.4s; }
  .pct { font-variant-numeric: tabular-nums; min-width: 3rem; text-align: right; }
</style>
