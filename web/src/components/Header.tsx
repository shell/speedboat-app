import { useRef, useState } from "react";
import type { Me } from "../lib/api";
import type { useModels } from "../hooks/useModels";
import { usePlayground } from "../state/PlaygroundContext";
import { ModelPicker } from "./ModelPicker";
import { OrgKeyPanel } from "./OrgKeyPanel";
import { ParamsPanel } from "./ParamsPanel";
import { ShareButton } from "./ShareButton";

type HeaderProps = {
  models: ReturnType<typeof useModels>;
  me: Me;
  onSignOut: () => void;
};

export function Header({ models, me, onSignOut }: HeaderProps) {
  const { activeChat, dispatch } = usePlayground();
  const [keyOpen, setKeyOpen] = useState(false);
  const keyTrigger = useRef<HTMLButtonElement>(null);
  return (
    <header className="header">
      <div className="header-inner">
        <ModelPicker
          status={models.status}
          models={models.models}
          error={models.error}
          retry={models.retry}
          onAddKey={me.role === "admin" ? () => setKeyOpen(true) : undefined}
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
          <div className="key-anchor">
            <button
              ref={keyTrigger}
              type="button"
              className="btn btn-ghost btn-compact"
              aria-expanded={keyOpen}
              aria-haspopup="dialog"
              onClick={() => setKeyOpen((o) => !o)}
            >
              API key
            </button>
            <OrgKeyPanel
              me={me}
              open={keyOpen}
              onClose={() => setKeyOpen(false)}
              triggerRef={keyTrigger}
              onChanged={models.retry}
            />
          </div>
          <button type="button" className="btn btn-ghost btn-compact" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </div>
    </header>
  );
}
