import { useState, useCallback, useEffect } from "react";
import { API_BASE } from "../config";

const SEEDED_KEY = "watchlist_seeded_v1";

const STORAGE_KEY = "watchlist_v1";
const DEFAULT_SYMBOLS = ["AAPL", "MSFT", "NVDA", "AMZN", "TSLA"];
const MAX_SYMBOLS = 10;

// Seeding is slow on the backend, so startup re-seeds go through one queue
// shared by every mount of the hook: one request at a time, each symbol once.
const queued = new Set<string>();
let seedQueue: Promise<void> = Promise.resolve();

function queueSeed(sym: string) {
  if (queued.has(sym)) return;
  queued.add(sym);
  seedQueue = seedQueue.then(async () => {
    try {
      const res = await fetch(
        `${API_BASE}/api/symbols/seed?symbol=${encodeURIComponent(sym)}`,
        { method: "POST" }
      );
      if (res.ok) markSeeded(sym); // otherwise retried on the next load
    } catch {
      // network error: retried on the next load
    } finally {
      queued.delete(sym);
    }
  });
}

function loadFromStorage(): string[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_SYMBOLS;
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed) && parsed.length > 0) return parsed;
    return DEFAULT_SYMBOLS;
  } catch {
    return DEFAULT_SYMBOLS;
  }
}

function loadSeeded(): Set<string> {
  try {
    return new Set<string>(JSON.parse(localStorage.getItem(SEEDED_KEY) ?? "[]"));
  } catch {
    return new Set<string>();
  }
}

// Re-reads the stored list each time, so two mounts of the hook can't
// overwrite each other's updates.
function markSeeded(sym: string) {
  try {
    const seeded = loadSeeded();
    seeded.add(sym);
    localStorage.setItem(SEEDED_KEY, JSON.stringify([...seeded]));
  } catch {
    // storage blocked: the symbol is just re-seeded on a later load
  }
}

function saveToStorage(symbols: string[]) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(symbols));
  } catch {
    // storage full or blocked — silently ignore
  }
}

export type AddResult =
  | { ok: true; symbol: string; price: number }
  | { ok: false; error: string };

export function useWatchlist() {
  const [symbols, setSymbols] = useState<string[]>(loadFromStorage);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // On first load, re-register symbols the user added themselves, in case the
  // backend's Redis was reset. The default symbols are tracked by the worker
  // already, so they are never seeded from here. Seeding is slow, so send one
  // request at a time instead of all at once.
  useEffect(() => {
    const alreadySeeded = loadSeeded();
    symbols
      .filter((s) => !DEFAULT_SYMBOLS.includes(s) && !alreadySeeded.has(s))
      .forEach(queueSeed);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const addSymbol = useCallback(async (raw: string): Promise<AddResult> => {
    const sym = raw.trim().toUpperCase();

    if (!sym) return { ok: false, error: "Enter a symbol" };
    if (sym.length > 10) return { ok: false, error: "Symbol too long" };
    if (symbols.includes(sym)) return { ok: false, error: `${sym} is already in your watchlist` };
    if (symbols.length >= MAX_SYMBOLS) return { ok: false, error: `Watchlist is full (max ${MAX_SYMBOLS})` };

    setLoading(true);
    setError(null);

    try {
      const base = API_BASE;

      // Step 1: verify the symbol exists
      const res = await fetch(`${base}/api/symbols/verify?symbol=${encodeURIComponent(sym)}`);
      const data = await res.json();

      if (!data.valid) {
        const msg = data.error ?? "Symbol not found";
        setError(msg);
        return { ok: false, error: msg };
      }

      // Add to watchlist immediately — don't wait for seed.
      // On Railway, seed takes 30-60s (yfinance + Neon inserts); awaiting it
      // made the spinner hang that long before the symbol appeared in the list.
      setSymbols((prev) => {
        const next = [...prev, data.symbol];
        saveToStorage(next);
        return next;
      });

      // Mark as seeded so the startup effect doesn't re-seed it
      markSeeded(data.symbol);

      // Fire seed in the background — 1m/5m/1h/1d history + Redis registration.
      // Historical tabs will show a loading indicator until the DB is populated.
      fetch(`${base}/api/symbols/seed?symbol=${encodeURIComponent(data.symbol)}`, {
        method: "POST",
      }).catch(() => {}); // silently ignore — Celery will backfill on next cycle

      return { ok: true, symbol: data.symbol, price: data.price };
    } catch (e) {
      const msg = "Network error — try again";
      setError(msg);
      return { ok: false, error: msg };
    } finally {
      setLoading(false);
    }
  }, [symbols]);

  const removeSymbol = useCallback((sym: string) => {
    setSymbols((prev) => {
      const next = prev.filter((s) => s !== sym);
      saveToStorage(next);
      return next;
    });
    setError(null);
  }, []);

  const clearError = useCallback(() => setError(null), []);

  return { symbols, addSymbol, removeSymbol, loading, error, clearError };
}
