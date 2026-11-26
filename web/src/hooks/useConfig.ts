import { useEffect, useState } from "react";
import { fetchConfig, type AppConfig } from "../lib/api";

const FALLBACK: AppConfig = { faultsEnabled: false, dashboardUrl: null };

export function useConfig(): AppConfig {
  const [config, setConfig] = useState<AppConfig>(FALLBACK);
  useEffect(() => {
    const ac = new AbortController();
    fetchConfig({ signal: ac.signal }).then((c) => {
      if (!ac.signal.aborted) setConfig(c);
    });
    return () => ac.abort();
  }, []);
  return config;
}
