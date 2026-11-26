import { MAX_SHARE_URL_LENGTH, encodeShare, payloadFromChat, shareUrl, startingStateOnly } from "../lib/share";
import { usePlayground } from "../state/PlaygroundContext";
import { useToast } from "./Toast";

const TOO_LONG = "This chat is too long for a link. Copy a link with the model, params, system prompt and first message instead?";

export function ShareButton() {
  const { activeChat } = usePlayground();
  const toast = useToast();
  const empty = activeChat.turns.length === 0 && activeChat.draft.trim() === "" && activeChat.systemPrompt.trim() === "";

  const share = async () => {
    try {
      let payload = payloadFromChat(activeChat);
      let url = shareUrl(await encodeShare(payload));
      if (url.length > MAX_SHARE_URL_LENGTH) {
        if (!window.confirm(TOO_LONG)) return;
        payload = startingStateOnly(payload);
        url = shareUrl(await encodeShare(payload));
        if (url.length > MAX_SHARE_URL_LENGTH) {
          toast("This chat is too long to share as a link.");
          return;
        }
      }
      await navigator.clipboard.writeText(url);
      toast("Link copied");
    } catch {
      toast("Couldn't create a share link.");
    }
  };

  return (
    <button
      type="button"
      className="btn btn-ghost share-button"
      disabled={empty}
      title={empty ? "Nothing to share yet" : "Copy a link to this chat"}
      onClick={() => void share()}
    >
      Share
    </button>
  );
}
