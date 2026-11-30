import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, createDurabilitySnapshot, getDurability, getGenerations, getHealth, getSourcePlaylists, normalizeTrack, streamUrl, updateGeneration, updateSourcePlaylistStyles, type GenerationUpdate } from "./api";
import { AuthGate } from "./AuthGate";
import { OrganizeView } from "./OrganizeView";
import { CollectionsView } from "./CollectionsView";
import { EXPLORE_STYLE_TAGS, ExploreView, STARTER_STYLES } from "./ExploreView";
import { TelegramSettingsView } from "./TelegramSettingsView";
import type { DurabilityStatus, PlayerSnapshot, RepeatMode, SourcePlaylist, Track } from "./types";

const PLAYER_STORAGE_KEY = "amadeus.player.v1";
const LIBRARY_PAGE_SIZE_KEY = "sirena.library.page-size.v1";
const WORKSPACE_VIEW_STORAGE_KEY = "sirena.workspace-view.v1";
const DEFAULT_LIBRARY_PAGE_SIZE = 100;

type WorkspaceView = "library" | "organize" | "daily" | "collections" | "explore" | "settings";

const workspaceViews: readonly WorkspaceView[] = ["library", "collections", "organize", "daily", "explore", "settings"];

export function readWorkspaceView(): WorkspaceView {
  try {
    const saved = localStorage.getItem(WORKSPACE_VIEW_STORAGE_KEY);
    return workspaceViews.includes(saved as WorkspaceView) ? saved as WorkspaceView : "library";
  } catch {
    // Browser storage can be disabled or unavailable in privacy-restricted contexts.
    return "library";
  }
}

function readLibraryPageSize(): number {
  const saved = Number(localStorage.getItem(LIBRARY_PAGE_SIZE_KEY));
  return [25, 50, 100, 200, 500].includes(saved) ? saved : DEFAULT_LIBRARY_PAGE_SIZE;
}

function PaginationControls({ page, pages, onChange, label }: { page: number; pages: number; onChange: (page: number) => void; label: string }) {
  const lastPage = Math.max(1, pages);
  return <div className="pagination-controls" role="group" aria-label={label}>
    <button type="button" onClick={() => onChange(page - 1)} disabled={page <= 1}>Previous</button>
    <span>Page {Math.min(page, lastPage)} of {lastPage}</span>
    <button type="button" onClick={() => onChange(page + 1)} disabled={page >= lastPage}>Next</button>
  </div>;
}

const emptySnapshot: PlayerSnapshot = {
  queue: [],
  currentIndex: -1,
  position: 0,
  volume: 0.82,
  repeat: "off",
  shuffle: false,
  history: [],
};

function restoredTracks(value: unknown): Track[] {
  if (!Array.isArray(value)) return [];
  return uniqueTracks(value.map(normalizeTrack).filter((track) => Boolean(track.id)));
}

export function refreshKnownTracks(existing: Track[], catalogTracks: Track[]): Track[] {
  const catalogById = new Map(catalogTracks.map((track) => [track.id, track]));
  return existing.map((track) => catalogById.get(track.id) ?? track);
}

export function readSnapshot(): PlayerSnapshot {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(PLAYER_STORAGE_KEY) ?? "null");
    if (parsed === null || typeof parsed !== "object") return emptySnapshot;
    const saved = parsed as Partial<PlayerSnapshot>;
    const queue = restoredTracks(saved.queue);
    const history = restoredTracks(saved.history).slice(0, 30);
    const requestedIndex = saved.currentIndex;
    const currentIndex = typeof requestedIndex === "number" && Number.isInteger(requestedIndex) && requestedIndex >= 0 && requestedIndex < queue.length
      ? requestedIndex
      : -1;
    const requestedVolume = saved.volume;
    const volume = typeof requestedVolume === "number" && Number.isFinite(requestedVolume)
      ? Math.min(1, Math.max(0, requestedVolume))
      : emptySnapshot.volume;
    const position = clampPlaybackPosition(saved.position, currentIndex >= 0 ? queue[currentIndex].durationSeconds : null);
    return {
      queue,
      currentIndex,
      position,
      volume,
      repeat: saved.repeat === "all" || saved.repeat === "one" ? saved.repeat : "off",
      shuffle: saved.shuffle === true,
      history,
    };
  } catch {
    return emptySnapshot;
  }
}

export function clampPlaybackPosition(value: unknown, duration: number | null): number {
  const requested = typeof value === "number" && Number.isFinite(value) ? Math.max(0, value) : 0;
  if (duration === null || !Number.isFinite(duration) || duration <= 0) return requested;
  // Seeking precisely to the duration can fire ended immediately after restoring.
  return Math.min(requested, Math.max(0, duration - 0.1));
}

function formatDuration(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds)) return "—";
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

function stars(rating: number | null): string {
  return rating && rating > 0 ? "★".repeat(Math.min(5, Math.round(rating))) : "—";
}

