import { derived } from 'svelte/store';
import { gameState } from './gameState.js';

// Cricket's own snapshot out of the /ws payload, the counterpart of the killer store.
export const cricket = derived(gameState, ($gameState) => $gameState.cricket || null);
