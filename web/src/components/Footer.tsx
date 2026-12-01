import { useState } from "react";
import type { AppConfig, Faults } from "../lib/api";
import { FaultPanel } from "./FaultPanel";

export function faultBadge(f: Faults): string | null {
  const parts: string[] = [];
  if (f.simulate !== null) parts.push(String(f.simulate));
  if (f.dropAfter !== null) parts.push(`drop after ${f.dropAfter}`);
  return parts.length ? `Faults on: ${parts.join(", ")}` : null;
}

type Simulation = { running: boolean; canStart: boolean; onStart(): void; onStop(): void };
type Props = { config: AppConfig; faults: Faults; onFaults(f: Faults): void; simulation: Simulation };

export function Footer({ config, faults, onFaults, simulation }: Props) {
  const [open, setOpen] = useState(false);
  const badge = faultBadge(faults);
  return (
    <footer className="footer">
      {config.faultsEnabled && open && (
        <div className="column">
          <FaultPanel faults={faults} onChange={onFaults} />
        </div>
      )}
      <div className="column footer-bar">
        {config.dashboardUrl && (
          <a className="footer-link" href={config.dashboardUrl} target="_blank" rel="noreferrer">
            Service health
          </a>
        )}
        {config.parasailDashboardUrl && (
          <a className="footer-link" href={config.parasailDashboardUrl} target="_blank" rel="noreferrer">
            Parasail usage
          </a>
        )}
        {simulation.running ? (
          <button type="button" className="footer-link footer-sim is-running" onClick={simulation.onStop}>
            <span className="dot" aria-hidden="true" />
            Stop simulation
          </button>
        ) : (
          <button
            type="button"
            className="footer-link footer-sim"
            disabled={!simulation.canStart}
            title="Sends follow-ups picked from each reply, 1 to 7 seconds apart, until stopped"
            onClick={simulation.onStart}
          >
            Simulate user activity
          </button>
        )}
        {config.faultsEnabled && (
          <button
            type="button"
            className="footer-link footer-toggle"
            aria-expanded={open}
            aria-controls="fault-panel"
            onClick={() => setOpen((o) => !o)}
          >
            Fault injection
          </button>
        )}
        {config.faultsEnabled && badge && (
          <span className="fault-badge" role="status">
            {badge}
          </span>
        )}
      </div>
    </footer>
  );
}
