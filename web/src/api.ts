import { readEvents } from "./sse";
import type {
  Cart,
  ChatEvent,
  HistoryMessage,
  OrderEvent,
  Profile,
  ProfileUpdate,
} from "./types";

const UNREACHABLE = "Can't reach Twiggy right now. Check your connection and try again.";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export const isAbort = (error: unknown) =>
  error instanceof DOMException && error.name === "AbortError";

export const messageOf = (error: unknown) =>
  error instanceof ApiError ? error.message : UNREACHABLE;

/** Turn an error response into text. detail is a string, or a list for a 422. */
async function toError(response: Response): Promise<ApiError> {
  let message = UNREACHABLE;
  try {
    const { detail } = (await response.json()) as {
      detail?: string | { loc: (string | number)[]; msg: string }[];
    };
    if (typeof detail === "string") message = detail;
    else if (detail?.length)
      message = detail.map(({ loc, msg }) => `${loc.at(-1)}: ${msg}`).join(". ");
  } catch {
    // Not JSON: a crash, or the dev proxy could not reach the server.
  }
  return new ApiError(response.status, message);
}

interface Options {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
}

async function send(path: string, token: string | null, options: Options): Promise<Response> {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method: options.method ?? "GET",
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: options.signal,
  });
  if (!response.ok) throw await toError(response);
  return response;
}

export async function authenticate(
  action: "login" | "signup",
  email: string,
  password: string,
): Promise<string> {
  const response = await send(`/api/auth/${action}`, null, {
    method: "POST",
    body: { email, password },
  });
  return ((await response.json()) as { token: string }).token;
}

export type Api = ReturnType<typeof createApi>;

/** The calls that need a token. onExpired runs when the server rejects it. */
export function createApi(token: string, onExpired: () => void) {
  async function call(path: string, options: Options = {}): Promise<Response> {
    try {
      return await send(path, token, options);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) onExpired();
      throw error;
    }
  }
  async function json<T>(path: string, options?: Options): Promise<T> {
    return (await (await call(path, options)).json()) as T;
  }
  async function stream<E>(path: string, options: Options, onEvent: (event: E) => void) {
    const response = await call(path, options);
    if (!response.body) throw new Error("The response has no body");
    await readEvents(response.body, (event) => onEvent(event as E));
  }

  return {
    getProfile: (signal?: AbortSignal) => json<Profile>("/api/profile", { signal }),
    saveProfile: (body: ProfileUpdate) => json<Profile>("/api/profile", { method: "PUT", body }),
    getCart: (signal?: AbortSignal) => json<Cart>("/api/cart", { signal }),
    getHistory: async (signal?: AbortSignal) =>
      (await json<{ messages: HistoryMessage[] }>("/api/chat/history", { signal })).messages,
    chat: (message: string, signal: AbortSignal, onEvent: (event: ChatEvent) => void) =>
      stream("/api/chat", { method: "POST", body: { message }, signal }, onEvent),
    orderEvents: (orderId: number, signal: AbortSignal, onEvent: (event: OrderEvent) => void) =>
      stream(`/api/orders/${orderId}/events`, { signal }, onEvent),
  };
}
