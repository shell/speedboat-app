import type { ApiErrorShape, Model } from "../lib/api";
import { ErrorNotice } from "./ErrorNotice";
import { modelLabel } from "../lib/models";

type Props = {
  status: "loading" | "ready" | "error";
  models: Model[];
  error: ApiErrorShape | null;
  retry(): void;
  value: string;
  onChange(model: string): void;
};

export function ModelPicker({ status, models, error, retry, value, onChange }: Props) {
  if (status === "loading") {
    return (
      <div className="field model-picker" aria-busy="true">
        <span className="field-label">Model</span>
        <div className="skeleton skeleton-select" role="status">
          <span className="sr-only">Loading models</span>
        </div>
      </div>
    );
  }

  if (status === "error" && error) {
    return (
      <div className="field model-picker">
        <span className="field-label">Model</span>
        <ErrorNotice error={error} onRetry={retry} />
      </div>
    );
  }

  const known = models.some((m) => m.id === value);
  return (
    <div className="field model-picker">
      <label className="field-label" htmlFor="model-select">
        Model
      </label>
      {models.length === 0 ? (
        <p className="picker-empty">No chat models are available.</p>
      ) : (
        <select id="model-select" className="input select" value={value} onChange={(e) => onChange(e.target.value)}>
          {!known && <option value={value}>{value ? `${value} (unavailable)` : "Choose a model"}</option>}
          {models.map((m) => (
            <option key={m.id} value={m.id}>
              {modelLabel(m)}
            </option>
          ))}
        </select>
      )}
    </div>
  );
}
