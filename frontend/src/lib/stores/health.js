import { writable } from 'svelte/store';

// Polls /api/health for the MQTT connection dot and the version info. Shared between Home and TV.
export const health = writable({
  mqttOk: null, version: null, releaseDate: null, build: null,
});

let timer = null;

async function poll() {
  try {
    const h = await fetch('/api/health').then((r) => r.json());
    health.set({
      mqttOk: h.mqtt?.connected ?? null,
      version: h.version ?? null,
      releaseDate: h.release_date ?? null,
      build: h.build?.branch ? h.build : null,
    });
  } catch (_) {
    // keep last known state on a transient fetch failure
  }
}

export function startHealthPolling() {
  poll();
  if (timer) clearInterval(timer);
  timer = setInterval(poll, 30000);
}