function splitStyleValues(value: string): string[] {
  const seen = new Set<string>();
  return value.split(",").map((style) => style.trim()).filter((style) => {
    const key = style.toLocaleLowerCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export const WHEEL_STYLE_QUICK_ADDS = STARTER_STYLES.map((category) => ({
  category,
  // The first alias is the short, canonical tag saved by the quick-add control.
  // The wheel still treats every alias in the category as a match.
  style: EXPLORE_STYLE_TAGS[category][0],
  aliases: EXPLORE_STYLE_TAGS[category],
}));

export function appendStyleValue(values: string[], style: string): string[] {
  return splitStyleValues([...values, style].join(", "));
}

function WheelStyleSelect({
  styles,
  disabled = false,
  onAdd,
  elementRef,
  label,
}: {
  styles: string[];
  disabled?: boolean;
  onAdd: (style: string) => void;
  elementRef?: (element: HTMLDivElement | null) => void;
  label: string;
}) {
  const presentStyles = new Set(styles.map((style) => style.toLocaleLowerCase()));
  const title = `Add the canonical style used by an Explore wheel category. Inclusive matches: ${WHEEL_STYLE_QUICK_ADDS.map(({ category, aliases }) => `${category}: ${aliases.join(", ")}`).join(" · ")}.`;
  return <div className="wheel-style-select" ref={elementRef}>
    <label className="sr-only">{label}</label>
    <select
      aria-label={label}
      defaultValue=""
      disabled={disabled}
      title={title}
      onChange={(event) => {
        const style = event.currentTarget.value;
        if (!style) return;
        // Keep the prompt selected, so a category can be chosen again after a later edit.
        event.currentTarget.value = "";
        onAdd(style);
      }}
    >
      <option value="">Wheel style…</option>
      {WHEEL_STYLE_QUICK_ADDS.map(({ category, style, aliases }) => (
        <option
          key={category}
          value={style}
          disabled={presentStyles.has(style.toLocaleLowerCase())}
          title={`${category} also matches: ${aliases.join(", ")}.`}
        >{category}</option>
      ))}
    </select>
  </div>;
}

function isEditableTarget(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null;
  return Boolean(element?.closest("button, input, textarea, select, [contenteditable='true']"));
}

function uniqueTracks(tracks: Track[]): Track[] {
  const ids = new Set<string>();
  return tracks.filter((track) => !ids.has(track.id) && Boolean(ids.add(track.id)));
}

export function distinctTrackCount(tracks: Track[]): number {
  return uniqueTracks(tracks).length;
}

export function findPlayableQueueIndex(
  queue: Track[],
  currentIndex: number,
  direction: -1 | 1,
  repeat: RepeatMode,
  shuffle: boolean,
  random: () => number = Math.random,
): number {
  if (!queue.some((track) => track.availability === "online")) return -1;

  if (shuffle && queue.length > 1) {
    const alternatives = queue
      .map((track, index) => ({ track, index }))
      .filter(({ track, index }) => track.availability === "online" && index !== currentIndex);
    if (alternatives.length) return alternatives[Math.min(alternatives.length - 1, Math.floor(random() * alternatives.length))].index;
    return repeat === "all" && queue[currentIndex]?.availability === "online" ? currentIndex : -1;
  }

  const start = currentIndex >= 0 && currentIndex < queue.length ? currentIndex : direction > 0 ? -1 : queue.length;
  for (let offset = 1; offset <= queue.length; offset += 1) {
    let candidate = start + direction * offset;
    if (candidate < 0 || candidate >= queue.length) {
      if (repeat !== "all") return -1;
      candidate = ((candidate % queue.length) + queue.length) % queue.length;
    }
    if (queue[candidate]?.availability === "online") return candidate;
  }
  return -1;
}

export function App() {
  return <AuthGate>{({ onLogout, lanAuthenticationEnabled }) => <MusicListenerApp onLogout={onLogout} lanAuthenticationEnabled={lanAuthenticationEnabled} />}</AuthGate>;
}

function MusicListenerApp({ onLogout, lanAuthenticationEnabled }: { onLogout: () => Promise<void>; lanAuthenticationEnabled: boolean }) {
  const restored = useMemo(readSnapshot, []);
  const audioRef = useRef<HTMLAudioElement>(null);
  const pendingPositionRef = useRef(restored.position);
  const loadedTrackIdRef = useRef<string | null>(null);
  const shouldAutoplayRef = useRef(false);
  const [playlists, setPlaylists] = useState<SourcePlaylist[]>([]);
  const [playlistTotal, setPlaylistTotal] = useState(0);
  const [playlistPages, setPlaylistPages] = useState(0);
  const [playlistPage, setPlaylistPage] = useState(1);
  const [tracks, setTracks] = useState<Track[]>([]);
  const [trackTotal, setTrackTotal] = useState(0);
  const [trackPages, setTrackPages] = useState(0);
  const [trackPage, setTrackPage] = useState(1);
  const [libraryPageSize, setLibraryPageSize] = useState(readLibraryPageSize);
  const [allGenerationCount, setAllGenerationCount] = useState<number | null>(null);
  const [selectedPlaylistId, setSelectedPlaylistId] = useState<string | undefined>();
  const [selectedPlaylistRecord, setSelectedPlaylistRecord] = useState<SourcePlaylist | undefined>();
  const [playlistSearch, setPlaylistSearch] = useState("");
  const [search, setSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState("all");
  const [ratingFilter, setRatingFilter] = useState("all");
  const [availabilityFilter, setAvailabilityFilter] = useState("all");
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [isHealthy, setIsHealthy] = useState<boolean | null>(null);
  const [durability, setDurability] = useState<DurabilityStatus | null>(null);
  const [durabilityError, setDurabilityError] = useState<string | null>(null);
  const [isCreatingSnapshot, setIsCreatingSnapshot] = useState(false);
  const [snapshotMessage, setSnapshotMessage] = useState<string | null>(null);
  const [queue, setQueue] = useState<Track[]>(restored.queue);
  const [currentIndex, setCurrentIndex] = useState(restored.currentIndex);
  const [volume, setVolume] = useState(restored.volume);
  const [repeat, setRepeat] = useState<RepeatMode>(restored.repeat);
  const [shuffle, setShuffle] = useState(restored.shuffle);
  const [history, setHistory] = useState<Track[]>(restored.history);
  const [isPlaying, setIsPlaying] = useState(false);
  const [position, setPosition] = useState(restored.position);
  const [duration, setDuration] = useState<number | null>(null);
  const [playbackError, setPlaybackError] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [activeView, setActiveView] = useState<WorkspaceView>(readWorkspaceView);
  const savingAnnotationIds = useRef(new Set<string>());
  const savingPlaylistStyleIds = useRef(new Set<string>());
  const libraryRowRefs = useRef(new Map<string, HTMLTableRowElement>());
  const styleInputRefs = useRef(new Map<string, HTMLInputElement>());
  const styleQuickAddRefs = useRef(new Map<string, HTMLDivElement>());
  const playlistStyleQuickAddRef = useRef<HTMLDivElement>(null);
  const [annotationStatus, setAnnotationStatus] = useState<Record<string, "saving" | "saved" | "conflict" | "error">>({});
  const [playlistStylesDraft, setPlaylistStylesDraft] = useState("");
  const [playlistStyleStatus, setPlaylistStyleStatus] = useState<"saving" | "saved" | "conflict" | "error" | null>(null);

  const currentTrack = currentIndex >= 0 ? queue[currentIndex] : undefined;
  const selectedPlaylist = playlists.find((playlist) => playlist.id === selectedPlaylistId) ?? selectedPlaylistRecord;
  const displayedAllGenerationCount = allGenerationCount ?? (!selectedPlaylistId ? distinctTrackCount(tracks) : null);

  useEffect(() => {
    try {
      localStorage.setItem(WORKSPACE_VIEW_STORAGE_KEY, activeView);
    } catch {
      // Keeping the in-memory view is still useful when browser storage is unavailable.
    }
  }, [activeView]);

  useEffect(() => {
    void getHealth().then(setIsHealthy).catch(() => setIsHealthy(false));
  }, []);

  useEffect(() => {
    let cancelled = false;
    getDurability()
      .then((status) => { if (!cancelled) setDurability(status); })
      .catch(() => { if (!cancelled) setDurabilityError("Data-safety status is unavailable."); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const deferred = window.setTimeout(() => {
      getSourcePlaylists({ page: playlistPage, pageSize: libraryPageSize, search: playlistSearch.trim() || undefined })
        .then((result) => {
          if (cancelled) return;
          setPlaylists(result.items);
          setPlaylistTotal(result.total);
          setPlaylistPages(result.pages);
        })
        .catch(() => { if (!cancelled) setLoadError("Sirena could not load source playlists."); });
    }, playlistSearch ? 180 : 0);
    return () => { cancelled = true; window.clearTimeout(deferred); };
  }, [playlistPage, playlistSearch, libraryPageSize]);

  useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    setLoadError(null);
    const deferred = window.setTimeout(() => {
      getGenerations({
        playlistId: selectedPlaylistId,
        search: search.trim() || undefined,
        page: trackPage,
        pageSize: libraryPageSize,
        type: typeFilter === "all" ? undefined : Number(typeFilter),
        rating: ratingFilter === "all" ? undefined : Number(ratingFilter),
        availability: availabilityFilter === "all" ? undefined : availabilityFilter,
      })
        .then((result) => {
          if (cancelled) return;
          setTracks(result.items);
          setTrackTotal(result.total);
          setTrackPages(result.pages);
          // Restored player snapshots may predate newly added catalog fields.
          // Refresh matching queue/history records without disrupting their order.
          setQueue((existing) => refreshKnownTracks(existing, result.items));
          setHistory((existing) => refreshKnownTracks(existing, result.items));
          if (!selectedPlaylistId && !search.trim() && typeFilter === "all" && ratingFilter === "all" && availabilityFilter === "all") setAllGenerationCount(result.total);
        })
        .catch(() => { if (!cancelled) setLoadError("Sirena could not load tracks. Check that the local server is running."); })
        .finally(() => { if (!cancelled) setIsLoading(false); });
    }, search ? 180 : 0);
    return () => { cancelled = true; window.clearTimeout(deferred); };
  }, [selectedPlaylistId, search, typeFilter, ratingFilter, availabilityFilter, trackPage, libraryPageSize]);

  useEffect(() => {
    setPlaylistStylesDraft(selectedPlaylist?.styles.join(", ") ?? "");
    setPlaylistStyleStatus(null);
  }, [selectedPlaylist?.id, selectedPlaylist?.styleRevision]);

  useEffect(() => {
    localStorage.setItem(PLAYER_STORAGE_KEY, JSON.stringify({ queue, currentIndex, position, volume, repeat, shuffle, history }));
  }, [queue, currentIndex, position, volume, repeat, shuffle, history]);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio || !currentTrack) return;
    const isNewTrack = loadedTrackIdRef.current !== currentTrack.id;
    if (isNewTrack) {
      const isInitialRestoredTrack = loadedTrackIdRef.current === null && restored.queue[restored.currentIndex]?.id === currentTrack.id;
      const nextPosition = clampPlaybackPosition(isInitialRestoredTrack ? restored.position : 0, currentTrack.durationSeconds);
      loadedTrackIdRef.current = currentTrack.id;
      pendingPositionRef.current = nextPosition;
      setPosition(nextPosition);
    }
    audio.src = streamUrl(currentTrack.id);
    audio.load();
    setDuration(currentTrack.durationSeconds);
    setPlaybackError(null);
    setHistory((previous) => [currentTrack, ...previous.filter((track) => track.id !== currentTrack.id)].slice(0, 30));
    const shouldAutoplay = shouldAutoplayRef.current || isPlaying;
    shouldAutoplayRef.current = false;
    if (shouldAutoplay && currentTrack.availability === "online") {
      void audio.play().catch(() => {
        setIsPlaying(false);
        setPlaybackError("Playback could not start.");
      });
    }
  }, [currentTrack?.id]); // Stream changes only when the selected generation changes.

  useEffect(() => {
    const audio = audioRef.current;
    if (audio) audio.volume = volume;
  }, [volume]);

  const filteredTracks = tracks;

  const currentTrackIsVisible = Boolean(currentTrack && filteredTracks.some((track) => track.id === currentTrack.id));

  useEffect(() => {
    if (activeView !== "library" || !currentTrack?.id || !currentTrackIsVisible) return;
    const frame = window.requestAnimationFrame(() => {
      // Center the active row instead of merely making it visible. The latter can
      // leave it concealed by the fixed player at the bottom of the viewport.
      const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
      libraryRowRefs.current.get(currentTrack.id)?.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "center", inline: "nearest" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [activeView, currentTrack?.id, currentTrackIsVisible]);

  const visiblePlaylists = playlists;

  function changeLibraryPageSize(value: number) {
    setLibraryPageSize(value);
    setPlaylistPage(1);
    setTrackPage(1);
    localStorage.setItem(LIBRARY_PAGE_SIZE_KEY, String(value));
  }

  function choosePlaylist(playlist?: SourcePlaylist) {
    setSelectedPlaylistId(playlist?.id);
    setSelectedPlaylistRecord(playlist);
    setTrackPage(1);
  }

  function replaceTrack(track: Track) {
    const replace = (items: Track[]) => items.map((item) => item.id === track.id ? track : item);
    setTracks(replace);
    setQueue(replace);
    setHistory(replace);
  }

  async function saveAnnotation(track: Track, update: Omit<GenerationUpdate, "expectedRevision">) {
    if (savingAnnotationIds.current.has(track.id)) return;
    savingAnnotationIds.current.add(track.id);
    setAnnotationStatus((previous) => ({ ...previous, [track.id]: "saving" }));
    try {
      replaceTrack(await updateGeneration(track.id, { ...update, expectedRevision: track.annotationRevision }));
      setAnnotationStatus((previous) => ({ ...previous, [track.id]: "saved" }));
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setAnnotationStatus((previous) => ({ ...previous, [track.id]: "conflict" }));
        setLoadError("Another annotation edit was saved first. The current list has been refreshed.");
        try {
          setTracks((await getGenerations({ playlistId: selectedPlaylistId, search: search.trim() || undefined, page: trackPage, pageSize: libraryPageSize })).items);
        } catch {
          setLoadError("Another annotation edit was saved first, but the current list could not be refreshed.");
        }
      } else {
        setAnnotationStatus((previous) => ({ ...previous, [track.id]: "error" }));
        setLoadError(error instanceof Error ? `Could not save annotation: ${error.message}` : "Could not save annotation.");
      }
    } finally {
      savingAnnotationIds.current.delete(track.id);
    }
  }

  async function savePlaylistStyles(draft = playlistStylesDraft) {
    if (!selectedPlaylist || savingPlaylistStyleIds.current.has(selectedPlaylist.id)) return;
    const styles = splitStyleValues(draft);
    if (styles.join("\u0000").toLocaleLowerCase() === selectedPlaylist.styles.join("\u0000").toLocaleLowerCase()) return;
    savingPlaylistStyleIds.current.add(selectedPlaylist.id);
    setPlaylistStyleStatus("saving");
    try {
      const updated = await updateSourcePlaylistStyles(selectedPlaylist.id, {
        expectedRevision: selectedPlaylist.styleRevision,
        styles,
      });
      setPlaylists((existing) => existing.map((playlist) => playlist.id === updated.id ? { ...playlist, ...updated } : playlist));
      setPlaylistStylesDraft(updated.styles.join(", "));
      setPlaylistStyleStatus("saved");
      // Rows may display inherited values from this playlist, so refresh them too.
      try {
        setTracks((await getGenerations({ playlistId: selectedPlaylistId, search: search.trim() || undefined, page: trackPage, pageSize: libraryPageSize })).items);
      } catch {
        setLoadError("Playlist styles were saved, but the library rows could not be refreshed yet.");
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setPlaylistStyleStatus("conflict");
        setLoadError("Another playlist-style edit was saved first. The source playlist list has been refreshed.");
        try {
          setPlaylists((await getSourcePlaylists({ page: playlistPage, pageSize: libraryPageSize, search: playlistSearch.trim() || undefined })).items);
          setTracks((await getGenerations({ playlistId: selectedPlaylistId, search: search.trim() || undefined, page: trackPage, pageSize: libraryPageSize })).items);
        } catch {
          setLoadError("Another playlist-style edit was saved first, but the catalog could not be refreshed.");
        }
      } else {
        setPlaylistStyleStatus("error");
        setLoadError(error instanceof Error ? `Could not save playlist styles: ${error.message}` : "Could not save playlist styles.");
      }
    } finally {
      savingPlaylistStyleIds.current.delete(selectedPlaylist.id);
    }
  }

  function addWheelStyleToTrack(track: Track, style: string) {
    const input = styleInputRefs.current.get(track.id);
    const styles = appendStyleValue(splitStyleValues(input?.value ?? track.styles.join(", ")), style);
    if (styles.join("\u0000").toLocaleLowerCase() === track.styles.join("\u0000").toLocaleLowerCase()) return;
    if (input) input.value = styles.join(", ");
    void saveAnnotation(track, { styles });
  }

  function addWheelStyleToPlaylist(style: string) {
    const styles = appendStyleValue(splitStyleValues(playlistStylesDraft), style);
    const draft = styles.join(", ");
    if (draft.toLocaleLowerCase() === playlistStylesDraft.toLocaleLowerCase()) return;
    setPlaylistStylesDraft(draft);
    setPlaylistStyleStatus(null);
    void savePlaylistStyles(draft);
  }

  async function createSnapshot() {
    if (isCreatingSnapshot) return;
    setIsCreatingSnapshot(true);
    setDurabilityError(null);
    setSnapshotMessage(null);
    try {
      const snapshot = await createDurabilitySnapshot();
      setDurability((previous) => ({
        backupRetentionCount: previous?.backupRetentionCount ?? 0,
        latestBackup: snapshot.backup.filename || previous?.latestBackup || null,
        latestExport: snapshot.export.filename || previous?.latestExport || null,
      }));
      setSnapshotMessage("Fresh catalog backup and JSON export created locally.");
    } catch (error) {
      setDurabilityError(error instanceof Error ? `Could not create a snapshot: ${error.message}` : "Could not create a snapshot.");
    } finally {
      setIsCreatingSnapshot(false);
    }
  }

  function chooseTrack(track: Track, nextQueue = filteredTracks) {
    const candidates = uniqueTracks(nextQueue);
    const index = candidates.findIndex((candidate) => candidate.id === track.id);
    const isCurrentTrack = currentTrack?.id === track.id;
    setQueue(candidates);
    setCurrentIndex(index >= 0 ? index : 0);
    if (track.availability !== "online") {
      setIsPlaying(false);
      setPlaybackError("This generation is offline or its source file is missing.");
      return;
    }

    setPlaybackError(null);
    setIsPlaying(true);
    // Selecting an already loaded, paused generation does not change the effect
    // dependency below, so it needs an explicit play attempt.
    if (isCurrentTrack && audioRef.current) {
      void audioRef.current.play().catch(() => {
        setIsPlaying(false);
        setPlaybackError("Playback could not start.");
      });
    }
  }

  function moveQueue(direction: -1 | 1, continuePlayback = false) {
    if (!queue.length) return;
    if (direction < 0 && audioRef.current && audioRef.current.currentTime > 3) {
      audioRef.current.currentTime = 0;
      setPosition(0);
      return;
    }
    const next = findPlayableQueueIndex(queue, currentIndex, direction, repeat, shuffle);
    if (next < 0) {
      if (continuePlayback) setIsPlaying(false);
      return;
    }
    if (continuePlayback) shouldAutoplayRef.current = true;
    setCurrentIndex(next);
  }

  function togglePlayback() {
    const audio = audioRef.current;
    if (!audio) return;
    if (!currentTrack) {
      const firstOnline = filteredTracks.find((track) => track.availability === "online");
      if (firstOnline) chooseTrack(firstOnline);
      return;
    }
    if (currentTrack.availability !== "online") {
      setPlaybackError("This generation is offline or its source file is missing.");
      return;
    }
    if (audio.paused) {
      setPlaybackError(null);
      void audio.play().then(() => setIsPlaying(true)).catch(() => {
        setIsPlaying(false);
        setPlaybackError("Playback could not start.");
      });
    } else {
      audio.pause();
      setIsPlaying(false);
    }
  }

  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if (event.defaultPrevented || isEditableTarget(event.target)) return;
      if (event.code === "Space") { event.preventDefault(); togglePlayback(); }
      if (event.code === "ArrowRight") { event.preventDefault(); moveQueue(1); }
      if (event.code === "ArrowLeft") { event.preventDefault(); moveQueue(-1); }
    }
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  });

  return (
    <main className="app-shell">
      <audio
        ref={audioRef}
        onTimeUpdate={(event) => setPosition(event.currentTarget.currentTime)}
        onLoadedMetadata={(event) => {
          const mediaDuration = Number.isFinite(event.currentTarget.duration) ? event.currentTarget.duration : currentTrack?.durationSeconds ?? null;
          const nextPosition = clampPlaybackPosition(pendingPositionRef.current, mediaDuration);
          event.currentTarget.currentTime = nextPosition;
          setDuration(mediaDuration);
          setPosition(nextPosition);
        }}
        onPlay={() => setIsPlaying(true)}
        onPause={() => setIsPlaying(false)}
        onError={() => { setIsPlaying(false); setPlaybackError("The audio file is unavailable or could not be streamed."); }}
        onEnded={() => {
          if (repeat === "one" && audioRef.current) { audioRef.current.currentTime = 0; void audioRef.current.play(); }
          else moveQueue(1, true);
        }}
      />
      <aside className="sidebar" aria-label="Source playlists">
        <div className="brand"><span className="brand-mark" aria-hidden="true">S</span><div><strong>Sirena</strong><small>local listening room</small></div></div>
        <label className="field-label" htmlFor="playlist-search">Source playlists</label>
        <input id="playlist-search" className="search-input" value={playlistSearch} onChange={(event) => { setPlaylistSearch(event.target.value); setPlaylistPage(1); }} placeholder="Find a source…" />
        <button className={`playlist-button ${!selectedPlaylistId ? "selected" : ""}`} onClick={() => choosePlaylist()}><span>All imported music</span><span>{displayedAllGenerationCount || ""}</span></button>
        <nav className="playlist-list">
          {visiblePlaylists.map((playlist) => <button key={playlist.id} className={`playlist-button ${playlist.id === selectedPlaylistId ? "selected" : ""}`} onClick={() => choosePlaylist(playlist)} title={`${playlist.localFolder ?? playlist.name}${playlist.styles.length ? ` · Styles: ${playlist.styles.join(", ")}` : ""}`}>
            <span><em>Source</em>{playlist.name}{playlist.styles.length ? <small className="playlist-style-summary">{playlist.styles.join(", ")}</small> : null}</span><span>{playlist.trackCount ?? ""}</span>
          </button>)}
          {!visiblePlaylists.length && <p className="muted small-copy">No imported source playlists found.</p>}
        </nav>
        <div className="sidebar-pagination"><small>{playlistTotal} playlist{playlistTotal === 1 ? "" : "s"}</small><PaginationControls page={playlistPage} pages={playlistPages} onChange={setPlaylistPage} label="Source playlist pages" /></div>
        <section className="data-safety" aria-label="Data safety">
          <div className="data-safety-heading"><span>Data safety</span>{durability && durability.backupRetentionCount > 0 ? <small>Keeps {durability.backupRetentionCount} copies</small> : null}</div>
          <p>Automatic database backup + JSON export. No audio files are copied.</p>
          {durability?.latestBackup || durability?.latestExport ? <dl>
            {durability.latestBackup ? <><dt>Backup</dt><dd title={durability.latestBackup}>{durability.latestBackup}</dd></> : null}
            {durability.latestExport ? <><dt>JSON</dt><dd title={durability.latestExport}>{durability.latestExport}</dd></> : null}
          </dl> : <small className="muted">Waiting for the first local snapshot.</small>}
          <button type="button" className="snapshot-button" onClick={() => void createSnapshot()} disabled={isCreatingSnapshot}>{isCreatingSnapshot ? "Creating snapshot…" : "Create snapshot now"}</button>
          {snapshotMessage ? <small className="snapshot-message" role="status">{snapshotMessage}</small> : null}
          {durabilityError ? <small className="snapshot-error" role="alert">{durabilityError}</small> : null}
        </section>
        <div className="sidebar-footer"><span className={`status-dot ${isHealthy ? "online" : isHealthy === false ? "offline" : "checking"}`} /> {isHealthy ? "Local server connected" : isHealthy === false ? "Local server unavailable" : "Checking server…"}{lanAuthenticationEnabled ? <button className="lan-logout" type="button" onClick={() => void onLogout()}>Sign out</button> : null}</div>
      </aside>

      <section className={`library ${activeView === "library" ? "" : "view-hidden"}`} aria-hidden={activeView !== "library"}>
        <header className="library-header">
          <div><p className="eyebrow">{selectedPlaylist ? "Immutable source playlist" : "Library"}</p><h1>{selectedPlaylist?.name ?? "All imported music"}</h1><p className="muted">{selectedPlaylist?.localFolder ?? "Browse each generation without changing the files beneath it."}</p>{selectedPlaylist ? <div className="playlist-style-editor"><label htmlFor="playlist-default-styles">Default styles <small>inherited by its songs</small></label><input id="playlist-default-styles" value={playlistStylesDraft} onChange={(event) => { setPlaylistStylesDraft(event.target.value); setPlaylistStyleStatus(null); }} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void savePlaylistStyles(); } }} onBlur={(event) => { if (!playlistStyleQuickAddRef.current?.contains(event.relatedTarget as Node | null)) void savePlaylistStyles(); }} placeholder="e.g. Epic, Rock" disabled={playlistStyleStatus === "saving"} /><WheelStyleSelect styles={splitStyleValues(playlistStylesDraft)} disabled={playlistStyleStatus === "saving"} onAdd={addWheelStyleToPlaylist} elementRef={(element) => { playlistStyleQuickAddRef.current = element; }} label={`Add an Explore wheel style to ${selectedPlaylist.name}`} /><span className={`playlist-style-status ${playlistStyleStatus ?? ""}`} role="status">{playlistStyleStatus === "saving" ? "Saving…" : playlistStyleStatus === "saved" ? "Saved" : playlistStyleStatus === "conflict" ? "Conflict — refreshed" : playlistStyleStatus === "error" ? "Couldn’t save" : ""}</span></div> : null}</div>
          <div className="keyboard-hint" aria-label="Keyboard shortcuts">Space play/pause · ← → queue</div>
        </header>
        <section className="controls" aria-label="Library filters">
          <input className="search-input track-search" value={search} onChange={(event) => { setSearch(event.target.value); setTrackPage(1); }} placeholder="Search titles, source playlists, IDs…" aria-label="Search tracks" />
          <label>Type<select value={typeFilter} onChange={(event) => { setTypeFilter(event.target.value); setTrackPage(1); }}><option value="all">All Types</option>{[0, 1, 2, 3, 4, 5].map((type) => <option key={type} value={type}>Type {type}</option>)}</select></label>
          <label>Stars<select value={ratingFilter} onChange={(event) => { setRatingFilter(event.target.value); setTrackPage(1); }}><option value="all">All ratings</option>{[1, 2, 3, 4, 5].map((rating) => <option key={rating} value={rating}>{rating} star{rating > 1 ? "s" : ""}</option>)}</select></label>
          <label>Availability<select value={availabilityFilter} onChange={(event) => { setAvailabilityFilter(event.target.value); setTrackPage(1); }}><option value="all">All files</option><option value="online">Available</option><option value="offline">Offline</option></select></label>
        </section>
        <div className="result-bar"><span>{isLoading ? "Loading…" : `Showing ${filteredTracks.length} of ${trackTotal} generation${trackTotal === 1 ? "" : "s"}`}</span><label className="page-size-setting">Rows per page<select aria-label="Library rows per page" value={libraryPageSize} onChange={(event) => changeLibraryPageSize(Number(event.target.value))}>{[25, 50, 100, 200, 500].map((size) => <option key={size} value={size}>{size}</option>)}</select></label><PaginationControls page={trackPage} pages={trackPages} onChange={setTrackPage} label="Library track pages" /></div>
        {loadError ? <div className="notice error" role="alert">{loadError}</div> : null}
        <div className="track-table-wrap">
          <table className="track-table">
            <thead><tr><th>Title</th><th>Source</th><th>Time</th><th>Styles</th><th>Types</th><th>Stars</th><th>Background-to-Stunner</th><th>Version</th><th>Status</th></tr></thead>
            <tbody>
              {!isLoading && !filteredTracks.length ? <tr><td colSpan={9} className="empty-state">No generations match these filters.</td></tr> : null}
              {filteredTracks.map((track) => {
                const isCurrentTrack = currentTrack?.id === track.id;
                return <tr
                  key={track.id}
                  ref={(element) => {
                    if (element) libraryRowRefs.current.set(track.id, element);
                    else libraryRowRefs.current.delete(track.id);
                  }}
                  className={isCurrentTrack ? "library-now-playing" : ""}
                  aria-current={isCurrentTrack ? "true" : undefined}
                >
                <td><button className="track-title" onClick={() => chooseTrack(track)} aria-label={`Play ${track.title}`}>{track.title}</button>{isCurrentTrack ? <span className="now-playing-badge">Now playing</span> : null}{track.artist && <small>{track.artist}</small>}</td>
                <td className="source-cell">{track.sourcePlaylistNames.slice(0, 2).join(", ") || selectedPlaylist?.name || "—"}</td>
                <td>{formatDuration(track.durationSeconds)}</td>
                <td className="annotation-cell style-cell">
                  <div className="direct-style-controls">
                  <label className="sr-only" htmlFor={`styles-${track.id}`}>Styles for {track.title}</label>
                  <input id={`styles-${track.id}`} className="inline-style-input" defaultValue={track.styles.join(", ")} key={`${track.id}:${track.annotationRevision}:${track.styles.join("\u0000")}`} ref={(element) => { if (element) styleInputRefs.current.set(track.id, element); else styleInputRefs.current.delete(track.id); }} placeholder="Add styles…" disabled={savingAnnotationIds.current.has(track.id)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); event.currentTarget.blur(); } }} onBlur={(event) => { if (styleQuickAddRefs.current.get(track.id)?.contains(event.relatedTarget as Node | null)) return; const styles = splitStyleValues(event.currentTarget.value); if (styles.join("\u0000").toLocaleLowerCase() !== track.styles.join("\u0000").toLocaleLowerCase()) void saveAnnotation(track, { styles }); }} />
                  <WheelStyleSelect styles={track.styles} disabled={savingAnnotationIds.current.has(track.id)} onAdd={(style) => addWheelStyleToTrack(track, style)} elementRef={(element) => { if (element) styleQuickAddRefs.current.set(track.id, element); else styleQuickAddRefs.current.delete(track.id); }} label={`Add an Explore wheel style to ${track.title}`} />
                  </div>
                  {track.inheritedStyles?.length ? <div className="inherited-style-list" aria-label={`Inherited styles for ${track.title}`}>{track.inheritedStyles.map((style, index) => <span key={`${style.sourcePlaylistId ?? "source"}-${style.value}-${index}`} className="inherited-style" title={`${style.value} inherited from ${style.sourcePlaylistName ?? "a source playlist"}${style.provenance ? `. ${style.provenance}` : ""}`}>{style.value}<small>↳ {style.sourcePlaylistName ?? "Source"}</small></span>)}</div> : null}
                </td>
                <td className="annotation-cell">
                  <div className="type-controls" role="group" aria-label={`Types for ${track.title}`}>
                    {[0, 1, 2, 3, 4, 5].map((type) => <button key={type} type="button" className={`type-chip type-toggle ${track.types.includes(type) ? "selected" : ""} ${track.seededTypes.includes(type) ? "seeded" : ""}`} aria-pressed={track.types.includes(type)} disabled={savingAnnotationIds.current.has(track.id)} title={track.seededTypes.includes(type) ? `Type ${type}; seeded from source playlist` : `Type ${type}`} onClick={() => saveAnnotation(track, { types: track.types.includes(type) ? track.types.filter((value) => value !== type) : [...track.types, type].sort((left, right) => left - right) })}>T{type}</button>)}
                  </div>
                </td>
                <td className="annotation-cell">
                  <div className="rating-controls" role="group" aria-label={`Personal rating for ${track.title}`}>
                    {[1, 2, 3, 4, 5].map((rating) => <button key={rating} type="button" className={`star-toggle ${rating <= (track.personalRating ?? 0) ? "selected" : ""}`} aria-pressed={track.personalRating === rating} aria-label={`${rating} star${rating === 1 ? "" : "s"}`} disabled={savingAnnotationIds.current.has(track.id)} onClick={() => saveAnnotation(track, { personalRating: rating })}>★</button>)}
                    <button type="button" className="clear-rating" aria-pressed={track.personalRating === null} disabled={savingAnnotationIds.current.has(track.id)} onClick={() => saveAnnotation(track, { personalRating: null })}>Clear</button>
                  </div>
                </td>
                <td className="annotation-cell"><select className="inline-annotation-select" aria-label={`Background-to-Stunner for ${track.title}`} value={track.backgroundToStunner ?? ""} disabled={savingAnnotationIds.current.has(track.id)} onChange={(event) => saveAnnotation(track, { backgroundToStunner: event.target.value ? Number(event.target.value) : null })}><option value="">Unrated</option><option value="1">1 · Background</option><option value="2">2</option><option value="3">3</option><option value="4">4 · Midpoint</option><option value="5">5</option><option value="6">6</option><option value="7">7 · Stunner</option></select></td>
                <td className="annotation-cell"><select className="inline-annotation-select" aria-label={`Suno version for ${track.title}`} title={track.version ? `${track.versionSource ?? "unknown source"} · ${track.versionConfidence ?? "unknown confidence"}` : "Set the Suno model version"} value={track.version ?? ""} disabled={savingAnnotationIds.current.has(track.id)} onChange={(event) => saveAnnotation(track, { version: event.target.value || null })}><option value="">Unknown</option>{["v3", "v3.5", "v4", "v4.5", "v4.5+", "v5", "v5.5"].map((version) => <option key={version} value={version}>{version}</option>)}</select></td>
                <td className="status-cell"><div className="track-status"><span className={`availability ${track.availability}`}>{track.availability === "online" ? "Ready" : track.availability}</span>{annotationStatus[track.id] ? <small className={`annotation-status ${annotationStatus[track.id]}`} role="status">{annotationStatus[track.id] === "saving" ? "Saving…" : annotationStatus[track.id] === "saved" ? "Saved" : annotationStatus[track.id] === "conflict" ? "Conflict — refreshed" : "Couldn’t save"}</small> : null}</div></td>
              </tr>;
              })}
            </tbody>
          </table>
        </div>
      </section>

      <nav className="workspace-tabs" aria-label="Sirena workspace"><button type="button" aria-current={activeView === "library" ? "page" : undefined} className={activeView === "library" ? "active" : ""} onClick={() => setActiveView("library")}>Library</button><button type="button" aria-current={activeView === "collections" ? "page" : undefined} className={activeView === "collections" ? "active" : ""} onClick={() => setActiveView("collections")}>Collections</button><button type="button" aria-current={activeView === "organize" ? "page" : undefined} className={activeView === "organize" ? "active" : ""} onClick={() => setActiveView("organize")}>Organize</button><button type="button" aria-current={activeView === "daily" ? "page" : undefined} className={activeView === "daily" ? "active" : ""} onClick={() => setActiveView("daily")}>Daily 10</button><button type="button" aria-current={activeView === "explore" ? "page" : undefined} className={activeView === "explore" ? "active" : ""} onClick={() => setActiveView("explore")}>Explore</button><button type="button" aria-current={activeView === "settings" ? "page" : undefined} className={activeView === "settings" ? "active" : ""} onClick={() => setActiveView("settings")}>Settings</button></nav>
      <OrganizeView active={activeView === "organize"} currentTrackId={currentTrack?.id} onPlay={chooseTrack} onTrackUpdated={replaceTrack} />
      <OrganizeView active={activeView === "daily"} variant="daily" currentTrackId={currentTrack?.id} onPlay={chooseTrack} onTrackUpdated={replaceTrack} />
      <CollectionsView active={activeView === "collections"} onPlay={chooseTrack} />
      <ExploreView active={activeView === "explore"} currentTrackId={currentTrack?.id} onPlay={chooseTrack} onTrackUpdated={replaceTrack} />
      <TelegramSettingsView active={activeView === "settings"} />

      <footer className="player" aria-label="Persistent audio player">
        <div className="player-now-playing"><span className="pulse" aria-hidden="true">♫</span><div><div className="player-track-heading"><strong>{currentTrack?.title ?? "Nothing queued"}</strong>{currentTrack?.sunoUrl ? <a className="player-suno-link" href={currentTrack.sunoUrl} target="_blank" rel="noreferrer" aria-label={`Open ${currentTrack.title} in Suno`}>Suno <span aria-hidden="true">↗</span></a> : null}</div><small>{currentTrack ? `${currentTrack.availability === "online" ? "Ready to play" : "Source unavailable"} · ${formatDuration(currentTrack.durationSeconds)}` : "Choose a generation to begin"}</small></div></div>
        <div className="transport">
          <button onClick={() => moveQueue(-1)} disabled={!queue.length} aria-label="Previous track">↶</button><button className="play-button" onClick={togglePlayback} disabled={!currentTrack && !filteredTracks.length} aria-label={isPlaying ? "Pause" : "Play"}>{isPlaying ? "Ⅱ" : "▶"}</button><button onClick={() => moveQueue(1)} disabled={!queue.length} aria-label="Next track">↷</button>
        </div>
        <div className="scrubber"><span>{formatDuration(position)}</span><input aria-label="Seek" type="range" min="0" max={duration ?? 0} step="0.1" value={clampPlaybackPosition(position, duration)} disabled={!currentTrack || duration === null} onChange={(event) => { const next = clampPlaybackPosition(Number(event.target.value), duration); if (audioRef.current) audioRef.current.currentTime = next; pendingPositionRef.current = next; setPosition(next); }} /><span>{formatDuration(duration)}</span></div>
        <div className="player-options"><button className={shuffle ? "active" : ""} onClick={() => setShuffle((value) => !value)} aria-pressed={shuffle} aria-label="Shuffle queue">⇄</button><button className={repeat !== "off" ? "active" : ""} onClick={() => setRepeat((value) => value === "off" ? "all" : value === "all" ? "one" : "off")} aria-label={`Repeat ${repeat}`}>{repeat === "one" ? "↻¹" : "↻"}</button><label className="volume-label">Vol<input aria-label="Volume" type="range" min="0" max="1" step="0.02" value={volume} onChange={(event) => setVolume(Number(event.target.value))} /></label><button onClick={() => setShowHistory((visible) => !visible)} aria-expanded={showHistory}>History ({history.length})</button></div>
        {playbackError ? <p className="playback-error" role="alert">{playbackError}</p> : null}
        {showHistory ? <div className="history-popover"><strong>Recently played</strong>{history.slice(0, 5).map((track) => <button key={track.id} onClick={() => chooseTrack(track, history)}>{track.title}</button>)}{!history.length && <span className="muted">No listening history yet.</span>}</div> : null}
      </footer>
    </main>
  );
}
