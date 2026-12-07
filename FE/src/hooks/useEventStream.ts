import { useEffect } from "react";
import { startEventStream, stopEventStream } from "../api/eventStream";

export const useEventStream = (enabled: boolean) => {
  useEffect(() => {
    if (!enabled) {
      return;
    }

    startEventStream();

    return () => {
      stopEventStream();
    };
  }, [enabled]);
};
