import { useEffect, useState, type FormEvent } from "react";
import {
  approveTelegramPairing,
  configureTelegram,
  createTelegramPairingCode,
  getTelegramStatus,
  revokeTelegramPairing,
  sendTelegramDailyTen,
  startTelegramWorker,
  stopTelegramWorker,
  type TelegramPairingCode,
  type TelegramStatus,
} from "./api";

function workerLabel(status: TelegramStatus): string {
  if (!status.configured) return "Not configured";
  if (status.worker.state === "running" && status.worker.longPollingReady) return "Connected and waiting for your message";
  if (status.worker.state === "starting") return "Starting local connection…";
  if (status.worker.state === "stopping") return "Stopping local connection…";
  if (status.worker.state === "error") return "Connection needs attention";
  return "Local connection is stopped";
}

function formatExpiry(value: string): string {
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? new Date(timestamp).toLocaleString() : value;
}

function localCalendarDate(now = new Date()): string {
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

export function TelegramSettingsView({ active }: { active: boolean }) {
  const [status, setStatus] = useState<TelegramStatus | null>(null);
  const [token, setToken] = useState("");
  const [pairingCode, setPairingCode] = useState<TelegramPairingCode | null>(null);
  const [loading, setLoading] = useState(false);
  const [actionId, setActionId] = useState<string | null>(null);
  const [workerAction, setWorkerAction] = useState<"start" | "stop" | null>(null);
  const [isSendingDailyTen, setIsSendingDailyTen] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pairingAvailable = status?.configured === true && status.worker.state === "running" && status.worker.longPollingReady;
  const canSendDailyTen = pairingAvailable && (status?.pairing.approvedCount ?? 0) > 0;

  async function refresh() {
    setError(null);
    try {
      setStatus(await getTelegramStatus());
    } catch (requestError) {
      setError(requestError instanceof Error ? `Could not read Telegram status: ${requestError.message}` : "Could not read Telegram status.");
    }
  }

  useEffect(() => {
    if (!active || status) return;
    void refresh();
  }, [active, status]);

  async function saveToken(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const submittedToken = token.trim();
    if (!submittedToken || loading) return;
    setLoading(true);
    setError(null);
    setMessage(null);
    try {
      setStatus(await configureTelegram(submittedToken));
      setMessage("Telegram is configured locally. The bot token is not shown or retained in this page.");
    } catch (requestError) {
      setError(requestError instanceof Error ? `Could not save the bot token: ${requestError.message}` : "Could not save the bot token.");
    } finally {
      // Never leave a reusable bot token in React state after a request.
      setToken("");
      setLoading(false);
    }
  }

  async function generatePairingCode() {
    if (loading) return;
    setLoading(true);
    setError(null);
    setMessage(null);
    try {
      const code = await createTelegramPairingCode();
      setPairingCode(code);
      setStatus(await getTelegramStatus());
    } catch (requestError) {
      setError(requestError instanceof Error ? `Could not create a pairing code: ${requestError.message}` : "Could not create a pairing code.");
    } finally {
      setLoading(false);
    }
  }

  async function handlePairing(id: string, action: "approve" | "revoke") {
    if (actionId) return;
    setActionId(id);
    setError(null);
    setMessage(null);
    try {
      if (action === "approve") await approveTelegramPairing(id);
      else await revokeTelegramPairing(id);
      await refresh();
      setMessage(action === "approve" ? "Telegram account approved." : "Telegram account access revoked.");
    } catch (requestError) {
      setError(requestError instanceof Error ? `Could not ${action} this Telegram account: ${requestError.message}` : `Could not ${action} this Telegram account.`);
    } finally {
      setActionId(null);
    }
  }

  async function setWorker(action: "start" | "stop") {
    if (workerAction || loading) return;
    setWorkerAction(action);
    setError(null);
    setMessage(null);
    try {
      if (action === "start") await startTelegramWorker();
      else await stopTelegramWorker();
      await refresh();
      setMessage(action === "start" ? "Telegram connection is starting. Refresh if it does not become ready shortly." : "Telegram connection stopped.");
    } catch (requestError) {
      setError(requestError instanceof Error ? `Could not ${action} the Telegram connection: ${requestError.message}` : `Could not ${action} the Telegram connection.`);
    } finally {
      setWorkerAction(null);
    }
  }

  async function sendToday() {
    if (isSendingDailyTen || !canSendDailyTen) return;
    setIsSendingDailyTen(true);
    setError(null);
    setMessage(null);
    try {
      const delivered = await sendTelegramDailyTen(localCalendarDate());
      await refresh();
      const audioDetail = delivered.audioUploadsEnabled
        ? ` ${delivered.audioCardsSent} card${delivered.audioCardsSent === 1 ? "" : "s"} included a Telegram audio attachment${delivered.audioFallbackCards ? `; ${delivered.audioFallbackCards} fell back to text` : ""}.`
        : " Audio uploads are disabled; cards used metadata and links only.";
      setMessage(`Sent ${delivered.cardsSent} Daily 10 card${delivered.cardsSent === 1 ? "" : "s"} to ${delivered.approvedChats} approved phone${delivered.approvedChats === 1 ? "" : "s"}${delivered.listeningLinksIncluded ? "; cards include Sirena listening links." : ". No Sirena listening links were available for this delivery."}${audioDetail}`);
    } catch (requestError) {
      setError(requestError instanceof Error ? `Could not send today's Daily 10: ${requestError.message}` : "Could not send today's Daily 10.");
    } finally {
      setIsSendingDailyTen(false);
    }
  }

  return <section className={`telegram-settings-view ${active ? "" : "view-hidden"}`} aria-hidden={!active}>
    <header className="telegram-settings-header">
      <div>
        <p className="eyebrow">Private phone companion</p>
        <h1>Telegram Daily 10</h1>
        <p className="muted">Pair your own Telegram account with this local Sirena server, then receive the date-stable Daily 10 as private cards. Card buttons save ratings and classifications in Sirena. When audio delivery is enabled, Sirena uploads derived MP3 listening copies to your private Telegram cloud chat; source music files are never changed.</p>
      </div>
      <button type="button" className="telegram-refresh" onClick={() => void refresh()} disabled={loading}>Refresh status</button>
    </header>

    <section className="telegram-settings-card" aria-label="Telegram connection status">
      <div className="telegram-status-heading"><span>Connection</span><strong className={status?.worker.longPollingReady ? "ready" : ""}>{status ? workerLabel(status) : "Checking local server…"}</strong></div>
      <dl className="telegram-status-list">
        <div><dt>Bot token</dt><dd>{status?.configured ? "Saved locally" : "Not configured"}</dd></div>
        <div><dt>Phone accounts</dt><dd>{status ? `${status.pairing.approvedCount} approved` : "—"}</dd></div>
        <div><dt>Listening copies</dt><dd>{status ? (status.audioUploadsEnabled ? "Telegram audio enabled" : "Text cards only") : "—"}</dd></div>
        <div><dt>Last bot update</dt><dd>{status?.worker.lastUpdateId ?? "No messages received yet"}</dd></div>
        <div><dt>Last successful poll</dt><dd>{status?.worker.lastSuccessAt ? formatExpiry(status.worker.lastSuccessAt) : "No successful poll yet"}</dd></div>
      </dl>
      <div className="telegram-worker-actions"><button type="button" className="primary-action" onClick={() => void setWorker("start")} disabled={loading || Boolean(workerAction) || !status?.configured || status?.worker.state === "running" || status?.worker.state === "starting"}>{workerAction === "start" ? "Starting…" : "Start connection"}</button><button type="button" onClick={() => void setWorker("stop")} disabled={loading || Boolean(workerAction) || status?.worker.state !== "running"}>{workerAction === "stop" ? "Stopping…" : "Stop connection"}</button></div>
      {status?.worker.lastError ? <p className="telegram-worker-error" role="alert"><strong>Latest connection error:</strong> {status.worker.lastError}{status.worker.lastErrorAt ? ` (${formatExpiry(status.worker.lastErrorAt)})` : ""}</p> : null}
    </section>

    <section className="telegram-settings-card">
      <div className="telegram-card-heading"><div><span>1</span><h2>Connect a bot</h2></div><small>One-time local setup</small></div>
      <p>Create a private bot through <strong>@BotFather</strong> in the Telegram app, then paste its token here. Sirena sends it to the local server once; it is never returned or displayed after saving.</p>
      <form className="telegram-token-form" onSubmit={(event) => void saveToken(event)}>
        <label htmlFor="telegram-bot-token">Bot token</label>
        <input id="telegram-bot-token" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="new-password" spellCheck="false" placeholder={status?.configured ? "Paste a replacement token" : "Paste the token from BotFather"} />
        <button type="submit" className="primary-action" disabled={loading || !token.trim()}>{loading ? "Saving…" : status?.configured ? "Replace local token" : "Save local token"}</button>
      </form>
    </section>

    <section className="telegram-settings-card">
      <div className="telegram-card-heading"><div><span>2</span><h2>Pair your iPhone</h2></div><small>Only you can approve access</small></div>
      <p>Install Telegram on your iPhone whenever you are ready. Once the local connection says it is waiting, create a one-time code, open your bot, tap <strong>Start</strong>, and follow the code instructions below.</p>
      <button type="button" className="primary-action" onClick={() => void generatePairingCode()} disabled={loading || !pairingAvailable}>{loading ? "Creating…" : "Create pairing code"}</button>
      {!status?.configured ? <small className="telegram-hint">Save a bot token first.</small> : null}
      {status?.configured && !pairingAvailable ? <small className="telegram-hint">Start the local connection first. A code cannot reach your phone until the status says it is connected.</small> : null}
      {pairingCode ? <div className="telegram-pairing-code" role="status"><strong>{pairingCode.code}</strong><span>Expires {formatExpiry(pairingCode.expiresAt)}</span><p>{pairingCode.instructions}</p></div> : null}
      {status?.pairing.activeCodeExpiresAt && !pairingCode ? <small className="telegram-hint">A pairing code is active until {formatExpiry(status.pairing.activeCodeExpiresAt)}.</small> : null}
    </section>

    {status?.pairing.pending.length ? <section className="telegram-settings-card" aria-label="Telegram pairing requests">
      <div className="telegram-card-heading"><div><span>3</span><h2>Approve your phone</h2></div><small>{status.pairing.pending.length} waiting</small></div>
      <p>Review each request before granting it access. Unknown accounts should be revoked.</p>
      <ul className="telegram-pairing-list">
        {status.pairing.pending.map((pairing) => <li key={pairing.id}><div><strong>{pairing.displayName ?? "Unnamed Telegram account"}</strong><small>Requested {pairing.requestedAt ? formatExpiry(pairing.requestedAt) : "just now"}</small></div><div><button type="button" className="primary-action" disabled={Boolean(actionId)} onClick={() => void handlePairing(pairing.id, "approve")}>{actionId === pairing.id ? "Working…" : "Approve"}</button><button type="button" disabled={Boolean(actionId)} onClick={() => void handlePairing(pairing.id, "revoke")}>Revoke</button></div></li>)}
      </ul>
    </section> : null}

    <section className="telegram-settings-card" aria-label="Manual Daily 10 delivery">
      <div className="telegram-card-heading"><div><span>4</span><h2>Send today’s Daily 10</h2></div><small>Manual delivery</small></div>
      <p>Send today’s existing Daily 10 to each approved phone. When audio delivery is enabled, each card includes a derived MP3 listening copy; a conversion or upload failure safely falls back to a text card.</p>
      <button type="button" className="primary-action" onClick={() => void sendToday()} disabled={isSendingDailyTen || !canSendDailyTen}>{isSendingDailyTen ? "Sending…" : "Send today’s 10"}</button>
      {!pairingAvailable ? <small className="telegram-hint">Start the connection before sending.</small> : status?.pairing.approvedCount === 0 ? <small className="telegram-hint">Approve a paired phone before sending.</small> : null}
    </section>

    {message ? <p className="telegram-message" role="status">{message}</p> : null}
    {error ? <p className="telegram-error" role="alert">{error}</p> : null}
  </section>;
}
