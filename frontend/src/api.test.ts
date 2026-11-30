import { afterEach, describe, expect, it, vi } from "vitest";
import { addCollectionMember, approveTelegramPairing, configureTelegram, createCollection, createExploreQueue, createTelegramPairingCode, getAuthenticationStatus, getDailyTen, getDurability, getGenerations, getTelegramStatus, loginWithPin, logout, normalizeAuthenticationStatus, normalizeCollection, normalizeDurabilityStatus, normalizeExploreQueue, normalizePlaylist, normalizeTelegramPairingCode, normalizeTelegramStatus, normalizeTrack, reorderCollectionMembers, revokeTelegramPairing, sendTelegramDailyTen, setCollectionArchived, startTelegramWorker, stopTelegramWorker, updateCollection, updateGeneration, updateSourcePlaylistStyles, createDurabilitySnapshot } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("catalog response normalization", () => {
  it("normalizes the current playlist response without losing its original URL", () => {
    expect(normalizePlaylist({
      id: "playlist-1",
      original_name: "Imported favorites",
      original_url: "https://suno.com/playlist/1",
      local_folder: "favorites",
      asset_count: 4,
    })).toEqual({
      id: "playlist-1",
      name: "Imported favorites",
      sunoUrl: "https://suno.com/playlist/1",
      localFolder: "favorites",
      trackCount: 4,
      styles: [],
      styleAssignments: [],
      styleRevision: 0,
    });
  });

  it("normalizes the current generation response's availability and millisecond duration", () => {
    expect(normalizeTrack({
      id: "generation-1",
      title: "Night drive",
      available: true,
      duration_ms: 125_500,
      personal_rating: 4,
      seeded_types: [5],
      annotation_revision: 7,
    })).toMatchObject({
      id: "generation-1",
      availability: "online",
      durationSeconds: 125.5,
      personalRating: 4,
      seededTypes: [5],
      annotationRevision: 7,
    });

    expect(normalizeTrack({ id: "generation-2", available: false }).availability).toBe("offline");
  });

  it("uses an explicit Suno URL, otherwise derives one only from a canonical Suno UUID", () => {
    expect(normalizeTrack({
      id: "generation-1",
      suno_url: "https://suno.com/song/explicit-song",
      suno_uuid: "158cbce0-307d-44b7-a103-fc4f0a5bf61b",
    }).sunoUrl).toBe("https://suno.com/song/explicit-song");
    expect(normalizeTrack({
      id: "generation-2",
      suno_uuid: "158CBCE0-307D-44B7-A103-FC4F0A5BF61B",
    }).sunoUrl).toBe("https://suno.com/song/158cbce0-307d-44b7-a103-fc4f0a5bf61b");
    expect(normalizeTrack({ id: "generation-3", suno_uuid: "not-a-uuid" }).sunoUrl).toBeNull();
  });

  it("preserves source playlist values from the enriched generation response", () => {
    expect(normalizeTrack({
      id: "generation-1",
      source_playlist_ids: ["playlist-1"],
      source_playlists: [{ id: "playlist-2", original_name: "Second source" }],
    })).toMatchObject({
      sourcePlaylistIds: ["playlist-1", "playlist-2"],
      sourcePlaylistNames: ["Second source"],
    });
  });

  it("keeps direct, inherited, and effective styles distinct", () => {
    expect(normalizeTrack({
      id: "generation-1",
      styles: ["Synth Pop"],
      inherited_styles: [{ value: "Epic", source_playlist_id: "playlist-1", source_playlist_name: "Big songs", source: "manual", provenance: "Assigned to source." }],
      effective_styles: ["Synth Pop", "Epic"],
    })).toMatchObject({
      styles: ["Synth Pop"],
      inheritedStyles: [{ value: "Epic", sourcePlaylistId: "playlist-1", sourcePlaylistName: "Big songs", source: "manual", provenance: "Assigned to source." }],
      effectiveStyles: ["Synth Pop", "Epic"],
    });
  });
});

describe("LAN authentication API", () => {
  it("normalizes the explicit LAN requirement contract", () => {
    expect(normalizeAuthenticationStatus({ required: true, authenticated: false })).toEqual({ required: true, authenticated: false });
    expect(() => normalizeAuthenticationStatus({ authenticated: true })).toThrow("invalid authentication status");
  });

  it("uses same-origin credentials for checking, signing in, and signing out", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ required: true, authenticated: false }) })
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ required: true, authenticated: true }) })
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ required: true, authenticated: false }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(getAuthenticationStatus()).resolves.toEqual({ required: true, authenticated: false });
    await expect(loginWithPin("2468")).resolves.toEqual({ required: true, authenticated: true });
    await expect(logout()).resolves.toEqual({ required: true, authenticated: false });

    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/auth/status", { headers: { Accept: "application/json" }, credentials: "same-origin" });
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/auth/login", {
      method: "POST", headers: { Accept: "application/json", "Content-Type": "application/json" }, credentials: "same-origin", body: JSON.stringify({ pin: "2468" }),
    });
    expect(fetchMock).toHaveBeenNthCalledWith(3, "/api/auth/logout", { method: "POST", headers: { Accept: "application/json" }, credentials: "same-origin" });
  });

  it("preserves a throttled login response for the PIN screen to handle", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false,
      status: 429,
      statusText: "Too Many Requests",
      json: async () => ({ detail: "invalid credentials" }),
    }));

    await expect(loginWithPin("wrong")).rejects.toMatchObject({ name: "ApiError", status: 429 });
  });
});

