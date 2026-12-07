import { ApiError, authorizedFetch } from "./apiClient";
import {
  createEventStreamParser,
  type ParsedServerEvent,
} from "./eventStreamParser";

export const SERVER_EVENT = {
  CONNECTED: "connected",
  MESSAGE: "chat.message",
  ORDER_STATE: "order-state-event",
  AI_CHAT: "ai-chat-event",
  RECONNECTED: "stream.reconnected",
} as const;

type ServerEventListener = (data: unknown) => void;

const SUBSCRIBE_PATH = "/v1/sse/subscribe";
const COORDINATION_NAME = "sadalla-event-stream";
const INITIAL_RETRY_DELAY_MS = 1000;
const MAX_RETRY_DELAY_MS = 30000;
const SILENCE_TIMEOUT_MS = 45000;

const listeners = new Map<string, Set<ServerEventListener>>();
let controller: AbortController | null = null;
let channel: BroadcastChannel | null = null;
let hasConnected = false;

const emit = (name: string, data: unknown) => {
  listeners.get(name)?.forEach((listener) => {
    try {
      listener(data);
    } catch (caught) {
      console.error(caught);
    }
  });
};

const deliver = (event: ParsedServerEvent) => {
  if (event.name === SERVER_EVENT.CONNECTED) {
    if (hasConnected) {
      emit(SERVER_EVENT.RECONNECTED, event.data);
    }
    hasConnected = true;
  }

  emit(event.name, event.data);
};

const handleBroadcast = (message: MessageEvent<ParsedServerEvent>) => {
  deliver(message.data);
};

const waitFor = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });

const readEvents = async (
  body: ReadableStream<Uint8Array>,
  onChunk: () => void,
  onEvent: (event: ParsedServerEvent) => void,
) => {
  const reader = body.getReader();
  const push = createEventStreamParser(onEvent);

  for (;;) {
    const { done, value } = await reader.read();

    if (done) {
      return;
    }

    onChunk();
    push(value);
  }
};

const openConnection = async (
  signal: AbortSignal,
  onConnected: () => void,
) => {
  const connection = new AbortController();
  const abortConnection = () => connection.abort();
  let silenceTimer: ReturnType<typeof setTimeout> | undefined;

  const resetSilenceTimer = () => {
    clearTimeout(silenceTimer);
    silenceTimer = setTimeout(abortConnection, SILENCE_TIMEOUT_MS);
  };

  signal.addEventListener("abort", abortConnection, { once: true });
  resetSilenceTimer();

  try {
    const response = await authorizedFetch(SUBSCRIBE_PATH, {
      headers: { Accept: "text/event-stream" },
      signal: connection.signal,
    });

    if (!response.ok || !response.body) {
      await response.body?.cancel();
      throw new Error(`event stream connection failed: ${response.status}`);
    }

    await readEvents(response.body, resetSilenceTimer, (event) => {
      if (event.name === SERVER_EVENT.CONNECTED) {
        onConnected();
      }
      deliver(event);
      channel?.postMessage(event);
    });
  } finally {
    clearTimeout(silenceTimer);
    signal.removeEventListener("abort", abortConnection);
  }
};

const connectAsLeader = async (signal: AbortSignal) => {
  let retryDelay = INITIAL_RETRY_DELAY_MS;

  while (!signal.aborted) {
    try {
      await openConnection(signal, () => {
        retryDelay = INITIAL_RETRY_DELAY_MS;
      });
    } catch (caught) {
      if (signal.aborted) {
        return;
      }
      if (caught instanceof ApiError && caught.status === 401) {
        return;
      }
      console.error(caught);
    }

    await waitFor(retryDelay, signal);
    retryDelay = Math.min(retryDelay * 2, MAX_RETRY_DELAY_MS);
  }
};

const run = async (signal: AbortSignal) => {
  if (!("locks" in navigator)) {
    await connectAsLeader(signal);
    return;
  }

  let isLeader = false;

  await navigator.locks.request(
    COORDINATION_NAME,
    { ifAvailable: true },
    async (lock) => {
      if (!lock) {
        return;
      }
      isLeader = true;
      await connectAsLeader(signal);
    },
  );

  if (isLeader || signal.aborted) {
    return;
  }

  hasConnected = true;

  try {
    await navigator.locks.request(COORDINATION_NAME, { signal }, () =>
      connectAsLeader(signal),
    );
  } catch (caught) {
    if (!signal.aborted) {
      console.error(caught);
    }
  }
};

export const startEventStream = () => {
  if (controller) {
    return;
  }

  controller = new AbortController();
  hasConnected = false;

  if ("BroadcastChannel" in window) {
    channel = new BroadcastChannel(COORDINATION_NAME);
    channel.addEventListener("message", handleBroadcast);
  }

  void run(controller.signal);
};

export const stopEventStream = () => {
  controller?.abort();
  controller = null;

  channel?.removeEventListener("message", handleBroadcast);
  channel?.close();
  channel = null;
};

export const subscribeServerEvent = (
  name: string,
  listener: ServerEventListener,
) => {
  const current = listeners.get(name) ?? new Set<ServerEventListener>();
  current.add(listener);
  listeners.set(name, current);

  return () => {
    current.delete(listener);
    if (current.size === 0) {
      listeners.delete(name);
    }
  };
};
