import { useState, type FormEvent } from "react";
import { authenticate, messageOf } from "./api";

export function Login({ notice, onToken }: { notice: string; onToken: (token: string) => void }) {
  const [action, setAction] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const signingUp = action === "signup";

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const token = await authenticate(action, email, password);
      // New accounts need a city before Genie can search for food.
      if (signingUp) window.location.hash = "profile";
      onToken(token);
    } catch (reason) {
      setError(messageOf(reason));
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <div className="login-intro">
        <span className="brand">
          Twiggy <b>Genie</b>
        </span>
        <h1>Say what you're craving. Genie finds it.</h1>
        <p>
          It keeps to your diet and allergies, and never orders until you say yes.
        </p>
      </div>
      <form className="card" onSubmit={submit}>
        <h2>{signingUp ? "Create your account" : "Log in"}</h2>
        {notice && !error && <p className="note">{notice}</p>}
        <label>
          Email
          <input
            type="email"
            autoComplete="email"
            required
            maxLength={254}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete={signingUp ? "new-password" : "current-password"}
            required
            minLength={signingUp ? 8 : undefined}
            maxLength={128}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {signingUp && <small>At least 8 characters.</small>}
        </label>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="primary" disabled={busy}>
          {busy && <span className="spinner" />}
          {signingUp ? "Sign up" : "Log in"}
        </button>
        <button
          type="button"
          className="link"
          disabled={busy}
          onClick={() => {
            setAction(signingUp ? "login" : "signup");
            setError("");
          }}
        >
          {signingUp ? "I already have an account" : "Create an account"}
        </button>
      </form>
    </main>
  );
}
