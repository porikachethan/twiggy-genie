import { useEffect, useRef, useState } from "react";
import { money, type Cart } from "./types";

interface Props {
  cart: Cart | null;
  error: string;
  onRetry: () => void;
}

export function CartPanel({ cart, error, onRetry }: Props) {
  if (!cart)
    return error ? (
      <div role="alert">
        <p className="error">{error}</p>
        <button type="button" className="link" onClick={onRetry}>
          Load the cart again
        </button>
      </div>
    ) : (
      <p className="muted" role="status">
        <span className="spinner" /> Loading your cart…
      </p>
    );
  if (!cart.items.length)
    return <p className="muted">Nothing here yet. Tell Genie what you feel like eating.</p>;
  return (
    <>
      <p className="cart-from">
        {cart.restaurant?.name}
        {cart.restaurant && !cart.restaurant.is_open && <span className="closed"> Closed now</span>}
      </p>
      <ul className="lines">
        {cart.items.map((item) => (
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
        <span className="amount">{money(cart.total)}</span>
      </p>
    </>
  );
}

/** On small screens: a bar that opens the cart as a bottom sheet. */
export function CartSheet(props: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const { cart } = props;
  const count = cart?.items.reduce((sum, item) => sum + item.quantity, 0) ?? 0;

  useEffect(() => {
    // The bar is hidden on wide screens, so do not leave its sheet open there.
    const wide = window.matchMedia("(min-width: 861px)");
    const close = () => wide.matches && dialog.current?.close();
    wide.addEventListener("change", close);
    return () => wide.removeEventListener("change", close);
  }, []);

  return (
    <>
      <button
        type="button"
        className="cart-bar"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => {
          dialog.current?.showModal();
          setOpen(true);
        }}
      >
        <span>Cart{count > 0 && ` · ${count} ${count === 1 ? "item" : "items"}`}</span>
        <span className="amount">{cart ? (count ? money(cart.total) : "Empty") : "…"}</span>
      </button>
      <dialog
        ref={dialog}
        className="sheet"
        aria-label="Your cart"
        onClose={() => setOpen(false)}
        onClick={(event) => {
          // A click on the dialog itself, not its contents, is on the backdrop.
          if (event.target === dialog.current) dialog.current.close();
        }}
      >
        <div className="sheet-body">
          <div className="sheet-head">
            <h2>Your cart</h2>
            <button type="button" className="link" onClick={() => dialog.current?.close()}>
              Close
            </button>
          </div>
          <CartPanel {...props} />
        </div>
      </dialog>
    </>
  );
}
