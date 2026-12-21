"use client";

import * as React from "react";

// A tiny external store over localStorage so components read persisted UI preferences during render
// (no "read in an effect, then setState" flash) and stay in sync across components and tabs.
const listeners = new Set<() => void>();

function subscribe(callback: () => void) {
  listeners.add(callback);
  window.addEventListener("storage", callback);
  return () => {
    listeners.delete(callback);
    window.removeEventListener("storage", callback);
  };
}

function read(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null; // storage disabled (privacy mode)
  }
}

/** Persisted string preference. `null` from storage (or on the server) falls back to `fallback`. */
export function useLocalStorage(key: string, fallback: string): [string, (value: string) => void] {
  const stored = React.useSyncExternalStore(
    subscribe,
    () => read(key),
    () => null,
  );
  const set = React.useCallback(
    (value: string) => {
      try {
        window.localStorage.setItem(key, value);
      } catch {
        /* ignore: preference just won't persist */
      }
      listeners.forEach((l) => l());
    },
    [key],
  );
  return [stored ?? fallback, set];
}
