import type {
  AnnotationHistoryEvent, Availability, DurabilityArtifact, DurabilitySnapshot, DurabilityStatus,
  Collection, CollectionLineage, CollectionMember, ExploreFilters, ExploreQueue, ExploreQueueItem, InheritedStyle, OrganizeBatch, OrganizeBatchItem, OrganizeFilters, OrganizeItemState, OrganizeMode, SourcePlaylist, SourcePlaylistStyleAssignment, Track,
} from "./types";

const API = "/api";
const AUTHENTICATION_REQUIRED_EVENT = "amadeus:authentication-required";

export interface AuthenticationStatus {
  required: boolean;
  authenticated: boolean;
}

export type TelegramWorkerState = "not_configured" | "stopped" | "starting" | "running" | "stopping" | "error";

export interface TelegramWorkerStatus {
  state: TelegramWorkerState;
  longPollingReady: boolean;
  lastUpdateId: number | null;
  lastPollAt: string | null;
  lastSuccessAt: string | null;
  lastErrorAt: string | null;
  // The server contract guarantees this is safe operator-facing text, never a
  // raw Telegram response or a bot token.
  lastError: string | null;
  lastDeliveryAt: string | null;
}

export interface TelegramPendingPairing {
  id: string;
  displayName: string | null;
  requestedAt: string | null;
}

export interface TelegramStatus {
  configured: boolean;
  audioUploadsEnabled: boolean;
  worker: TelegramWorkerStatus;
  pairing: {
    activeCodeExpiresAt: string | null;
    pending: TelegramPendingPairing[];
    approvedCount: number;
  };
}

export interface TelegramPairingCode {
  code: string;
  expiresAt: string;
  instructions: string;
}

export interface TelegramDailyDelivery {
  date: string;
  approvedChats: number;
  cardsSent: number;
  listeningLinksIncluded: boolean;
  audioUploadsEnabled: boolean;
  audioCardsSent: number;
  audioFallbackCards: number;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
  pages: number;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly detail: unknown = null) {
    super(message);
    this.name = "ApiError";
  }
}