describe("Telegram companion API", () => {
  const telegramStatus = {
    configured: true,
    audio_uploads: { enabled: true },
    worker: { state: "running", long_polling_ready: true, last_update_id: 41, last_poll_at: "2026-11-17T20:01:00Z", last_success_at: "2026-11-17T20:01:00Z", last_error_at: null, last_error: null, last_delivery_at: "2026-11-17T20:02:00Z" },
    pairing: {
      active_code_expires_at: null,
      pending: [{ id: "request-1", display_name: "GreySkrene", requested_at: "2026-11-17T20:00:00Z" }],
      approved_count: 1,
    },
  };

  it("normalizes public status without accepting a bot token field", () => {
    expect(normalizeTelegramStatus({ ...telegramStatus, bot_token: "never expose this" })).toEqual({
      configured: true,
      audioUploadsEnabled: true,
      worker: { state: "running", longPollingReady: true, lastUpdateId: 41, lastPollAt: "2026-11-17T20:01:00Z", lastSuccessAt: "2026-11-17T20:01:00Z", lastErrorAt: null, lastError: null, lastDeliveryAt: "2026-11-17T20:02:00Z" },
      pairing: {
        activeCodeExpiresAt: null,
        pending: [{ id: "request-1", displayName: "GreySkrene", requestedAt: "2026-11-17T20:00:00Z" }],
        approvedCount: 1,
      },
    });
    expect(() => normalizeTelegramPairingCode({ code: "123456", expires_at: "2026-11-17T20:00:00Z" })).toThrow("invalid Telegram pairing code");
  });

  it("sends the token once, clears its response boundary to status only, and uses the pairing routes", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ configured: true }) })
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => telegramStatus })
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => telegramStatus })
      .mockResolvedValueOnce({ ok: true, status: 201, statusText: "Created", json: async () => ({ code: "493012", expires_at: "2026-11-17T20:05:00Z", instructions: "Send this code to the bot." }) })
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ id: "request-1", status: "approved" }) })
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ id: "request-1", status: "revoked" }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(configureTelegram("123:bot-secret")).resolves.toMatchObject({ configured: true });
    await expect(getTelegramStatus()).resolves.toMatchObject({ worker: { longPollingReady: true } });
    await expect(createTelegramPairingCode()).resolves.toEqual({ code: "493012", expiresAt: "2026-11-17T20:05:00Z", instructions: "Send this code to the bot." });
    await approveTelegramPairing("request 1");
    await revokeTelegramPairing("request 1");

    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/telegram/config", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ bot_token: "123:bot-secret" }),
    }));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/telegram/status", { headers: { Accept: "application/json" } });
    expect(fetchMock).toHaveBeenNthCalledWith(4, "/api/telegram/pairing-code", { method: "POST", headers: { Accept: "application/json" } });
    expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/telegram/pairings/request%201/approve", { method: "POST", headers: { Accept: "application/json" } });
    expect(fetchMock).toHaveBeenNthCalledWith(6, "/api/telegram/pairings/request%201", { method: "DELETE", headers: { Accept: "application/json" } });
  });

  it("starts and stops the local worker and submits a metadata-and-link Daily 10 request", async () => {
    const worker = { state: "running", long_polling_ready: true, last_update_id: 42, last_poll_at: "2026-11-17T20:03:00Z", last_success_at: "2026-11-17T20:03:00Z", last_error_at: null, last_error: null, last_delivery_at: null };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => worker })
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ ...worker, state: "stopped", long_polling_ready: false }) })
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ date: "2026-11-17", approved_chats: 1, cards_sent: 10, listening_links_included: true, audio_uploads_enabled: true, audio_cards_sent: 9, audio_fallback_cards: 1 }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(startTelegramWorker()).resolves.toMatchObject({ state: "running", lastSuccessAt: "2026-11-17T20:03:00Z" });
    await expect(stopTelegramWorker()).resolves.toMatchObject({ state: "stopped", longPollingReady: false });
    await expect(sendTelegramDailyTen("2026-11-17")).resolves.toEqual({ date: "2026-11-17", approvedChats: 1, cardsSent: 10, listeningLinksIncluded: true, audioUploadsEnabled: true, audioCardsSent: 9, audioFallbackCards: 1 });

    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/telegram/worker/start", { method: "POST", headers: { Accept: "application/json" } });
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/telegram/worker/stop", { method: "POST", headers: { Accept: "application/json" } });
    expect(fetchMock).toHaveBeenNthCalledWith(3, "/api/telegram/daily-10/send", {
      method: "POST", headers: { Accept: "application/json", "Content-Type": "application/json" }, body: JSON.stringify({ date: "2026-11-17" }),
    });
  });
});

