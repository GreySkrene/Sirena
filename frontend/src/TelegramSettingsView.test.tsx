// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TelegramSettingsView } from "./TelegramSettingsView";

const api = vi.hoisted(() => ({
  approveTelegramPairing: vi.fn(),
  configureTelegram: vi.fn(),
  createTelegramPairingCode: vi.fn(),
  getTelegramStatus: vi.fn(),
  revokeTelegramPairing: vi.fn(),
  sendTelegramDailyTen: vi.fn(),
  startTelegramWorker: vi.fn(),
  stopTelegramWorker: vi.fn(),
}));

vi.mock("./api", () => api);

const configuredStatus = {
  configured: true,
  audioUploadsEnabled: true,
  worker: { state: "running" as const, longPollingReady: true, lastUpdateId: 9, lastPollAt: "2026-11-17T20:00:00Z", lastSuccessAt: "2026-11-17T20:00:00Z", lastErrorAt: null, lastError: null, lastDeliveryAt: null },
  pairing: {
    activeCodeExpiresAt: null,
    pending: [{ id: "request-1", displayName: "GreySkrene's iPhone", requestedAt: "2026-11-17T20:00:00Z" }],
    approvedCount: 0,
  },
};

describe("Telegram settings", () => {
  beforeEach(() => {
    api.getTelegramStatus.mockReset().mockResolvedValue({ ...configuredStatus, configured: false, worker: { state: "not_configured", longPollingReady: false, lastUpdateId: null, lastPollAt: null, lastSuccessAt: null, lastErrorAt: null, lastError: null, lastDeliveryAt: null }, pairing: { ...configuredStatus.pairing, pending: [], approvedCount: 0 } });
    api.configureTelegram.mockReset().mockResolvedValue(configuredStatus);
    api.createTelegramPairingCode.mockReset().mockResolvedValue({ code: "493012", expiresAt: "2026-11-17T20:05:00Z", instructions: "Open the bot, tap Start, then send 493012." });
    api.approveTelegramPairing.mockReset().mockResolvedValue(undefined);
    api.revokeTelegramPairing.mockReset().mockResolvedValue(undefined);
    api.sendTelegramDailyTen.mockReset().mockResolvedValue({ date: "2026-11-17", approvedChats: 1, cardsSent: 10, listeningLinksIncluded: true, audioUploadsEnabled: true, audioCardsSent: 10, audioFallbackCards: 0 });
    api.startTelegramWorker.mockReset().mockResolvedValue(configuredStatus.worker);
    api.stopTelegramWorker.mockReset().mockResolvedValue({ ...configuredStatus.worker, state: "stopped", longPollingReady: false });
  });

  afterEach(() => cleanup());

  it("submits a token once and removes it from the page state after saving", async () => {
    render(<TelegramSettingsView active />);
    const token = await screen.findByLabelText("Bot token");
    expect((screen.getByRole("button", { name: "Create pairing code" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(token, { target: { value: "123:bot-secret" } });
    fireEvent.submit(token.closest("form")!);

    await waitFor(() => expect(api.configureTelegram).toHaveBeenCalledWith("123:bot-secret"));
    await waitFor(() => expect((token as HTMLInputElement).value).toBe(""));
    expect(screen.queryByDisplayValue("123:bot-secret")).toBeNull();
    expect(screen.getByText(/not shown or retained/i)).toBeTruthy();
  });

  it("shows a locally generated pairing code and lets the user approve a known phone", async () => {
    api.getTelegramStatus.mockResolvedValue(configuredStatus);
    render(<TelegramSettingsView active />);
    await screen.findByText("Connected and waiting for your message");

    fireEvent.click(screen.getByRole("button", { name: "Create pairing code" }));
    await screen.findByText("493012");
    expect(screen.getByText(/Open the bot, tap Start/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(api.approveTelegramPairing).toHaveBeenCalledWith("request-1"));
  });

  it("starts the connection, surfaces a safe worker error, and reports audio cards only after approval", async () => {
    const runningApproved = { ...configuredStatus, pairing: { ...configuredStatus.pairing, pending: [], approvedCount: 1 } };
    const stopped = { ...runningApproved, worker: { ...runningApproved.worker, state: "stopped" as const, longPollingReady: false, lastError: "Telegram could not be reached; retrying.", lastErrorAt: "2026-11-17T20:04:00Z" } };
    api.getTelegramStatus.mockResolvedValue(runningApproved);
    render(<TelegramSettingsView active />);
    await screen.findByText("Connected and waiting for your message");

    fireEvent.click(screen.getByRole("button", { name: "Send today’s 10" }));
    await waitFor(() => expect(api.sendTelegramDailyTen).toHaveBeenCalledWith(expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/)));
    await screen.findByText(/10 cards included a Telegram audio attachment/i);

    cleanup();
    api.getTelegramStatus.mockResolvedValue(stopped);
    render(<TelegramSettingsView active />);
    await screen.findByText("Local connection is stopped");
    expect(screen.getByText(/Telegram could not be reached; retrying/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Start connection" }));
    await waitFor(() => expect(api.startTelegramWorker).toHaveBeenCalledTimes(1));
  });
});
