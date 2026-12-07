import { isMobile } from "react-device-detect";
import { useLocation } from "react-router-dom";
import ChatDesktop from "./ui/ChatDesktop";
import ChatMobile from "./ui/ChatMobile";

export default function Chat() {
  const location = useLocation();
  const draft =
    typeof (location.state as { draft?: unknown } | null)?.draft === "string"
      ? (location.state as { draft: string }).draft
      : "";

  return isMobile ? (
    <ChatMobile initialDraft={draft} />
  ) : (
    <ChatDesktop initialDraft={draft} />
  );
}
