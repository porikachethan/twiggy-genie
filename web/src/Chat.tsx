import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { isAbort, messageOf, type Api } from "./api";
import { CartPanel, CartSheet } from "./CartPanel";
import { MessageView, type Message } from "./Message";
import { OrderTracker } from "./OrderTracker";
import { load, ORDERS_KEY, save } from "./storage";
import type { Cart, ChatEvent, Profile } from "./types";
import { VoiceControls } from "./VoiceControls";

const IDEAS = [
  "Something spicy under ₹300 that arrives in 45 minutes",
  "A dessert under ₹150",
  "Bhai, kuch paneer wala khana hai",
];
const LOST =
  "The connection dropped before Genie finished. Reload the chat to see what happened before you try again.";

let nextId = 0;
const newMessage = (role: Message["role"], text: string): Message => ({ id: nextId++, role, text });

/** What one event from POST /api/chat changes in Genie's reply. */
function applyEvent(reply: Message, { event, data }: ChatEvent): Message {
  const tools = reply.tools ?? [];
  switch (event) {
    case "token":
      // After a preview the server also sends it as text, which the card already shows.
      return reply.preview ? reply : { ...reply, text: reply.text + data.text };
    case "tool_start":
      return { ...reply, tools: [...tools, { name: data.name }] };
    case "tool_end":
      return { ...reply, tools: [...tools.slice(0, -1), data] };
    case "preview":
      return { ...reply, preview: data };
    case "error":
      return { ...reply, error: data.message };
    case "done":
      return { ...reply, stats: data, streaming: false };
    default:
      return reply;
  }
}

/** What to read aloud for a message. */
function spoken({ text, preview }: Message): string {
  const parts = [text];
  if (preview)
    parts.push(
      `Total ₹${preview.total}, arriving in about ${preview.eta_minutes} minutes. Say or type yes to order.`,
    );
  // Without its commas, ₹2,448 is read as one number.
  return parts
    .filter(Boolean)
    .join(" ")
    .replace(/₹\s*\d[\d,]*\d/g, (price) => price.replaceAll(",", ""));
}

interface Props {
  api: Api;
  profile: Profile;
  hidden: boolean;
}

