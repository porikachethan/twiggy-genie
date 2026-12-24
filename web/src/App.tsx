import { useCallback, useEffect, useMemo, useState } from "react";
import { createApi, isAbort, messageOf } from "./api";
import { Chat } from "./Chat";
import { Login } from "./Login";
import { ProfilePage } from "./ProfilePage";
import { load, ORDERS_KEY, save, TOKEN_KEY } from "./storage";
import type { Profile } from "./types";

export function App() {
  const [token, setToken] = useState(() => load<string | null>(TOKEN_KEY, null));
  const [notice, setNotice] = useState("");

  const signIn = (newToken: string) => {
    save(TOKEN_KEY, newToken);
    setNotice("");
    setToken(newToken);
  };
  const signOut = useCallback((reason = "") => {
    save(TOKEN_KEY, null);
    save(ORDERS_KEY, null);
    window.location.hash = "";
    setNotice(reason);
    setToken(null);
  }, []);

  if (!token) return <Login notice={notice} onToken={signIn} />;
  // The key gives each account a fresh start, with nothing left from the last one.
  return <SignedIn key={token} token={token} onSignOut={signOut} />;
}

function useHash(): string {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const update = () => setHash(window.location.hash);
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return hash;
}

function SignedIn({ token, onSignOut }: { token: string; onSignOut: (reason?: string) => void }) {
  const api = useMemo(
    () => createApi(token, () => onSignOut("Your session has ended. Please log in again.")),
    [token, onSignOut],
  );
  const onProfilePage = useHash() === "#profile";
  const [profile, setProfile] = useState<Profile | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    setError("");
    api
      .getProfile(abort.signal)
      .then(setProfile)
      .catch((reason: unknown) => {
        if (!isAbort(reason)) setError(messageOf(reason));
      });
    return () => abort.abort();
  }, [api, attempt]);

  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">
          Twiggy <b>Genie</b>
        </span>
        <nav aria-label="Main">
          <a href="#chat" aria-current={onProfilePage ? undefined : "page"}>
            Chat
          </a>
          <a href="#profile" aria-current={onProfilePage ? "page" : undefined}>
            Profile
          </a>
          <button type="button" className="link" onClick={() => onSignOut()}>
            Log out
          </button>
        </nav>
      </header>
      {error ? (
        <div className="center" role="alert">
          <p>{error}</p>
          <button type="button" className="primary" onClick={() => setAttempt(attempt + 1)}>
            Try again
          </button>
        </div>
      ) : !profile ? (
        <div className="center" role="status">
          <span className="spinner" /> Loading your account…
        </div>
      ) : (
        <>
          {/* Hidden rather than removed, so a reply keeps streaming on the profile page. */}
          <Chat api={api} profile={profile} hidden={onProfilePage} />
          {onProfilePage && <ProfilePage api={api} profile={profile} onSaved={setProfile} />}
        </>
      )}
    </div>
  );
}
