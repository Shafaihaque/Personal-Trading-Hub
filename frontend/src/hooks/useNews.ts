import { useCallback, useEffect, useState } from "react";
import { API } from "../config";

export interface Article {
  title: string;
  publisher: string;
  url: string;
  time_ago: string;
}

/** Headlines for a symbol. `failed` is true when the news couldn't be loaded,
 *  which is different from a symbol simply having no recent news. */
export function useNews(symbol: string, limit: number) {
  const [articles, setArticles] = useState<Article[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!symbol) return;
    let cancelled = false;
    setArticles(null);
    setFailed(false);
    fetch(`${API}/news/${encodeURIComponent(symbol)}?limit=${limit}`)
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((d) => {
        if (cancelled) return;
        if (!Array.isArray(d)) throw new Error("bad response");
        setArticles(d);
      })
      .catch(() => {
        if (cancelled) return;
        setArticles([]);
        setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [symbol, limit, attempt]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { articles, failed, retry };
}