describe("durability API", () => {
  it("normalizes retained catalog artifact status", () => {
    expect(normalizeDurabilityStatus({
      backup_retention_count: 10,
      latest_backup: "catalog-20261017.sqlite3",
      latest_export: "catalog-20261017.json",
    })).toEqual({
      backupRetentionCount: 10,
      latestBackup: "catalog-20261017.sqlite3",
      latestExport: "catalog-20261017.json",
    });
  });

  it("reads status and creates a catalog-only snapshot", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, statusText: "OK", json: async () => ({ backup_retention_count: 10, latest_backup: "old.sqlite3", latest_export: "old.json" }) })
      .mockResolvedValueOnce({ ok: true, status: 201, statusText: "Created", json: async () => ({ backup: { filename: "new.sqlite3", created_at: "2026-10-17T12:00:00Z" }, export: { filename: "new.json", created_at: "2026-10-17T12:00:00Z" } }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(getDurability()).resolves.toMatchObject({ latestBackup: "old.sqlite3", latestExport: "old.json" });
    await expect(createDurabilitySnapshot()).resolves.toEqual({
      backup: { filename: "new.sqlite3", createdAt: "2026-10-17T12:00:00Z" },
      export: { filename: "new.json", createdAt: "2026-10-17T12:00:00Z" },
    });
    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/durability", { headers: { Accept: "application/json" } });
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/durability/snapshot", { method: "POST", headers: { Accept: "application/json" } });
  });
});

describe("Daily 10 API", () => {
  it("requests the local calendar date and normalizes the persisted batch", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      statusText: "OK",
      json: async () => ({ id: "daily-batch", mode: "balanced", size: 10, filters: { daily_date: "2026-10-28" }, status: "active", items: [] }),
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(getDailyTen("2026-10-28")).resolves.toMatchObject({ id: "daily-batch", size: 10, items: [] });
    expect(fetchMock).toHaveBeenCalledWith("/api/daily-10?date=2026-10-28", { headers: { Accept: "application/json" } });
  });
});

describe("getGenerations", () => {
  it.each([
    ["a list", [{ id: "generation-1", available: true }]],
    ["a paginated items response", { items: [{ id: "generation-1", available: true }], next_offset: 1 }],
  ])("accepts %s", async (_description, response) => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      statusText: "OK",
      json: async () => response,
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(getGenerations({ playlistId: "playlist 1", search: "night drive" })).resolves.toMatchObject({
      items: [{ id: "generation-1", availability: "online" }],
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/generations?playlist_id=playlist+1&search=night+drive",
      { headers: { Accept: "application/json" } },
    );
  });
});

describe("updateGeneration", () => {
  it("sends only the changed annotation with its expected revision and normalizes the canonical result", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      statusText: "OK",
      json: async () => ({
        id: "generation-1",
        personal_rating: 3,
        types: [1, 5],
        seeded_types: [5],
        annotation_revision: 8,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(updateGeneration("generation 1", { expectedRevision: 7, personalRating: 3, backgroundToStunner: 6, version: "v5.5" })).resolves.toMatchObject({
      id: "generation-1",
      personalRating: 3,
      types: [1, 5],
      seededTypes: [5],
      annotationRevision: 8,
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/generations/generation%201", {
      method: "PATCH",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ expected_revision: 7, personal_rating: 3, background_to_stunner: 6, suno_version: "v5.5" }),
    });
  });

  it("surfaces a conflict status without treating it as a successful save", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      statusText: "Conflict",
      json: async () => ({ detail: "annotation revision changed" }),
    }));

    await expect(updateGeneration("generation-1", { expectedRevision: 7, types: [0, 5] })).rejects.toMatchObject({
      name: "ApiError",
      status: 409,
      message: "annotation revision changed",
    });
  });
});

