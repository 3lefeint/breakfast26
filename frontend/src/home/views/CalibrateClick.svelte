<script>
  import { t } from '../../lib/i18n.js';
  // Auto calibrate found the board in every camera's picture, but for some cameras the calibration from before does not tell where the 20
  // is (the camera was turned, moved or swapped): their pictures are shown with the board that was found, and a click on the 20 in each
  // one lets the calibration go on. The other cameras' pictures are not needed.
  import { apiJson } from '../../lib/api.js';
  import { pictureClick } from '../../lib/pictureClick.js';

  let { cams, tick, onchange = () => {} } = $props();
  let busy = $state(false);

  async function click(i, ev) {
    if (busy) return;
    busy = true;
    const res = await apiJson('POST', '/api/detection/calibrate/click', { cam: i, ...pictureClick(ev) });
    busy = false;
    if (res.error) alert(t(res.error));
    onchange();
  }
  async function cancel() {
    await apiJson('POST', '/api/detection/calibrate/cancel', {});
    onchange();
  }
</script>

<div class="click" role="alert">
  <div class="head">
    <span>{t('Auto calibrate found the board but not where the 20 is. Click on the 20 in the picture of camera {cams}.', { cams: cams.map((c) => c + 1).join(', ') })}</span>
    <button class="btn" onclick={cancel}>{t('Cancel')}</button>
  </div>
  <div class="cams">
    {#each cams as c (c)}
      <figure>
        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
        <img src={`/api/detection/frame/${c}?t=${tick}`} alt={`${t('Camera')} ${c + 1}`} onclick={(ev) => click(c, ev)}>
        <figcaption>{t('Camera')} {c + 1}: {t('click on the 20')}</figcaption>
      </figure>
    {/each}
  </div>
</div>

<style>
  .click { border: 1px solid var(--accent); border-radius: 10px; padding: 0.8rem 0.9rem; margin: -0.2rem 0 1rem; }
  .head { display: flex; align-items: center; gap: 0.9rem; flex-wrap: wrap; justify-content: space-between; margin-bottom: 0.7rem; }
  .btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 10px; padding: 0.45rem 1rem; font: inherit; cursor: pointer; }
  .btn:hover { border-color: var(--accent); color: var(--accent); }
  .cams { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.8rem; }
  @media (max-width: 900px) { .cams { grid-template-columns: 1fr; } }
  figure { margin: 0; }
  img { width: 100%; display: block; border-radius: 10px; border: 1px solid var(--accent); background: #000; aspect-ratio: auto 4 / 3; object-fit: contain; cursor: crosshair; }
  figcaption { color: var(--muted); font-size: 0.8rem; margin-top: 0.3rem; }
</style>
