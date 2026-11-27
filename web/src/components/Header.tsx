import type { Me } from "../lib/api";
import type { useModels } from "../hooks/useModels";
import { usePlayground } from "../state/PlaygroundContext";
import { ModelPicker } from "./ModelPicker";
import { ParamsPanel } from "./ParamsPanel";
import { ShareButton } from "./ShareButton";

type HeaderProps = {
  models: ReturnType<typeof useModels>;
  me: Me;
  onSignOut: () => void;
  /** Opens the org key panel (Task 10). */
  onOpenKey: () => void;
};

export function Header({ models, me, onSignOut, onOpenKey }: HeaderProps) {
  const { activeChat, dispatch } = usePlayground();
  return (
    <header className="header">
      <div className="header-inner">
        <ModelPicker
          status={models.status}
          models={models.models}
          error={models.error}
          retry={models.retry}
          value={activeChat.model}
          onChange={(model) => dispatch({ type: "chat/setModel", model })}
        />
        <ParamsPanel
          key={activeChat.id}
          params={activeChat.params}
          onChange={(params) => dispatch({ type: "chat/setParams", params })}
        />
        <ShareButton />
        <div className="identity">
          <span className="identity-text" title={`${me.org.name} · ${me.user.email}`}>
            {me.org.name} · {me.user.email}
          </span>
          {me.role === "admin" && (
            <button type="button" className="btn btn-ghost btn-compact" onClick={onOpenKey}>
              API key
            </button>
          )}
          <button type="button" className="btn btn-ghost btn-compact" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </div>
    </header>
  );
}
