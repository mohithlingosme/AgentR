/**
 * One tiny data hook instead of a state library.
 *
 * Every panel in this app is "read a GET, maybe post an action, read it again", so the hook owns
 * exactly that: an abortable load, the backend's error envelope preserved as an object (a refusal
 * like `verification_requires_human_actor` is content the researcher must see), and a `reload` that
 * tabs call after any mutating action.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "@/api/client";
import type { Envelope } from "@/api/types";
export interface QueryState<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  reload: () => void;
  stamp: number;
}

/**
 * `T` describes what the caller expects the JSON to be; the client itself returns `unknown`, because
 * the shapes come from a Python service and are only checked here, at the seam.
 */
export function useApi<T>(
  fetcher: (signal: AbortSignal) => Promise<unknown>,
  deps: readonly unknown[] = [],
): QueryState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const [stamp, setStamp] = useState(0);
  const [nonce, setNonce] = useState(0);
  const latest = useRef(0);

  useEffect(() => {
    const token = ++latest.current;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    fetcher(controller.signal)
      .then((value) => {
        if (token !== latest.current) return;
        setData(value as T);
        setStamp(Date.now());
      })
      .catch((exc: unknown) => {
        if (token !== latest.current || controller.signal.aborted) return;
        setError(exc instanceof ApiError ? exc : new ApiError(0, null, String(exc)));
      })
      .finally(() => {
        if (token === latest.current) setLoading(false);
      });
    return () => controller.abort();
    // `stamp` is deliberately NOT a dependency: a successful load writing it would re-trigger the
    // effect and poll forever. It exists so panels can show "read at 12:04:11".
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  return { data, error, loading, reload, stamp };
}

/** `note`/`guarantee` strings the backend attaches to a payload, pulled out for display. */
export function honestyNotes(payload: Envelope | null | undefined): string[] {
  if (!payload) return [];
  return [payload.note, payload.guarantee].filter((v): v is string => Boolean(v && v.trim()));
}

/**
 * Re-read a `useApi` resource on a timer while it is live.
 *
 * The browser is only an observer here: the run itself is a backend thread, so polling records
 * what the backend says and never advances anything. `reload` from `useApi` is stable, which is
 * what keeps this from re-arming the interval on every render.
 */
export function usePoll(reload: () => void, live: boolean, intervalMs = 4000): void {
  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(reload, intervalMs);
    return () => window.clearInterval(timer);
  }, [reload, live, intervalMs]);
}
