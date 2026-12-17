<script>
  import { t } from '../../lib/i18n.js';
  // Which camera is camera 1 to 3 of the board, chosen by USB port from the cameras that are plugged in (the folder the udev rule of the
  // Linux installer fills), the picture size of each (from the sizes the camera offers) and whether the darts are looked for in the whole
  // picture. `ports` is the choice, three different ports or null. All of it is saved with the Settings form; saving starts the dart
  // detection again with it (a few seconds), Breakfast goes on running.
  import { onMount } from 'svelte';
  import { apiJson } from '../../lib/api.js';
  import Toggle from '../../lib/components/Toggle.svelte';

  let { ports = $bindable(null), resolutions = $bindable(null), detectFull = $bindable(false) } = $props();

  let found = $state([]);
  let formats = $state({});            // port -> the sizes the camera offers, e.g. '1280x720'
  let choice = $state([ports?.[0] ?? '', ports?.[1] ?? '', ports?.[2] ?? '']);
  let sizes = $state([resolutions?.[0] ?? '800x600', resolutions?.[1] ?? '800x600', resolutions?.[2] ?? '800x600']);
  let loaded = $state(false);
  let tick = $state(0);                 // pictures of the chosen cameras are taken again with every load
  const opened = Date.now();           // any other camera shows one picture per opening of the page ...
  let shots = $state({});              // ... and port -> how often it was taken again by hand
  let missing = $state({});            // port -> the picture could not be taken
  let windows = $state(false);         // Breakfast runs on Windows: there is no installer to point to

  let loading = false;                 // a slow answer is not asked again before it came

  async function load() {
    if (loading) return;
    loading = true;
    let res;
    try {
      res = await apiJson('GET', '/api/detection/cameras');
    } finally {
      loading = false;
    }
    if (!res.found) return;
    found = res.found;
    formats = res.formats ?? {};
    windows = res.windows === true;
    if (!loaded) {
      loaded = true;
      if (!ports) choice = res.slots.map((s) => s.port ?? '');
    }
    tick += 1;
  }
  onMount(() => {
    load();
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  });

  const options = (i) => [...new Set([...found, ...(choice[i] ? [choice[i]] : [])])].sort();
  const complete = $derived(choice.every(Boolean) && new Set(choice).size === 3);
  const labelOf = (port) => {
    const i = choice.indexOf(port);
    return i < 0 ? port : `${t('Camera {n}', { n: i + 1 })} · ${port}`;
  };

  // a chosen camera is refreshed all the time; any other only on a press, so its light does not blink while the page is open
  const stampOf = (port) => (choice.includes(port) ? `${tick}` : `${opened}-${shots[port] ?? 0}`);
  function reload(port) {
    missing[port] = false;
    shots[port] = (shots[port] ?? 0) + 1;
  }

  function pick(i, port) {
    choice[i] = port;
    if (complete) ports = [...choice];
  }

  // the sizes offered for a camera: what it reports, and the size it has now even if it does not report it
  const sizeOptions = (i) => {
    const list = [...(formats[choice[i]] ?? [])];
    if (sizes[i] && !list.includes(sizes[i])) list.push(sizes[i]);
    return list.sort((a, b) => area(a) - area(b));
  };
  const area = (s) => s.split('x').reduce((a, b) => a * Number(b), 1);
  const label = (s) => s.replace('x', ' × ');

  function size(i, value) {
    sizes[i] = value;
    resolutions = [...sizes];
  }
</script>

<div class="cameras">
  <div class="title">{t('Board cameras')}</div>
  <p class="note">{t('Choose which camera is which, in the order of the board. The cameras are told apart by their USB port, so they keep their place when they are plugged in again.')}</p>
  <p class="note">{t('Saving restarts the dart detection with the new cameras or resolutions; the darts on the board are counted again. A camera needs a calibration for each resolution; one it had before comes back.')}</p>
  {#each [0, 1, 2] as i (i)}
    <div class="row">
      <label for={`cam${i}`}>{t('Camera {n}', { n: i + 1 })}</label>
      <select id={`cam${i}`} value={choice[i]} onchange={(e) => pick(i, e.currentTarget.value)}>
        <option value="">{t('Not chosen')}</option>
        {#each options(i) as port (port)}
          <option value={port}>{t('USB port {port}', { port })}{found.includes(port) ? '' : ` (${t('not found')})`}</option>
        {/each}
      </select>
      <select id={`res${i}`} aria-label={t('Resolution of camera {n}', { n: i + 1 })} value={sizes[i]} onchange={(e) => size(i, e.currentTarget.value)}>
        {#each sizeOptions(i) as s (s)}<option value={s}>{label(s)}</option>{/each}
      </select>
      {#if choice[i]}
        <span class="state" class:bad={!found.includes(choice[i])}>{found.includes(choice[i]) ? t('found') : t('not found')}</span>
      {/if}
    </div>
  {/each}
  <Toggle bind:checked={detectFull} label={t('Detect darts at full resolution')} wide />
  <p class="note">{t('Off: the darts are looked for in the picture made 800 pixels wide, as before. On: in the whole picture, which is finer but needs more computing power; the detection was tuned at 800 pixels.')}</p>
  {#if !complete}<p class="note warn">{t('Choose three different cameras')}</p>{/if}
  {#if found.length}
    <div class="pictures">
      {#each found as port (port)}
        <figure>
          {#if missing[port]}
            <div class="none">{t('No picture')}</div>
          {:else}
            <img src={`/api/detection/cameras/frame/${port}?t=${stampOf(port)}`} alt={labelOf(port)} onerror={() => (missing[port] = true)} onload={() => (missing[port] = false)}>
          {/if}
          <figcaption>
            <span>{labelOf(port)}</span>
            {#if !choice.includes(port)}
              <button type="button" class="chip" onclick={() => reload(port)}>{t('Reload camera')}</button>
            {/if}
          </figcaption>
        </figure>
      {/each}
    </div>
  {:else}
    <p class="note">{windows ? t('No camera found. Plug them in.') : t('No camera found. Plug them in; the Linux installer sets the host up for this.')}</p>
  {/if}
</div>

<style>
  .cameras { margin: 0.8rem 0; }
  .title { font-weight: 600; margin-bottom: 0.3rem; }
  .note { font-size: 0.8rem; color: var(--muted); margin: 0.2rem 0 0.6rem; }
  .note.warn { color: var(--yellow); }
  .row { display: flex; align-items: center; gap: 0.75rem; margin-bottom: 0.4rem; }
  label { min-width: 6rem; font-size: 0.9rem; color: var(--muted); }
  select { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 8px; padding: 0.3rem 0.5rem; font: inherit; }
  .state { font-size: 0.8rem; color: var(--green); }
  .state.bad { color: var(--red); }
  .pictures { display: grid; grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr)); gap: 0.6rem; margin-top: 0.6rem; }
  figure { margin: 0; }
  img, .none { width: 100%; aspect-ratio: 4 / 3; object-fit: contain; border-radius: 8px; background: var(--glass); display: block; }
  .none { display: flex; align-items: center; justify-content: center; color: var(--muted); font-size: 0.8rem; }
  figcaption { font-size: 0.78rem; color: var(--muted); margin-top: 0.2rem; display: flex; align-items: center; justify-content: space-between; gap: 0.4rem; }
  .chip { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 999px; padding: 0.1rem 0.6rem; font: inherit; font-size: 0.75rem; cursor: pointer; }
</style>