describe("source playlist style API", () => {
  it("sends playlist styles with their independent revision and normalizes the response", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200, statusText: "OK", json: async () => ({
        id: "playlist-1", style_revision: 3, styles: ["Epic", "Rock"],
        style_assignments: [{ id: "assignment-1", value: "Epic", source: "manual", provenance: "Assigned in Sirena." }],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(updateSourcePlaylistStyles("playlist 1", { expectedRevision: 2, styles: ["Epic", "Rock"] })).resolves.toMatchObject({
      id: "playlist-1", styleRevision: 3, styles: ["Epic", "Rock"], styleAssignments: [{ value: "Epic", source: "manual" }],
    });
    expect(fetchMock).toHaveBeenCalledWith("/api/source-playlists/playlist%201/styles", {
      method: "PATCH",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ expected_revision: 2, styles: ["Epic", "Rock"] }),
    });
  });
});

describe("logical collections API", () => {
  it("normalizes a detailed collection with its ordered catalog members", () => {
    expect(normalizeCollection({
      id: "collection-1", name: "Night drives", description: "Late listening", purpose: "Headphones",
      parent_collection_id: "parent-1", aliases: ["Nighttime"], revision: 4, member_count: 1,
      lineage: [{ id: "link-1", related_collection_id: "older-1", relation: "derived_from" }],
      members: [{ position: 0, generation: { id: "generation-1", title: "Neon", available: true } }],
    })).toMatchObject({
      id: "collection-1", parentCollectionId: "parent-1", aliases: ["Nighttime"], revision: 4,
      memberCount: 1, lineage: [{ id: "link-1", relatedCollectionId: "older-1", relation: "derived_from" }],
      members: [{ position: 0, generation: { id: "generation-1", title: "Neon", availability: "online" } }],
    });
  });

  it("sends revisions for collection edits, ordering, member references, and archiving", async () => {
    const collection = { id: "collection-1", name: "Night drives", revision: 3, member_count: 0 };
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200, statusText: "OK", json: async () => collection });
    vi.stubGlobal("fetch", fetchMock);

    await createCollection({ name: "Night drives", aliases: ["Nighttime"], generationIds: ["generation-2", "generation-1"] });
    await updateCollection("collection-1", { expectedRevision: 3, name: "New name", parentCollectionId: null });
    await addCollectionMember("collection-1", "generation-1", 4);
    await reorderCollectionMembers("collection-1", ["generation-2", "generation-1"], 5);
    await setCollectionArchived("collection-1", 6, true);

    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/collections", expect.objectContaining({
      method: "POST", body: JSON.stringify({ name: "Night drives", aliases: ["Nighttime"], generation_ids: ["generation-2", "generation-1"] }),
    }));
    expect(fetchMock).toHaveBeenNthCalledWith(2, "/api/collections/collection-1", expect.objectContaining({
      method: "PATCH", body: JSON.stringify({ expected_revision: 3, name: "New name", parent_collection_id: null }),
    }));
    expect(fetchMock).toHaveBeenNthCalledWith(3, "/api/collections/collection-1/members", expect.objectContaining({
      method: "POST", body: JSON.stringify({ generation_id: "generation-1", expected_revision: 4 }),
    }));
    expect(fetchMock).toHaveBeenNthCalledWith(4, "/api/collections/collection-1/members/order", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ generation_ids: ["generation-2", "generation-1"], expected_revision: 5 }),
    }));
    expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/collections/collection-1/archive", expect.objectContaining({
      method: "POST", body: JSON.stringify({ expected_revision: 6 }),
    }));
  });
});

describe("Explore queue API", () => {
  it("normalizes reasons and emits only supported snake-case filters", async () => {
    const payload = { seed: "replayable", size: 12, filters: { styles: ["Epic"], personal_rating_floor: 4, background_to_stunner: { min: 3, max: 7 }, types: [2], source_playlist_id: "source-1", collection_id: "collection-1" }, is_any_music: false, online_candidate_count: 8, matched_count: 1, empty_reason: null, items: [{ position: 0, match_score: 6, match_reasons: ["Style: Epic"], generation: { id: "generation-1", title: "Orbit", available: true } }] };
    expect(normalizeExploreQueue(payload)).toMatchObject({ seed: "replayable", filters: { personalRatingFloor: 4, backgroundToStunner: { min: 3, max: 7 }, sourcePlaylistId: "source-1", collectionId: "collection-1" }, items: [{ matchReasons: ["Style: Epic"], generation: { id: "generation-1", availability: "online" } }] });
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200, statusText: "OK", json: async () => payload });
    vi.stubGlobal("fetch", fetchMock);
    await createExploreQueue({ seed: "replayable", size: 12, filters: { styles: ["Epic"], personalRatingFloor: 4, backgroundToStunner: { min: 3, max: 7 }, types: [2], sourcePlaylistId: "source-1", collectionId: "collection-1" } });
    expect(fetchMock).toHaveBeenCalledWith("/api/explore/queues", expect.objectContaining({ method: "POST", body: JSON.stringify({ seed: "replayable", size: 12, filters: payload.filters }) }));
  });
});
