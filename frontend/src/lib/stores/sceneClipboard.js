import { writable } from 'svelte/store';

// The nodes copied in the scenes editor with Ctrl+C, with the edges between them: { nodes, edges } or null.
// It lives in memory, not in the system clipboard (that needs https), so it survives a switch of the scene
// but not a reload of the page.
export const sceneClipboard = writable(null);
