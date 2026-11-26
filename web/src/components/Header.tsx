import type { useModels } from "../hooks/useModels";
import { usePlayground } from "../state/PlaygroundContext";
import { ModelPicker } from "./ModelPicker";
import { ParamsPanel } from "./ParamsPanel";
import { ShareButton } from "./ShareButton";

export function Header({ models }: { models: ReturnType<typeof useModels> }) {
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
      </div>
    </header>
  );
}
