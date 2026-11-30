import { FormEvent, ReactNode, useEffect, useRef, useState } from "react";
import {
  AUTHENTICATION_REQUIRED_EVENT,
  ApiError,
  AuthenticationStatus,
  getAuthenticationStatus,
  loginWithPin,
  logout,
} from "./api";

interface AuthenticatedAppProps {
  onLogout: () => Promise<void>;
  lanAuthenticationEnabled: boolean;
}

interface AuthGateProps {
  children: (props: AuthenticatedAppProps) => ReactNode;
}

type GateState =
  | { kind: "checking" }
  | { kind: "unavailable"; message: string }
  | { kind: "ready"; status: AuthenticationStatus };

function messageForLoginFailure(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429) return "Too many attempts. Please wait a moment before trying again.";
    if (error.status === 401) return "That PIN was not accepted. Please try again.";
  }
  return "Sirena could not verify that PIN. Check the server connection and try again.";
}

export function AuthGate({ children }: AuthGateProps) {
  const [gate, setGate] = useState<GateState>({ kind: "checking" });
  const [pin, setPin] = useState("");
  const [loginError, setLoginError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const pinInput = useRef<HTMLInputElement>(null);

  async function refreshStatus() {
    setGate({ kind: "checking" });
    setLoginError(null);
    try {
      setGate({ kind: "ready", status: await getAuthenticationStatus() });
    } catch (error) {
      setGate({
        kind: "unavailable",
        message: error instanceof Error ? error.message : "Sirena could not be reached.",
      });
    }
  }

  useEffect(() => {
    void refreshStatus();
  }, []);

  useEffect(() => {
    function requireAuthentication() {
      setPin("");
      setLoginError("Your LAN session ended. Enter the PIN to continue.");
      setGate({ kind: "ready", status: { required: true, authenticated: false } });
      window.setTimeout(() => pinInput.current?.focus(), 0);
    }
    window.addEventListener(AUTHENTICATION_REQUIRED_EVENT, requireAuthentication);
    return () => window.removeEventListener(AUTHENTICATION_REQUIRED_EVENT, requireAuthentication);
  }, []);

  async function submitPin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!pin || isSubmitting) return;
    setIsSubmitting(true);
    setLoginError(null);
    try {
      const status = await loginWithPin(pin);
      setPin("");
      setGate({ kind: "ready", status });
      if (status.required && !status.authenticated) setLoginError("That PIN was not accepted. Please try again.");
    } catch (error) {
      setPin("");
      setLoginError(messageForLoginFailure(error));
      window.setTimeout(() => pinInput.current?.focus(), 0);
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleLogout() {
    if (isLoggingOut) return;
    setIsLoggingOut(true);
    try {
      const status = await logout();
      setPin("");
      setLoginError(null);
      setGate({ kind: "ready", status });
    } catch (error) {
      setLoginError(error instanceof Error ? `Could not sign out: ${error.message}` : "Could not sign out.");
    } finally {
      setIsLoggingOut(false);
    }
  }

  if (gate.kind === "checking") {
    return <AuthFrame><p className="auth-progress" role="status">Connecting to your listening room…</p></AuthFrame>;
  }

  if (gate.kind === "unavailable") {
    return <AuthFrame>
      <p className="auth-kicker">Connection needed</p>
      <h1>Sirena is unavailable</h1>
      <p className="auth-copy">{gate.message}</p>
      <button className="auth-submit" type="button" onClick={() => void refreshStatus()}>Try again</button>
    </AuthFrame>;
  }

  if (gate.status.required && !gate.status.authenticated) {
    return <AuthFrame>
      <p className="auth-kicker">Private listening room</p>
      <h1>Enter your LAN PIN</h1>
      <p className="auth-copy">This Sirena server is protected on your home network. Your PIN is used only to sign in and is never saved in this browser.</p>
      <form className="auth-form" onSubmit={(event) => void submitPin(event)}>
        <label htmlFor="lan-pin">PIN</label>
        <input
          ref={pinInput}
          id="lan-pin"
          type="password"
          inputMode="numeric"
          autoComplete="current-password"
          value={pin}
          onChange={(event) => setPin(event.target.value)}
          disabled={isSubmitting}
          aria-describedby={loginError ? "lan-pin-error" : undefined}
          autoFocus
        />
        {loginError ? <p className="auth-error" id="lan-pin-error" role="alert">{loginError}</p> : null}
        <button className="auth-submit" type="submit" disabled={!pin || isSubmitting}>{isSubmitting ? "Signing in…" : "Unlock Sirena"}</button>
      </form>
    </AuthFrame>;
  }

  return <>{children({ onLogout: handleLogout, lanAuthenticationEnabled: gate.status.required })}</>;
}

function AuthFrame({ children }: { children: ReactNode }) {
  return <main className="auth-screen">
    <section className="auth-card" aria-label="Sirena access">
      <div className="auth-brand"><span className="brand-mark" aria-hidden="true">S</span><span>Sirena</span></div>
      {children}
    </section>
  </main>;
}
