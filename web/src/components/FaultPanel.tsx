import type { Faults } from "../lib/api";

const CODES = [429, 500, 503, 401, 404] as const;

type Props = { faults: Faults; onChange(f: Faults): void };

export function FaultPanel({ faults, onChange }: Props) {
  return (
    <div className="fault-panel" id="fault-panel" role="group" aria-label="Fault injection">
      <fieldset className="fault-group">
        <legend className="field-label">Simulate upstream error</legend>
        <div className="fault-options">
          <label className="fault-option">
            <input
              type="radio"
              name="fault-simulate"
              checked={faults.simulate === null}
              onChange={() => onChange({ ...faults, simulate: null })}
            />
            none
          </label>
          {CODES.map((c) => (
            <label key={c} className="fault-option">
              <input
                type="radio"
                name="fault-simulate"
                checked={faults.simulate === c}
                onChange={() => onChange({ ...faults, simulate: c })}
              />
              {c}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="fault-drop">
        <span className="field-label">Drop after N chunks</span>
        <input
          className="input"
          type="number"
          inputMode="numeric"
          min={1}
          max={1000}
          step={1}
          placeholder="off"
          value={faults.dropAfter ?? ""}
          onChange={(e) => {
            const n = Math.floor(Number(e.target.value));
            onChange({ ...faults, dropAfter: e.target.value === "" || !(n >= 1) ? null : n });
          }}
        />
      </label>
      <button
        type="button"
        className="btn btn-secondary btn-compact"
        disabled={faults.simulate === null && faults.dropAfter === null}
        onClick={() => onChange({ simulate: null, dropAfter: null })}
      >
        Clear faults
      </button>
      <p className="fault-note">
        Faults stay on for every request until cleared. A drop cuts the answer after N chunks (or at its end if it is
        shorter). With an error selected too, that error arrives at the cut instead of before the answer.
      </p>
    </div>
  );
}
