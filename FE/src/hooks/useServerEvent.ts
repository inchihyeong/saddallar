import { useEffect, useRef } from "react";
import { subscribeServerEvent } from "../api/eventStream";

export const useServerEvent = (
  name: string,
  handler: (data: unknown) => void,
) => {
  const handlerRef = useRef(handler);

  useEffect(() => {
    handlerRef.current = handler;
  }, [handler]);

  useEffect(
    () => subscribeServerEvent(name, (data) => handlerRef.current(data)),
    [name],
  );
};
