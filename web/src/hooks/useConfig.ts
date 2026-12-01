import { useEffect, useState } from "react";
import { fetchConfig, type AppConfig } from "../lib/api";

const FALLBACK: AppConfig = { faultsEnabled: false, dashboardUrl: null, parasailDashboardUrl: null };
const RETRY_MS = 5000;
const MAX_RETRIES = 12;

/**
 * fetchConfig falls back to "nothing enabled" on any failure. If the server was down at page load,
 * keep asking for a while so the footer controls appear once it is back.
 */
export function useConfig(): AppConfig {
  const [config, setConfig] = useState<AppConfig>(FALLBACK);
  useEffect(() => {
    const ac = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = (left: number) => {
      fetchConfig({ signal: ac.signal }).then((c) => {
        if (ac.signal.aborted) return;
        setConfig(c);
        const empty = !c.faultsEnabled && c.dashboardUrl === null && c.parasailDashboardUrl === null;
        if (empty && left > 0) timer = setTimeout(() => load(left - 1), RETRY_MS);
      });
    };
    load(MAX_RETRIES);
    return () => {
      ac.abort();
      clearTimeout(timer);
    };
  }, []);
  return config;
}