function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function asArray(value: unknown): unknown[] {
  if (Array.isArray(value)) return value;
  const record = asRecord(value);
  return Array.isArray(record.items) ? record.items : Array.isArray(record.data) ? record.data : [];
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

const SUNO_UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function sunoSongUrl(row: Record<string, unknown>): string | null {
  const explicit = text(row.suno_url) ?? text(row.sunoUrl);
  if (explicit) return explicit;
  const uuid = text(row.suno_uuid) ?? text(row.sunoUuid);
  return uuid && SUNO_UUID_RE.test(uuid) ? `https://suno.com/song/${uuid.toLowerCase()}` : null;
}

function number(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function availability(value: unknown): Availability {
  if (value === true) return "online";
  if (value === false) return "offline";
  return value === "online" || value === "offline" || value === "missing" ? value : "unknown";
}

function numberList(value: unknown): number[] {
  return Array.isArray(value)
    ? value.map(number).filter((entry): entry is number => entry !== null)
    : [];
}

function stringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.map(text).filter((entry): entry is string => entry !== null)
    : [];
}

function uniqueStyleValues(values: string[]): string[] {
  const seen = new Set<string>();
  return values.filter((value) => {
    const key = value.trim().toLocaleLowerCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function normalizePlaylistStyleAssignment(value: unknown): SourcePlaylistStyleAssignment | null {
  const row = asRecord(value);
  const style = text(row.value) ?? text(row.style);
  if (!style) return null;
  return {
    id: String(row.id ?? ""),
    value: style,
    source: text(row.source),
    provenance: text(row.provenance),
    createdAt: text(row.created_at) ?? text(row.createdAt),
  };
}

function normalizeInheritedStyle(value: unknown): InheritedStyle | null {
  const row = asRecord(value);
  const style = text(row.value) ?? text(row.style);
  if (!style) return null;
  return {
    value: style,
    sourcePlaylistId: text(row.source_playlist_id) ?? text(row.sourcePlaylistId),
    sourcePlaylistName: text(row.source_playlist_name) ?? text(row.sourcePlaylistName),
    source: text(row.source),
    provenance: text(row.provenance),
  };
}

export function normalizePlaylist(value: unknown): SourcePlaylist {
  const row = asRecord(value);
  const id = String(row.id ?? row.playlist_id ?? "");
  const styleAssignments = (Array.isArray(row.style_assignments) ? row.style_assignments : [])
    .map(normalizePlaylistStyleAssignment)
    .filter((assignment): assignment is SourcePlaylistStyleAssignment => assignment !== null);
  return {
    id,
    name: text(row.original_name) ?? text(row.name) ?? text(row.display_name) ?? "Untitled source",
    // The catalog distinguishes assets from generations. Source playlists currently
    // expose asset_count; use it as the count until a distinct generation count is
    // supplied by the API.
    trackCount: number(row.generation_count) ?? number(row.track_count) ?? number(row.asset_count) ?? number(row.count),
    localFolder: text(row.local_folder) ?? text(row.local_folder_path) ?? text(row.folder),
    sunoUrl: text(row.original_url) ?? text(row.suno_url) ?? text(row.url),
    styles: uniqueStyleValues(stringList(row.styles).length ? stringList(row.styles) : styleAssignments.map((assignment) => assignment.value)),
    styleAssignments,
    styleRevision: number(row.style_revision) ?? number(row.styleRevision) ?? 0,
  };
}

export function normalizeTrack(value: unknown): Track {
  const row = asRecord(value);
  const sourceRows = Array.isArray(row.source_playlists) ? row.source_playlists : [];
  const playlistIds = stringList(row.source_playlist_ids ?? row.sourcePlaylistIds);
  const playlistNames = stringList(row.source_playlist_names ?? row.sourcePlaylistNames);
  const inheritedStyles = (Array.isArray(row.inherited_styles) ? row.inherited_styles : Array.isArray(row.inheritedStyles) ? row.inheritedStyles : [])
    .map(normalizeInheritedStyle)
    .filter((style): style is InheritedStyle => style !== null);
  // `styles` remains the direct generation annotation. Older server responses
  // may only have it, while the current API additionally exposes direct_styles.
  const directStyles = uniqueStyleValues(stringList(row.direct_styles ?? row.directStyles ?? row.styles));
  const effectiveStyles = uniqueStyleValues(stringList(row.effective_styles ?? row.effectiveStyles).length
    ? stringList(row.effective_styles ?? row.effectiveStyles)
    : [...directStyles, ...inheritedStyles.map((style) => style.value)]);
  for (const source of sourceRows) {
    const playlist = normalizePlaylist(source);
    if (playlist.id && !playlistIds.includes(playlist.id)) playlistIds.push(playlist.id);
    if (playlist.name && !playlistNames.includes(playlist.name)) playlistNames.push(playlist.name);
  }
  return {
    id: String(row.id ?? row.generation_id ?? ""),
    title: text(row.title) ?? text(row.display_title) ?? "Untitled generation",
    sunoUrl: sunoSongUrl(row),
    durationSeconds: number(row.duration_seconds) ?? number(row.durationSeconds) ?? number(row.duration) ?? durationMillisecondsToSeconds(row.duration_ms),
    artist: text(row.artist) ?? text(row.creator),
    availability: availability(row.availability ?? row.asset_availability ?? row.available),
    personalRating: number(row.personal_rating) ?? number(row.personalRating) ?? number(row.rating),
    types: numberList(row.types ?? row.type_values),
    seededTypes: numberList(row.seeded_types ?? row.seededTypes),
    annotationRevision: number(row.annotation_revision) ?? number(row.annotationRevision) ?? 0,
    backgroundToStunner: number(row.background_to_stunner) ?? number(row.backgroundToStunner),
    notes: text(row.notes),
    styles: directStyles,
    inheritedStyles,
    effectiveStyles,
    primaryStyle: text(row.primary_style) ?? text(row.primaryStyle),
    moods: stringList(row.moods),
    issues: stringList(row.issues),
    sourcePlaylistIds: playlistIds,
    sourcePlaylistNames: playlistNames,
    version: text(row.suno_version) ?? text(row.version),
    versionSource: text(row.version_source) ?? text(row.versionSource),
    versionConfidence: text(row.version_confidence) ?? text(row.versionConfidence),
    versionExplanation: text(row.version_explanation) ?? text(row.versionExplanation),
  };
}

function durationMillisecondsToSeconds(value: unknown): number | null {
  const milliseconds = number(value);
  return milliseconds === null ? null : milliseconds / 1_000;
}

async function responseJson(response: Response): Promise<unknown> {
  const body = await response.json().catch(() => null);
  if (response.ok) return body;
  const detail = asRecord(body).detail ?? body;
  const message = typeof detail === "string" && detail.trim() ? detail : `${response.status} ${response.statusText}`;
  if (response.status === 401 && typeof window !== "undefined") {
    window.dispatchEvent(new Event(AUTHENTICATION_REQUIRED_EVENT));
  }
  throw new ApiError(message, response.status, detail);
}

export { AUTHENTICATION_REQUIRED_EVENT };

export function normalizeAuthenticationStatus(value: unknown): AuthenticationStatus {
  const row = asRecord(value);
  if (typeof row.required !== "boolean" || typeof row.authenticated !== "boolean") {
    throw new Error("The server returned an invalid authentication status.");
  }
  return { required: row.required, authenticated: row.authenticated };
}

function telegramWorkerState(value: unknown): TelegramWorkerState {
  return value === "stopped" || value === "starting" || value === "running" || value === "stopping" || value === "error" ? value : "not_configured";
}

export function normalizeTelegramWorkerStatus(value: unknown): TelegramWorkerStatus {
  const worker = asRecord(value);
  return {
    state: telegramWorkerState(worker.state),
    longPollingReady: worker.long_polling_ready === true || worker.longPollingReady === true,
    lastUpdateId: number(worker.last_update_id) ?? number(worker.lastUpdateId),
    lastPollAt: text(worker.last_poll_at) ?? text(worker.lastPollAt),
    lastSuccessAt: text(worker.last_success_at) ?? text(worker.lastSuccessAt),
    lastErrorAt: text(worker.last_error_at) ?? text(worker.lastErrorAt),
    lastError: text(worker.last_error) ?? text(worker.lastError),
    lastDeliveryAt: text(worker.last_delivery_at) ?? text(worker.lastDeliveryAt),
  };
}

export function normalizeTelegramStatus(value: unknown): TelegramStatus {
  const row = asRecord(value);
  const audioUploads = asRecord(row.audio_uploads ?? row.audioUploads);
  const pairing = asRecord(row.pairing);
  const pending = Array.isArray(pairing.pending) ? pairing.pending.map((entry): TelegramPendingPairing => {
    const candidate = asRecord(entry);
    return {
      id: String(candidate.id ?? ""),
      displayName: text(candidate.display_name) ?? text(candidate.displayName),
      requestedAt: text(candidate.requested_at) ?? text(candidate.requestedAt),
    };
  }).filter((entry) => Boolean(entry.id)) : [];
  return {
    configured: row.configured === true,
    audioUploadsEnabled: audioUploads.enabled === true,
    worker: normalizeTelegramWorkerStatus(row.worker),
    pairing: {
      activeCodeExpiresAt: text(pairing.active_code_expires_at) ?? text(pairing.activeCodeExpiresAt),
      pending,
      approvedCount: number(pairing.approved_count) ?? number(pairing.approvedCount) ?? 0,
    },
  };
}

export function normalizeTelegramPairingCode(value: unknown): TelegramPairingCode {
  const row = asRecord(value);
  const code = text(row.code);
  const expiresAt = text(row.expires_at) ?? text(row.expiresAt);
  const instructions = text(row.instructions);
  if (!code || !expiresAt || !instructions) throw new Error("The server returned an invalid Telegram pairing code.");
  return { code, expiresAt, instructions };
}

export async function getAuthenticationStatus(): Promise<AuthenticationStatus> {
  const response = await fetch(`${API}/auth/status`, {
    headers: { Accept: "application/json" },
    credentials: "same-origin",
  });
  return normalizeAuthenticationStatus(await responseJson(response));
}

export async function loginWithPin(pin: string): Promise<AuthenticationStatus> {
  const response = await fetch(`${API}/auth/login`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({ pin }),
  });
  return normalizeAuthenticationStatus(await responseJson(response));
}

export async function logout(): Promise<AuthenticationStatus> {
  const response = await fetch(`${API}/auth/logout`, {
    method: "POST",
    headers: { Accept: "application/json" },
    credentials: "same-origin",
  });
  return normalizeAuthenticationStatus(await responseJson(response));
}

export async function getTelegramStatus(): Promise<TelegramStatus> {
  return normalizeTelegramStatus(await getJson("/telegram/status"));
}

/**
 * Sends the supplied secret to the local server once. The server response is
 * deliberately status-only; the token must never be returned or displayed.
 */
export async function configureTelegram(token: string): Promise<TelegramStatus> {
  const response = await fetch(`${API}/telegram/config`, {
    method: "PUT",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ bot_token: token }),
  });
  const configured = asRecord(await responseJson(response));
  if (configured.configured !== true) throw new Error("Telegram was not configured by the server.");
  return getTelegramStatus();
}

export async function createTelegramPairingCode(): Promise<TelegramPairingCode> {
  const response = await fetch(`${API}/telegram/pairing-code`, {
    method: "POST",
    headers: { Accept: "application/json" },
  });
  return normalizeTelegramPairingCode(await responseJson(response));
}

export async function approveTelegramPairing(id: string): Promise<void> {
  const response = await fetch(`${API}/telegram/pairings/${encodeURIComponent(id)}/approve`, {
    method: "POST",
    headers: { Accept: "application/json" },
  });
  await responseJson(response);
}

export async function revokeTelegramPairing(id: string): Promise<void> {
  const response = await fetch(`${API}/telegram/pairings/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: { Accept: "application/json" },
  });
  await responseJson(response);
}

async function telegramWorkerRequest(action: "start" | "stop"): Promise<TelegramWorkerStatus> {
  const response = await fetch(`${API}/telegram/worker/${action}`, {
    method: "POST",
    headers: { Accept: "application/json" },
  });
  return normalizeTelegramWorkerStatus(await responseJson(response));
}

export async function startTelegramWorker(): Promise<TelegramWorkerStatus> {
  return telegramWorkerRequest("start");
}

export async function stopTelegramWorker(): Promise<TelegramWorkerStatus> {
  return telegramWorkerRequest("stop");
}

export async function sendTelegramDailyTen(date: string): Promise<TelegramDailyDelivery> {
  const response = await fetch(`${API}/telegram/daily-10/send`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ date }),
  });
  const row = asRecord(await responseJson(response));
  const returnedDate = text(row.date);
  if (!returnedDate) throw new Error("The server returned an invalid Telegram delivery result.");
  return {
    date: returnedDate,
    approvedChats: number(row.approved_chats) ?? number(row.approvedChats) ?? 0,
    cardsSent: number(row.cards_sent) ?? number(row.cardsSent) ?? 0,
    listeningLinksIncluded: row.listening_links_included === true || row.listeningLinksIncluded === true || (number(row.listening_links_included) ?? number(row.listeningLinksIncluded) ?? 0) > 0,
    audioUploadsEnabled: row.audio_uploads_enabled === true || row.audioUploadsEnabled === true,
    audioCardsSent: number(row.audio_cards_sent) ?? number(row.audioCardsSent) ?? 0,
    audioFallbackCards: number(row.audio_fallback_cards) ?? number(row.audioFallbackCards) ?? 0,
  };
}

async function getJson(path: string): Promise<unknown> {
  return responseJson(await fetch(`${API}${path}`, { headers: { Accept: "application/json" } }));
}

export async function getHealth(): Promise<boolean> {
  const response = await fetch(`${API}/health`, { headers: { Accept: "application/json" } });
  return response.ok;
}

function normalizeDurabilityArtifact(value: unknown): DurabilityArtifact {
  const row = asRecord(value);
  return {
    filename: text(row.filename) ?? "",
    createdAt: text(row.created_at) ?? text(row.createdAt),
  };
}

export function normalizeDurabilityStatus(value: unknown): DurabilityStatus {
  const row = asRecord(value);
  return {
    backupRetentionCount: number(row.backup_retention_count) ?? number(row.backupRetentionCount) ?? 0,
    latestBackup: text(row.latest_backup) ?? text(row.latestBackup),
    latestExport: text(row.latest_export) ?? text(row.latestExport),
  };
}

export async function getDurability(): Promise<DurabilityStatus> {
  return normalizeDurabilityStatus(await getJson("/durability"));
}

export async function createDurabilitySnapshot(): Promise<DurabilitySnapshot> {
  const response = await fetch(`${API}/durability/snapshot`, {
    method: "POST",
    headers: { Accept: "application/json" },
  });
  const row = asRecord(await responseJson(response));
  return {
    backup: normalizeDurabilityArtifact(row.backup),
    export: normalizeDurabilityArtifact(row.export),
  };
}

function normalizePage<T>(value: unknown, normalizeItem: (item: unknown) => T, keep: (item: T) => boolean): Page<T> {
  const row = asRecord(value);
  const items = asArray(value).map(normalizeItem).filter(keep);
  return {
    items,
    total: number(row.total) ?? items.length,
    page: number(row.page) ?? 1,
    pageSize: number(row.page_size ?? row.pageSize) ?? Math.max(items.length, 1),
    pages: number(row.pages) ?? (items.length ? 1 : 0),
  };
}

export async function getSourcePlaylists(params: { page?: number; pageSize?: number; search?: string } = {}): Promise<Page<SourcePlaylist>> {
  const query = new URLSearchParams();
  if (params.page) query.set("page", String(params.page));
  if (params.pageSize) query.set("page_size", String(params.pageSize));
  if (params.search) query.set("search", params.search);
  const suffix = query.size ? `?${query.toString()}` : "";
  return normalizePage(await getJson(`/source-playlists${suffix}`), normalizePlaylist, (playlist) => Boolean(playlist.id));
}

export interface SourcePlaylistStyleUpdate {
  expectedRevision: number;
  styles: string[];
}

export async function updateSourcePlaylistStyles(id: string, update: SourcePlaylistStyleUpdate): Promise<Pick<SourcePlaylist, "id" | "styles" | "styleAssignments" | "styleRevision">> {
  const response = await fetch(`${API}/source-playlists/${encodeURIComponent(id)}/styles`, {
    method: "PATCH",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ expected_revision: update.expectedRevision, styles: update.styles }),
  });
  const normalized = normalizePlaylist(await responseJson(response));
  return {
    id: normalized.id,
    styles: normalized.styles,
    styleAssignments: normalized.styleAssignments,
    styleRevision: normalized.styleRevision,
  };
}

export async function getGenerations(params: { playlistId?: string; search?: string; page?: number; pageSize?: number; type?: number; rating?: number; availability?: string } = {}): Promise<Page<Track>> {
  const query = new URLSearchParams();
  if (params.playlistId) query.set("playlist_id", params.playlistId);
  if (params.search) query.set("search", params.search);
  if (params.page) query.set("page", String(params.page));
  if (params.pageSize) query.set("page_size", String(params.pageSize));
  if (params.type !== undefined) query.set("type", String(params.type));
  if (params.rating !== undefined) query.set("rating", String(params.rating));
  if (params.availability) query.set("availability", params.availability);
  const suffix = query.size ? `?${query.toString()}` : "";
  return normalizePage(await getJson(`/generations${suffix}`), normalizeTrack, (track) => Boolean(track.id));
}

export function normalizeExploreFilters(value: unknown): ExploreFilters | null {
  if (value === null || value === undefined) return null;
  const row = asRecord(value);
  const spectrum = asRecord(row.background_to_stunner ?? row.backgroundToStunner);
  const min = number(spectrum.min);
  const max = number(spectrum.max);
  const rating = number(row.personal_rating_floor ?? row.personalRatingFloor);
  const sourcePlaylistId = text(row.source_playlist_id ?? row.sourcePlaylistId);
  const collectionId = text(row.collection_id ?? row.collectionId);
  return {
    ...(stringList(row.styles).length ? { styles: stringList(row.styles) } : {}),
    ...(rating !== null ? { personalRatingFloor: rating } : {}),
    ...(min !== null && max !== null ? { backgroundToStunner: { min, max } } : {}),
    ...(numberList(row.types).length ? { types: numberList(row.types) } : {}),
    ...(sourcePlaylistId ? { sourcePlaylistId } : {}),
    ...(collectionId ? { collectionId } : {}),
  };
}

function serializeExploreFilters(filters: ExploreFilters | undefined): Record<string, unknown> | undefined {
  if (!filters) return undefined;
  const result: Record<string, unknown> = {};
  if (filters.styles?.length) result.styles = filters.styles;
  if (filters.personalRatingFloor !== undefined) result.personal_rating_floor = filters.personalRatingFloor;
  if (filters.backgroundToStunner) result.background_to_stunner = filters.backgroundToStunner;
  if (filters.types?.length) result.types = filters.types;
  if (filters.sourcePlaylistId) result.source_playlist_id = filters.sourcePlaylistId;
  if (filters.collectionId) result.collection_id = filters.collectionId;
  return Object.keys(result).length ? result : undefined;
}

export function normalizeExploreQueue(value: unknown): ExploreQueue {
  const row = asRecord(value);
  const items = Array.isArray(row.items) ? row.items : [];
  return {
    seed: text(row.seed) ?? "",
    size: number(row.size) ?? 20,
    filters: normalizeExploreFilters(row.filters),
    isAnyMusic: row.is_any_music === true || row.isAnyMusic === true,
    onlineCandidateCount: number(row.online_candidate_count) ?? number(row.onlineCandidateCount) ?? 0,
    matchedCount: number(row.matched_count) ?? number(row.matchedCount) ?? 0,
    emptyReason: text(row.empty_reason) ?? text(row.emptyReason),
    items: items.map((value, index): ExploreQueueItem => {
      const item = asRecord(value);
      return {
        position: number(item.position) ?? index,
        matchScore: number(item.match_score) ?? number(item.matchScore) ?? 0,
        matchReasons: stringList(item.match_reasons ?? item.matchReasons),
        generation: normalizeTrack(item.generation),
      };
    }).filter((item) => Boolean(item.generation.id)),
  };
}

export async function createExploreQueue(options: { seed: string; size: number; filters?: ExploreFilters }): Promise<ExploreQueue> {
  const body: Record<string, unknown> = { seed: options.seed, size: options.size };
  const filters = serializeExploreFilters(options.filters);
  if (filters) body.filters = filters;
  const response = await fetch(`${API}/explore/queues`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return normalizeExploreQueue(await responseJson(response));
}

export interface GenerationUpdate {
  expectedRevision: number;
  personalRating?: number | null;
  types?: number[];
  backgroundToStunner?: number | null;
  version?: string | null;
  notes?: string | null;
  styles?: string[];
  primaryStyle?: string | null;
  moods?: string[];
  issues?: string[];
}

export async function updateGeneration(id: string, update: GenerationUpdate): Promise<Track> {
  const body: Record<string, unknown> = { expected_revision: update.expectedRevision };
  if ("personalRating" in update) body.personal_rating = update.personalRating;
  if ("types" in update) body.types = update.types;
  if ("backgroundToStunner" in update) body.background_to_stunner = update.backgroundToStunner;
  if ("version" in update) body.suno_version = update.version;
  if ("notes" in update) body.notes = update.notes;
  if ("styles" in update) body.styles = update.styles;
  if ("primaryStyle" in update) body.primary_style = update.primaryStyle;
  if ("moods" in update) body.moods = update.moods;
  if ("issues" in update) body.issues = update.issues;
  const response = await fetch(`${API}/generations/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return normalizeTrack(await responseJson(response));
}

function organizeMode(value: unknown): OrganizeMode {
  return value === "discovery" || value === "cleanup" || value === "rediscovery" || value === "focused" ? value : "balanced";
}

function organizeItemState(value: unknown): OrganizeItemState {
  return value === "completed" || value === "skipped" ? value : "pending";
}

export function normalizeOrganizeFilters(value: unknown): OrganizeFilters | null {
  if (value === null || value === undefined) return null;
  const row = asRecord(value);
  const tagKind = row.tag_kind === "style" || row.tag_kind === "mood" || row.tag_kind === "issue" ? row.tag_kind : undefined;
  const hasNotes = typeof row.has_notes === "boolean" ? row.has_notes : undefined;
  return {
    ...(numberList(row.personal_ratings).length ? { personalRatings: numberList(row.personal_ratings) } : {}),
    ...(numberList(row.types).length ? { types: numberList(row.types) } : {}),
    ...(numberList(row.background_to_stunner).length ? { backgroundToStunner: numberList(row.background_to_stunner) } : {}),
    ...(tagKind ? { tagKind } : {}),
    ...(stringList(row.tags).length ? { tags: stringList(row.tags) } : {}),
    ...(hasNotes !== undefined ? { hasNotes } : {}),
  };
}

export function normalizeOrganizeBatch(value: unknown): OrganizeBatch {
  const row = asRecord(value);
  const items = Array.isArray(row.items) ? row.items : [];
  return {
    id: String(row.id ?? ""),
    mode: organizeMode(row.mode),
    size: number(row.size) ?? 10,
    filters: normalizeOrganizeFilters(row.filters),
    status: row.status === "completed" ? "completed" : "active",
    createdAt: text(row.created_at) ?? text(row.createdAt),
    completedAt: text(row.completed_at) ?? text(row.completedAt),
    items: items.map((item, index): OrganizeBatchItem => {
      const itemRow = asRecord(item);
      return {
        position: number(itemRow.position) ?? index,
        state: organizeItemState(itemRow.state),
        generation: normalizeTrack(itemRow.generation),
      };
    }).filter((item) => Boolean(item.generation.id)),
  };
}

function serializeOrganizeFilters(filters: OrganizeFilters | undefined): Record<string, unknown> | undefined {
  if (!filters) return undefined;
  const result: Record<string, unknown> = {};
  if (filters.personalRatings?.length) result.personal_ratings = filters.personalRatings;
  if (filters.types?.length) result.types = filters.types;
  if (filters.backgroundToStunner?.length) result.background_to_stunner = filters.backgroundToStunner;
  if (filters.tagKind) result.tag_kind = filters.tagKind;
  if (filters.tags?.length) result.tags = filters.tags;
  if (filters.hasNotes !== undefined) result.has_notes = filters.hasNotes;
  return Object.keys(result).length ? result : undefined;
}

export async function createOrganizeBatch(options: { mode: OrganizeMode; size: number; filters?: OrganizeFilters }): Promise<OrganizeBatch> {
  const body: Record<string, unknown> = { mode: options.mode, size: options.size };
  const filters = serializeOrganizeFilters(options.filters);
  if (filters) body.filters = filters;
  const response = await fetch(`${API}/organize/batches`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return normalizeOrganizeBatch(await responseJson(response));
}

export async function getDailyTen(date: string): Promise<OrganizeBatch> {
  return normalizeOrganizeBatch(await getJson(`/daily-10?date=${encodeURIComponent(date)}`));
}

export async function getOrganizeBatch(id: string): Promise<OrganizeBatch> {
  return normalizeOrganizeBatch(await getJson(`/organize/batches/${encodeURIComponent(id)}`));
}

export async function updateOrganizeBatchItem(batchId: string, generationId: string, state: OrganizeItemState): Promise<OrganizeBatch> {
  const response = await fetch(`${API}/organize/batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(generationId)}`, {
    method: "PATCH",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ state }),
  });
  return normalizeOrganizeBatch(await responseJson(response));
}

export async function getAnnotationHistory(id: string): Promise<AnnotationHistoryEvent[]> {
  return asArray(await getJson(`/generations/${encodeURIComponent(id)}/annotation-history`)).map((value) => {
    const row = asRecord(value);
    return {
      id: String(row.id ?? ""),
      revision: number(row.revision) ?? 0,
      before: asRecord(row.before),
      after: asRecord(row.after),
      action: row.action === "undo" ? "undo" : "edit",
      undoneRevision: number(row.undone_revision) ?? number(row.undoneRevision),
      summary: text(row.summary) ?? "Annotation updated",
      createdAt: text(row.created_at) ?? text(row.createdAt),
    };
  });
}

export async function undoLatestAnnotation(id: string, expectedRevision: number): Promise<Track> {
  const response = await fetch(`${API}/generations/${encodeURIComponent(id)}/annotation-history/undo`, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
  return normalizeTrack(await responseJson(response));
}

function collectionRelation(value: unknown): CollectionLineage["relation"] {
  return value === "merged_into" || value === "replaced_by" ? value : "derived_from";
}

export function normalizeCollection(value: unknown): Collection {
  const row = asRecord(value);
  const members = Array.isArray(row.members) ? row.members : null;
  return {
    id: String(row.id ?? ""),
    name: text(row.name) ?? "Untitled collection",
    description: text(row.description),
    purpose: text(row.purpose),
    parentCollectionId: text(row.parent_collection_id) ?? text(row.parentCollectionId),
    aliases: stringList(row.aliases),
    lineage: (Array.isArray(row.lineage) ? row.lineage : []).map((item): CollectionLineage => {
      const link = asRecord(item);
      return {
        id: String(link.id ?? ""),
        relatedCollectionId: String(link.related_collection_id ?? link.relatedCollectionId ?? ""),
        relation: collectionRelation(link.relation),
      };
    }).filter((link) => Boolean(link.relatedCollectionId)),
    archivedAt: text(row.archived_at) ?? text(row.archivedAt),
    revision: number(row.revision) ?? 0,
    memberCount: number(row.member_count) ?? number(row.memberCount) ?? (members?.length ?? 0),
    createdAt: text(row.created_at) ?? text(row.createdAt),
    updatedAt: text(row.updated_at) ?? text(row.updatedAt),
    ...(members ? {
      members: members.map((item, index): CollectionMember => {
        const member = asRecord(item);
        return { position: number(member.position) ?? index, generation: normalizeTrack(member.generation) };
      }).filter((member) => Boolean(member.generation.id)),
    } : {}),
  };
}

async function collectionRequest(path: string, method: "POST" | "PATCH" | "PUT" | "DELETE", body?: Record<string, unknown>): Promise<Collection> {
  const response = await fetch(`${API}${path}`, {
    method,
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  return normalizeCollection(await responseJson(response));
}

export async function getCollections(includeArchived = false): Promise<Collection[]> {
  return asArray(await getJson(`/collections${includeArchived ? "?include_archived=true" : ""}`))
    .map(normalizeCollection).filter((collection) => collection.id);
}

export async function getCollection(id: string): Promise<Collection> {
  return normalizeCollection(await getJson(`/collections/${encodeURIComponent(id)}`));
}

export async function createCollection(input: { name: string; description?: string | null; purpose?: string | null; parentCollectionId?: string | null; aliases?: string[]; generationIds?: string[] }): Promise<Collection> {
  return collectionRequest("/collections", "POST", {
    name: input.name,
    ...(input.description !== undefined ? { description: input.description } : {}),
    ...(input.purpose !== undefined ? { purpose: input.purpose } : {}),
    ...(input.parentCollectionId !== undefined ? { parent_collection_id: input.parentCollectionId } : {}),
    ...(input.aliases !== undefined ? { aliases: input.aliases } : {}),
    ...(input.generationIds !== undefined ? { generation_ids: input.generationIds } : {}),
  });
}

export async function updateCollection(id: string, input: { expectedRevision: number; name?: string; description?: string | null; purpose?: string | null; parentCollectionId?: string | null; aliases?: string[] }): Promise<Collection> {
  const body: Record<string, unknown> = { expected_revision: input.expectedRevision };
  if ("name" in input) body.name = input.name;
  if ("description" in input) body.description = input.description;
  if ("purpose" in input) body.purpose = input.purpose;
  if ("parentCollectionId" in input) body.parent_collection_id = input.parentCollectionId;
  if ("aliases" in input) body.aliases = input.aliases;
  return collectionRequest(`/collections/${encodeURIComponent(id)}`, "PATCH", body);
}

export async function setCollectionArchived(id: string, expectedRevision: number, archived: boolean): Promise<Collection> {
  return collectionRequest(`/collections/${encodeURIComponent(id)}/${archived ? "archive" : "unarchive"}`, "POST", { expected_revision: expectedRevision });
}

export async function addCollectionMember(id: string, generationId: string, expectedRevision: number): Promise<Collection> {
  return collectionRequest(`/collections/${encodeURIComponent(id)}/members`, "POST", { generation_id: generationId, expected_revision: expectedRevision });
}

export async function removeCollectionMember(id: string, generationId: string, expectedRevision: number): Promise<Collection> {
  return collectionRequest(`/collections/${encodeURIComponent(id)}/members/${encodeURIComponent(generationId)}`, "DELETE", { expected_revision: expectedRevision });
}

export async function reorderCollectionMembers(id: string, generationIds: string[], expectedRevision: number): Promise<Collection> {
  return collectionRequest(`/collections/${encodeURIComponent(id)}/members/order`, "PUT", { generation_ids: generationIds, expected_revision: expectedRevision });
}

export function streamUrl(id: string): string {
  return `${API}/generations/${encodeURIComponent(id)}/stream`;
}
