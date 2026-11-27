import { useEffect, useId, useRef, useState } from "react";
import { countStop, MAX_STOP, PARAM_BOUNDS, parseMaxTokens, parseSeed, parseStop } from "../lib/params";
import { DEFAULT_PARAMS, type Params } from "../state/types";

type Props = { params: Params; onChange(p: Partial<Params>): void };

type SliderProps = {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  onCommit(n: number): void;
};

/** Range + number input bound to the same value. The number field keeps its own text while typing. */
function SliderField({ label, value, min, max, step, onCommit }: SliderProps) {
  const id = useId();
  const [text, setText] = useState(String(value));
  useEffect(() => {
    setText((t) => (Number(t) === value && t.trim() !== "" ? t : String(value)));
  }, [value]);
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {label}
      </label>
      <div className="slider-row">
        <input
          type="range"
          aria-label={`${label} slider`}
          min={min}
          max={max}
          step={step}
          value={value}
          onChange={(e) => onCommit(Number(e.target.value))}
        />
        <input
          id={id}
          type="number"
          className="input input-compact num"
          min={min}
          max={max}
          step={step}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            const n = Number(e.target.value);
            if (e.target.value.trim() !== "" && Number.isFinite(n) && n >= min && n <= max) onCommit(n);
          }}
          onBlur={() => setText(String(value))}
        />
      </div>
    </div>
  );
}

function ParamsForm({ params, onChange }: Props) {
  const ids = { max: useId(), stop: useId(), seed: useId() };
  const [maxText, setMaxText] = useState(String(params.max_tokens));
  const [stopText, setStopText] = useState(params.stop.join(", "));
  const [seedText, setSeedText] = useState(params.seed === null ? "" : String(params.seed));
  const seedInvalid = parseSeed(seedText) === undefined;
  const stopOver = countStop(stopText) > MAX_STOP;

  return (
    <>
      <SliderField
        label="Temperature"
        value={params.temperature}
        min={PARAM_BOUNDS.temperature.min}
        max={PARAM_BOUNDS.temperature.max}
        step={0.01}
        onCommit={(n) => onChange({ temperature: n })}
      />
      <SliderField
        label="Top P"
        value={params.top_p}
        min={PARAM_BOUNDS.top_p.min}
        max={PARAM_BOUNDS.top_p.max}
        step={0.01}
        onCommit={(n) => onChange({ top_p: n })}
      />

      <div className="field">
        <label className="field-label" htmlFor={ids.max}>
          Max tokens
        </label>
        <input
          id={ids.max}
          type="number"
          className="input input-compact num"
          min={PARAM_BOUNDS.max_tokens.min}
          max={PARAM_BOUNDS.max_tokens.max}
          step={1}
          value={maxText}
          onChange={(e) => {
            setMaxText(e.target.value);
            const n = parseMaxTokens(e.target.value);
            if (n !== undefined) onChange({ max_tokens: n });
          }}
          onBlur={() => setMaxText(String(params.max_tokens))}
        />
      </div>

      <div className="field">
        <label className="field-label" htmlFor={ids.stop}>
          Stop sequences
        </label>
        <input
          id={ids.stop}
          type="text"
          className={`input input-compact mono${stopOver ? " is-warning" : ""}`}
          placeholder="e.g. ###, END"
          value={stopText}
          aria-describedby={`${ids.stop}-help`}
          onChange={(e) => {
            setStopText(e.target.value);
            onChange({ stop: parseStop(e.target.value) });
          }}
        />
        <p id={`${ids.stop}-help`} className={stopOver ? "help help-warning" : "help"}>
          {stopOver ? `Only the first ${MAX_STOP} are sent.` : `Comma-separated, up to ${MAX_STOP}.`}
        </p>
      </div>

      <div className="field">
        <label className="field-label" htmlFor={ids.seed}>
          Seed
        </label>
        <input
          id={ids.seed}
          type="text"
          inputMode="numeric"
          className={`input input-compact mono${seedInvalid ? " is-error" : ""}`}
          placeholder="Random"
          value={seedText}
          aria-invalid={seedInvalid}
          aria-describedby={`${ids.seed}-help`}
          onChange={(e) => {
            setSeedText(e.target.value);
            const s = parseSeed(e.target.value);
            if (s !== undefined) onChange({ seed: s });
          }}
        />
        <p id={`${ids.seed}-help`} className={seedInvalid ? "help help-error" : "help"}>
          {seedInvalid ? "Seed must be a whole number." : "Leave blank for a random seed."}
        </p>
      </div>
    </>
  );
}

function summary(p: Params): string {
  return `T ${p.temperature} · P ${p.top_p} · ${p.max_tokens} tok`;
}

export function ParamsPanel({ params, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const [resetKey, setResetKey] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    root.current?.querySelector<HTMLInputElement>(".params-panel input")?.focus();
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open]);

  const close = () => {
    setOpen(false);
    toggle.current?.focus();
  };

  return (
    <div
      className="params"
      ref={root}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          close();
        }
      }}
    >
      <button
        ref={toggle}
        type="button"
        className={`btn btn-secondary params-toggle${open ? " is-open" : ""}`}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
      >
        Parameters <span className="params-summary">{summary(params)}</span>
      </button>
      {open && (
        <div id={panelId} className="params-panel" role="group" aria-label="Sampling parameters">
          <ParamsForm key={resetKey} params={params} onChange={onChange} />
          <div className="params-foot">
            <p className="help">The mock ignores sampling params; the real API applies them.</p>
            <button
              type="button"
              className="btn btn-ghost btn-compact"
              onClick={() => {
                onChange({ ...DEFAULT_PARAMS, stop: [] });
                setResetKey((k) => k + 1);
              }}
            >
              Reset
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