export function Chat({ api, profile, hidden }: Props) {
  const [messages, setMessages] = useState<Message[] | null>(null);
  const [historyError, setHistoryError] = useState("");
  const [cart, setCart] = useState<Cart | null>(null);
  const [cartError, setCartError] = useState("");
  const [orders, setOrders] = useState(() => load<number[]>(ORDERS_KEY, []));
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const turn = useRef<AbortController | null>(null);
  const log = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);

  const loadHistory = useCallback(
    async (signal?: AbortSignal) => {
      setMessages(null);
      setHistoryError("");
      try {
        const history = await api.getHistory(signal);
        atBottom.current = true;
        setMessages(history.map(({ role, content }) => newMessage(role, content)));
      } catch (error) {
        if (!isAbort(error)) setHistoryError(messageOf(error));
      }
    },
    [api],
  );
  const loadCart = useCallback(
    async (signal?: AbortSignal) => {
      setCartError("");
      try {
        setCart(await api.getCart(signal));
      } catch (error) {
        if (!isAbort(error)) setCartError(messageOf(error));
      }
    },
    [api],
  );

  useEffect(() => {
    const abort = new AbortController();
    void loadHistory(abort.signal);
    void loadCart(abort.signal);
    return () => {
      abort.abort();
      turn.current?.abort();
    };
  }, [loadHistory, loadCart]);

  useEffect(() => save(ORDERS_KEY, orders), [orders]);

  // Follow new text, unless the user has scrolled up to read something.
  useEffect(() => {
    if (atBottom.current && log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [messages, hidden]);

  const removeOrder = useCallback(
    (orderId: number) => setOrders((ids) => ids.filter((id) => id !== orderId)),
    [],
  );

  async function send(text: string) {
    if (busy || !text) return;
    const question = newMessage("user", text);
    const reply: Message = { ...newMessage("assistant", ""), streaming: true };
    const update = (change: (message: Message) => Message) =>
      setMessages((all) => (all ?? []).map((m) => (m.id === reply.id ? change(m) : m)));

    setBusy(true);
    atBottom.current = true;
    setMessages((all) => [...(all ?? []), question, reply]);
    const abort = new AbortController();
    turn.current = abort;

    let started = false;
    let finished = false;
    let failed = false;
    let sentOrder = false;
    let ordered = false;
    try {
      await api.chat(text, abort.signal, (event) => {
        started = true;
        update((message) => applyEvent(message, event));
        if (event.event === "cart") {
          setCart(event.data);
          setCartError("");
        } else if (event.event === "order") {
          ordered = true;
          const { order_id } = event.data;
          setOrders((ids) => [order_id, ...ids.filter((id) => id !== order_id)]);
        } else if (event.event === "tool_end" && event.data.name === "place_order") {
          sentOrder = event.data.ok;
        } else if (event.event === "error") failed = true;
        else if (event.event === "done") finished = true;
      });
      if (!finished) throw new Error("The stream ended early");
      // place_order worked but nothing was ordered: the server wants a second yes.
      if (sentOrder && !ordered && !failed)
        update((message) => ({ ...message, needsSecondYes: true }));
    } catch (error) {
      if (isAbort(error)) return;
      update((message) => ({
        ...message,
        streaming: false,
        error: started ? LOST : messageOf(error),
      }));
      if (!started) setDraft((current) => current || text);
      void loadCart();
    } finally {
      if (turn.current === abort) setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const text = draft.trim();
    if (busy || !messages || !text) return;
    setDraft("");
    void send(text);
  }

  const last = messages?.at(-1);
  const lastReply = messages?.findLast((message) => message.role === "assistant");
  const cartProps = { cart, error: cartError, onRetry: () => void loadCart() };

  return (
    <main className="chat" hidden={hidden}>
      <div className="conversation">
        {orders.map((id) => (
          <OrderTracker key={id} api={api} orderId={id} onRemove={removeOrder} />
        ))}
        {!profile.city && (
          <p className="note">
            Genie needs your city to find food. <a href="#profile">Set up your profile</a>
          </p>
        )}
        <div
          className="log"
          ref={log}
          role="log"
          aria-label="Conversation with Genie"
          aria-busy={busy}
          tabIndex={0}
          onScroll={({ currentTarget: box }) => {
            atBottom.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
          }}
        >
          {historyError ? (
            <div className="center" role="alert">
              <p>{historyError}</p>
              <button type="button" className="primary" onClick={() => void loadHistory()}>
                Try again
              </button>
            </div>
          ) : !messages ? (
            <div className="center" role="status">
              <span className="spinner" /> Loading your chat…
            </div>
          ) : messages.length === 0 ? (
            <div className="center welcome">
              <h1>What are you craving?</h1>
              <div className="ideas">
                {IDEAS.map((idea) => (
                  <button key={idea} type="button" onClick={() => void send(idea)}>
                    {idea}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((message) => (
              <MessageView
                key={message.id}
                message={message}
                // Any later message cancels a preview, so only the newest can be confirmed.
                canConfirm={message === last && !busy}
                onYes={() => void send("yes")}
              />
            ))
          )}
          {last?.error === LOST && (
            <button type="button" className="link" onClick={() => void loadHistory()}>
              Reload the chat
            </button>
          )}
        </div>
        <CartSheet {...cartProps} />
        <div className="voice">
          <VoiceControls
            onTranscript={setDraft}
            busy={busy}
            lastReply={lastReply ? spoken(lastReply) : ""}
          />
        </div>
        <form className="composer" onSubmit={submit}>
          <input
            aria-label="Message Genie"
            placeholder="Tell Genie what you want"
            autoComplete="off"
            enterKeyHint="send"
            maxLength={1000}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          <button type="submit" className="primary" disabled={busy || !messages || !draft.trim()}>
            Send
          </button>
        </form>
      </div>
      <aside className="cart card" aria-label="Your cart">
        <h2>Your cart</h2>
        <CartPanel {...cartProps} />
      </aside>
    </main>
  );
}
