import { useSyncExternalStore } from "react";
import { API_BASE } from "../config";

/**
 * Loading a new symbol's history runs as a background job on the server.
 * POST /api/symbols/seed queues it and returns at once; this module polls
 * /api/symbols/seed/status until the job finishes and tells the app:
 *   - useSeedPending(symbol) is true while it runs ("Loading history…")
 *   - a "symbol-seeded" window event fires when it ends, so charts refetch
 */

export const SEEDED_EVENT = "symbol-seeded";
export type SeedOutcome = "done" | "failed";

const POLL_MS = 3000;
const GIVE_UP_MS = 10 * 60 * 1000;

const pending = new Set<string>();
const listeners = new Set<() => void>();

function emit() {
  listeners.forEach((l) => l());
}

function finish(sym: string, status: SeedOutcome) {
  pending.delete(sym);
  emit();
  window.dispatchEvent(new CustomEvent(SEEDED_EVENT, { detail: { symbol: sym, status } }));
}

async function poll(sym: string) {
  const started = Date.now();
  while (Date.now() - started < GIVE_UP_MS) {
    await new Promise((r) => setTimeout(r, POLL_MS));
    try {
      const res = await fetch(`${API_BASE}/api/symbols/seed/status?symbol=${encodeURIComponent(sym)}`);
      if (!res.ok) continue;
      const { status } = await res.json();
      if (status === "done" || status === "failed") return finish(sym, status);
    } catch {
      // network blip: keep polling
    }
  }
  finish(sym, "failed");
}

/** Ask the server to load a symbol's history. Resolves true if the request
 *  was accepted (already loaded, or queued), false otherwise. */
export async function startSeed(sym: string): Promise<boolean> {
  if (pending.has(sym)) return true;
  try {
    const res = await fetch(`${API_BASE}/api/symbols/seed?symbol=${encodeURIComponent(sym)}`, {
      method: "POST",
    });
    if (res.status === 202) {
      pending.add(sym);
      emit();
      void poll(sym);
      return true;
    }
    return res.ok;
  } catch {
    return false;
  }
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

export function useSeedPending(sym: string): boolean {
  return useSyncExternalStore(subscribe, () => pending.has(sym));
}
