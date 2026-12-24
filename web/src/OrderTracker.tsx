import { useEffect, useState } from "react";
import { ApiError, isAbort, type Api } from "./api";
import { STAGES, type OrderStatus } from "./types";

const RETRY_MS = 3000;
const isFinal = (status: OrderStatus | null) => status === "DELIVERED" || status === "CANCELLED";

interface Props {
  api: Api;
  orderId: number;
  onRemove: (orderId: number) => void;
}

export function OrderTracker({ api, orderId, onRemove }: Props) {
  const [status, setStatus] = useState<OrderStatus | null>(null);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    const abort = new AbortController();
    let timer: number | undefined;
    let latest: OrderStatus | null = null;

    async function follow() {
      try {
        await api.orderEvents(orderId, abort.signal, ({ data }) => {
          latest = data.status;
          setStatus(data.status);
          setOffline(false);
        });
      } catch (error) {
        if (isAbort(error)) return;
        if (error instanceof ApiError && error.status === 404) {
          onRemove(orderId);
          return;
        }
      }
      // The server ends the stream after the last status. Any other end is a lost connection.
      if (abort.signal.aborted || isFinal(latest)) return;
      setOffline(true);
      timer = window.setTimeout(follow, RETRY_MS);
    }

    void follow();
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [api, orderId, onRemove]);

  const current = STAGES.findIndex((stage) => stage.status === status);
  return (
    <section className="tracker" aria-label={`Order ${orderId}`}>
      <div className="tracker-head">
        <h2>Order #{orderId}</h2>
        <span role="status">
          {offline
            ? "Reconnecting…"
            : status === "CANCELLED"
              ? "Cancelled"
              : (STAGES[current]?.label ?? "Loading…")}
        </span>
        {isFinal(status) && (
          <button type="button" className="link" onClick={() => onRemove(orderId)}>
            Dismiss
          </button>
        )}
      </div>
      {status !== "CANCELLED" && (
        <ol className="stages">
          {STAGES.map((stage, index) => (
            <li
              key={stage.status}
              className={index <= current ? "reached" : undefined}
              aria-current={index === current ? "step" : undefined}
            >
              {stage.label}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
