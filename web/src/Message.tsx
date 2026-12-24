import { money, type Preview } from "./types";

export interface ToolStep {
  name: string;
  args?: Record<string, unknown>;
  ms?: number;
  ok?: boolean; // Missing while the tool is running.
}

export interface Message {
  id: number;
  role: "user" | "assistant";
  text: string;
  streaming?: boolean;
  tools?: ToolStep[];
  preview?: Preview;
  needsSecondYes?: boolean;
  error?: string;
  stats?: { tokens: number; latency_ms: number };
}

const TOOL_LABELS: Record<string, [running: string, finished: string]> = {
  search_restaurants: ["Searching restaurants", "Searched restaurants"],
  get_menu: ["Reading the menu", "Read the menu"],
  add_to_cart: ["Adding to your cart", "Added to cart"],
  view_cart: ["Checking your cart", "Checked the cart"],
  set_cart_quantity: ["Updating your cart", "Changed a quantity"],
  remove_from_cart: ["Updating your cart", "Removed from cart"],
  preview_order: ["Preparing your order", "Previewed the order"],
  place_order: ["Placing your order", "Sent the order"],
  track_order: ["Checking your order", "Checked the order"],
  cancel_order: ["Cancelling your order", "Asked to cancel the order"],
};
const label = (name: string, finished: boolean) =>
  TOOL_LABELS[name]?.[finished ? 1 : 0] ?? name;

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;

interface Props {
  message: Message;
  canConfirm: boolean;
  onYes: () => void;
}

export function MessageView({ message, canConfirm, onYes }: Props) {
  if (message.role === "user") return <div className="bubble user">{message.text}</div>;
  const { text, tools = [], preview, streaming, error, needsSecondYes } = message;
  const running = tools.find((tool) => tool.ok === undefined);
  return (
    <div className="reply">
      {tools.length > 0 && <ToolTrace message={message} tools={tools} />}
      {/* React escapes text, so nothing the model writes is ever treated as HTML. */}
      {text && <div className="bubble genie">{text}</div>}
      {preview && (
        <PreviewCard
          preview={preview}
          active={canConfirm || !!streaming}
          ready={canConfirm}
          onYes={onYes}
        />
      )}
      {needsSecondYes && canConfirm && (
        <button type="button" className="primary confirm" onClick={onYes}>
          Yes, order it
        </button>
      )}
      {streaming && !preview && (running || !text) && (
        <div className="working">
          <span className="spinner" /> {running ? label(running.name, false) : "Thinking"}…
        </div>
      )}
      {error && <div className="error">{error}</div>}
    </div>
  );
}

function ToolTrace({ message, tools }: { message: Message; tools: ToolStep[] }) {
  const { stats } = message;
  return (
    <details className="trace">
      <summary>
        {tools.length} {tools.length === 1 ? "step" : "steps"}
        {stats && ` · ${seconds(stats.latency_ms)}`}
      </summary>
      <ol>
        {tools.map((tool, index) => (
          <li key={index} className={tool.ok === false ? "failed" : undefined}>
            <span>
              {label(tool.name, tool.ok !== undefined)}
              {tool.ok === false && " (didn't work)"}
            </span>
            <span className="muted">{tool.ms === undefined ? "running" : seconds(tool.ms)}</span>
            <code>
              {tool.name}
              {Object.entries(tool.args ?? {}).map(
                ([name, value]) => ` ${name}=${JSON.stringify(value)}`,
              )}
            </code>
          </li>
        ))}
      </ol>
      {stats && stats.tokens > 0 && (
        <p className="muted">{stats.tokens.toLocaleString("en-IN")} tokens used</p>
      )}
    </details>
  );
}

interface PreviewProps {
  preview: Preview;
  active: boolean;
  ready: boolean; // False for the moment before the reply has finished.
  onYes: () => void;
}

function PreviewCard({ preview, active, ready, onYes }: PreviewProps) {
  return (
    <section className="card preview" aria-label="Order preview">
      <h2>{preview.restaurant.name}</h2>
      <ul className="lines">
        {preview.items.map((item) => (
          <li key={item.dish_id}>
            <span>
              {item.quantity} × {item.name}
            </span>
            <span className="amount">{money(item.line_total)}</span>
          </li>
        ))}
      </ul>
      <p className="total">
        <span>Total</span>
        <span className="amount">{money(preview.total)}</span>
      </p>
      <dl>
        <dt>Arrives in</dt>
        <dd>about {preview.eta_minutes} min</dd>
        <dt>Deliver to</dt>
        <dd>
          {preview.address ?? (
            <>
              Your saved location. <a href="#profile">Add an address</a>
            </>
          )}
        </dd>
      </dl>
      {active ? (
        <button type="button" className="primary" disabled={!ready} onClick={onYes}>
          Yes, order for {money(preview.total)}
        </button>
      ) : (
        <p className="muted">You've already answered this preview.</p>
      )}
    </section>
  );
}
