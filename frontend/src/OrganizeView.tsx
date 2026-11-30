import { useEffect, useRef, useState } from "react";
import {
  ApiError, createOrganizeBatch, getAnnotationHistory, getDailyTen, getOrganizeBatch, undoLatestAnnotation,
  updateGeneration, updateOrganizeBatchItem, type GenerationUpdate,
} from "./api";
import type { AnnotationHistoryEvent, OrganizeBatch, OrganizeFilters, OrganizeItemState, OrganizeMode, Track } from "./types";

type SaveState = "saving" | "saved" | "conflict" | "error";

export interface AnnotationDraft {
  personalRating: number | null;
  types: number[];
  backgroundToStunner: number | null;
  version: string;
  notes: string;
  styles: string;
  primaryStyle: string;
  moods: string;
  issues: string;
}

interface BatchProgress {
  completed: number;
  skipped: number;
  pending: number;
}

interface OrganizeViewProps {
  active: boolean;
  variant?: "organize" | "daily";
  currentTrackId?: string;
  onPlay: (track: Track, queue: Track[]) => void;
  onTrackUpdated: (track: Track) => void;
}

const modeLabels: Record<OrganizeMode, string> = {
  balanced: "Balanced",
  discovery: "Discovery",
  cleanup: "Cleanup",
  rediscovery: "Rediscovery",
  focused: "Focused",
};

// Text fields should feel safe to compose in.  Discrete classification
// controls, however, are intentional single actions and save immediately.
export const TEXT_AUTOSAVE_IDLE_MS = 2_000;

function toDraft(track: Track): AnnotationDraft {
  return {
    personalRating: track.personalRating,
    types: [...track.types],
    backgroundToStunner: track.backgroundToStunner,
    version: track.version ?? "",
    notes: track.notes ?? "",
    styles: track.styles.join(", "),
    primaryStyle: track.primaryStyle ?? "",
    moods: track.moods.join(", "),
    issues: track.issues.join(", "),
  };
}

export function splitTags(value: string): string[] {
  const seen = new Set<string>();
  return value.split(",").map((tag) => tag.trim()).filter((tag) => {
    if (!tag || seen.has(tag.toLocaleLowerCase())) return false;
    seen.add(tag.toLocaleLowerCase());
    return true;
  });
}

export function updateFromDraft(draft: AnnotationDraft): GenerationUpdate {
  const styles = splitTags(draft.styles);
  const requestedPrimary = draft.primaryStyle.trim();
  const primaryStyle = styles.find((style) => style.toLocaleLowerCase() === requestedPrimary.toLocaleLowerCase()) ?? null;
  return {
    expectedRevision: 0,
    personalRating: draft.personalRating,
    types: draft.types,
    backgroundToStunner: draft.backgroundToStunner,
    version: draft.version || null,
    notes: draft.notes.trim() || null,
    styles,
    primaryStyle,
    moods: splitTags(draft.moods),
    issues: splitTags(draft.issues),
  };
}

export function batchProgress(batch: OrganizeBatch): BatchProgress {
  return batch.items.reduce<BatchProgress>((progress, item) => {
    progress[item.state] += 1;
    return progress;
  }, { completed: 0, skipped: 0, pending: 0 });
}

export function hasAnnotationChanges(track: Track, draft: AnnotationDraft): boolean {
  const update = updateFromDraft(draft);
  return update.personalRating !== track.personalRating
    || update.backgroundToStunner !== track.backgroundToStunner
    || update.version !== track.version
    || update.notes !== track.notes
    || !sameValues(update.types ?? [], track.types)
    || !sameValues(update.styles ?? [], track.styles)
    || update.primaryStyle !== track.primaryStyle
    || !sameValues(update.moods ?? [], track.moods)
    || !sameValues(update.issues ?? [], track.issues);
}

function sameValues(left: readonly string[] | readonly number[], right: readonly string[] | readonly number[]): boolean {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

function statusText(status: SaveState | undefined): string | null {
  if (status === "saving") return "Saving…";
  if (status === "saved") return "Saved";
  if (status === "conflict") return "Conflict — refreshed";
  if (status === "error") return "Couldn’t save";
  return null;
}

function localDate(value: string | null): string | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? null : date.toLocaleString();
}

export function localCalendarDate(now = new Date()): string {
  const offset = now.getTimezoneOffset() * 60_000;
  return new Date(now.getTime() - offset).toISOString().slice(0, 10);
}

export function OrganizeView({ active, variant = "organize", currentTrackId, onPlay, onTrackUpdated }: OrganizeViewProps) {
  const [batch, setBatch] = useState<OrganizeBatch | null>(null);
  const [mode, setMode] = useState<OrganizeMode>("balanced");
  const [size, setSize] = useState(10);
  const [focusType, setFocusType] = useState("");
  const [focusRating, setFocusRating] = useState("");
  const [focusBackground, setFocusBackground] = useState("");
  const [notesFilter, setNotesFilter] = useState<"" | "has" | "none">("");
  const [tagKind, setTagKind] = useState<"style" | "mood" | "issue">("style");
  const [tags, setTags] = useState("");
  const [drafts, setDrafts] = useState<Record<string, AnnotationDraft>>({});
  const [saveStates, setSaveStates] = useState<Record<string, SaveState>>({});
  const [histories, setHistories] = useState<Record<string, AnnotationHistoryEvent[]>>({});
  const [historyOpen, setHistoryOpen] = useState<Record<string, boolean>>({});
  const [busyItems, setBusyItems] = useState<Record<string, boolean>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dailyDate, setDailyDate] = useState<string | null>(null);
  const creatingRef = useRef(false);
  const batchRef = useRef<OrganizeBatch | null>(null);
  const saveTimers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const pendingDrafts = useRef<Record<string, AnnotationDraft>>({});
  const savingIds = useRef(new Set<string>());

  useEffect(() => () => {
    Object.values(saveTimers.current).forEach((timer) => clearTimeout(timer));
  }, []);

  function applyBatch(next: OrganizeBatch, resetDrafts = false) {
    batchRef.current = next;
    setBatch(next);
    setDrafts((previous) => {
      const result: Record<string, AnnotationDraft> = {};
      for (const item of next.items) {
        result[item.generation.id] = resetDrafts ? toDraft(item.generation) : previous[item.generation.id] ?? toDraft(item.generation);
      }
      return result;
    });
  }

  function selectedFilters(): OrganizeFilters | undefined {
    const filters: OrganizeFilters = {};
    if (focusType) filters.types = [Number(focusType)];
    if (focusRating) filters.personalRatings = [Number(focusRating)];
    if (focusBackground) filters.backgroundToStunner = [Number(focusBackground)];
    if (notesFilter) filters.hasNotes = notesFilter === "has";
    const tagValues = splitTags(tags);
    if (tagValues.length) {
      filters.tagKind = tagKind;
      filters.tags = tagValues;
    }
    return Object.keys(filters).length ? filters : undefined;
  }

  async function createBatch() {
    if (creatingRef.current) return;
    if (savingIds.current.size || Object.keys(pendingDrafts.current).length) {
      setError("Wait for the current annotation changes to finish saving before replacing this batch.");
      return;
    }
    const filters = selectedFilters();
    if (mode === "focused" && !filters) {
      setError("Focused mode needs at least one filter.");
      return;
    }
    creatingRef.current = true;
    setLoading(true);
    setError(null);
    try {
      const next = await createOrganizeBatch({ mode, size, filters });
      applyBatch(next, true);
      setHistories({});
      setHistoryOpen({});
      setSaveStates({});
      setBusyItems({});
    } catch (cause) {
      setError(cause instanceof Error ? `Could not create an Organize batch: ${cause.message}` : "Could not create an Organize batch.");
    } finally {
      creatingRef.current = false;
      setLoading(false);
    }
  }

  async function loadDailyBatch() {
    if (creatingRef.current) return;
    creatingRef.current = true;
    setLoading(true);
    setError(null);
    const date = localCalendarDate();
    try {
      applyBatch(await getDailyTen(date), true);
      setDailyDate(date);
      setHistories({});
      setHistoryOpen({});
      setSaveStates({});
      setBusyItems({});
    } catch (cause) {
      setError(cause instanceof Error ? `Could not load Daily 10: ${cause.message}` : "Could not load Daily 10.");
    } finally {
      creatingRef.current = false;
      setLoading(false);
    }
  }

  useEffect(() => {
    if (active && batch === null && !creatingRef.current) {
      if (variant === "daily") void loadDailyBatch();
      else void createBatch();
    }
    // A batch stays mounted while navigating between Library and Organize.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, batch, variant]);

  function changeDraft(
    track: Track,
    draft: AnnotationDraft,
    change: Partial<AnnotationDraft>,
    options: { afterIdle?: boolean } = {},
  ) {
    const next = { ...draft, ...change };
    setDrafts((previous) => ({ ...previous, [track.id]: next }));
    pendingDrafts.current[track.id] = next;
    setSaveStates((previous) => ({ ...previous, [track.id]: "saving" }));
    const existingTimer = saveTimers.current[track.id];
    if (existingTimer) clearTimeout(existingTimer);
    if (!options.afterIdle) {
      void save(track.id);
      return;
    }
    saveTimers.current[track.id] = setTimeout(() => {
      delete saveTimers.current[track.id];
      void save(track.id);
    }, TEXT_AUTOSAVE_IDLE_MS);
  }

  function replaceGeneration(track: Track, preservedDraft?: AnnotationDraft) {
    setBatch((previous) => {
      if (!previous) return previous;
      const next = {
        ...previous,
        items: previous.items.map((item) => item.generation.id === track.id ? { ...item, generation: track } : item),
      };
      batchRef.current = next;
      return next;
    });
    // A response may arrive while the user is still editing. Keep that newer
    // draft visible until the queued follow-up save commits it.
    setDrafts((previous) => ({ ...previous, [track.id]: preservedDraft ?? toDraft(track) }));
    onTrackUpdated(track);
  }

  async function save(trackId: string) {
    if (savingIds.current.has(trackId)) return;
    const track = batchRef.current?.items.find((item) => item.generation.id === trackId)?.generation;
    const draft = pendingDrafts.current[trackId];
    if (!track || !draft) return;
    savingIds.current.add(trackId);
    setError(null);
    try {
      const updated = await updateGeneration(track.id, { ...updateFromDraft(draft), expectedRevision: track.annotationRevision });
      const latestDraft = pendingDrafts.current[track.id];
      const needsFollowupSave = latestDraft && hasAnnotationChanges(updated, latestDraft);
      replaceGeneration(updated, needsFollowupSave ? latestDraft : undefined);
      if (needsFollowupSave) {
        saveTimers.current[track.id] = setTimeout(() => {
          delete saveTimers.current[track.id];
          void save(track.id);
        }, 0);
      } else {
        delete pendingDrafts.current[track.id];
        setSaveStates((previous) => ({ ...previous, [track.id]: "saved" }));
      }
      if (historyOpen[track.id]) void loadHistory(track.id);
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409 && batch) {
        delete pendingDrafts.current[track.id];
        setSaveStates((previous) => ({ ...previous, [track.id]: "conflict" }));
        try {
          applyBatch(await getOrganizeBatch(batch.id), true);
        } catch {
          setError("Another edit was saved first, and this batch could not be refreshed.");
        }
      } else {
        setSaveStates((previous) => ({ ...previous, [track.id]: "error" }));
        setError(cause instanceof Error ? `Could not save ${track.title}: ${cause.message}` : `Could not save ${track.title}.`);
      }
    } finally {
      savingIds.current.delete(trackId);
    }
  }

  function retrySave(track: Track, draft: AnnotationDraft) {
    pendingDrafts.current[track.id] = draft;
    setSaveStates((previous) => ({ ...previous, [track.id]: "saving" }));
    void save(track.id);
  }

  async function loadHistory(generationId: string) {
    try {
      const history = await getAnnotationHistory(generationId);
      setHistories((previous) => ({ ...previous, [generationId]: history }));
    } catch (cause) {
      setError(cause instanceof Error ? `Could not load annotation history: ${cause.message}` : "Could not load annotation history.");
    }
  }

  async function toggleHistory(generationId: string) {
    const nextOpen = !historyOpen[generationId];
    setHistoryOpen((previous) => ({ ...previous, [generationId]: nextOpen }));
    if (nextOpen) await loadHistory(generationId);
  }

  async function undo(track: Track) {
    setSaveStates((previous) => ({ ...previous, [track.id]: "saving" }));
    try {
      const updated = await undoLatestAnnotation(track.id, track.annotationRevision);
      replaceGeneration(updated);
      setSaveStates((previous) => ({ ...previous, [track.id]: "saved" }));
      await loadHistory(track.id);
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409 && batch) {
        setSaveStates((previous) => ({ ...previous, [track.id]: "conflict" }));
        try { applyBatch(await getOrganizeBatch(batch.id), true); } catch { setError("Another edit was saved first, and this batch could not be refreshed."); }
      } else {
        setSaveStates((previous) => ({ ...previous, [track.id]: "error" }));
        setError(cause instanceof Error ? `Could not undo the latest edit: ${cause.message}` : "Could not undo the latest edit.");
      }
    }
  }

  async function setItemState(track: Track, state: OrganizeItemState) {
    if (!batch) return;
    const draft = drafts[track.id] ?? toDraft(track);
    if (state !== "pending" && hasAnnotationChanges(track, draft)) {
      setError(`Save annotations for ${track.title} before changing its review state.`);
      return;
    }
    setError(null);
    setBusyItems((previous) => ({ ...previous, [track.id]: true }));
    try {
      applyBatch(await updateOrganizeBatchItem(batch.id, track.id, state));
    } catch (cause) {
      setError(cause instanceof Error ? `Could not update this batch item: ${cause.message}` : "Could not update this batch item.");
    } finally {
      setBusyItems((previous) => ({ ...previous, [track.id]: false }));
    }
  }

  const queue = batch?.items.map((item) => item.generation) ?? [];
  const progress = batch ? batchProgress(batch) : null;
  return <section className={`organize-view ${active ? "" : "view-hidden"}`} aria-hidden={!active}>
    <header className="library-header organize-header">
      <div>{variant === "daily" ? <><p className="eyebrow">Daily 10</p><h1>Listen and rate ten songs</h1><p className="muted">Your same ten-song batch stays available all day on every device. Changes save automatically; source audio files are never changed.</p>{dailyDate ? <p className="muted">Today: {dailyDate}</p> : null}</> : <><p className="eyebrow">Daily Organize</p><h1>Make the catalog yours</h1><p className="muted">Changes save automatically in Sirena; source audio files are never changed.</p></>}</div>
      <div className="organize-batch-state">{batch ? <><strong>{batch.items.length} tracks</strong><span>{batch.status === "completed" ? "Batch complete" : `${progress?.pending ?? 0} left to review`}</span></> : <span>Preparing batch…</span>}</div>
    </header>

    {variant === "organize" ? <section className="organize-controls" aria-label="Create Organize batch">
      <label>Mode<select value={mode} onChange={(event) => setMode(event.target.value as OrganizeMode)}>{Object.entries(modeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label>Batch size<select value={size} onChange={(event) => setSize(Number(event.target.value))}>{Array.from({ length: 11 }, (_, index) => index + 5).map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
      <button type="button" className="primary-action" onClick={() => void createBatch()} disabled={loading}>{loading ? "Creating…" : batch ? "Create replacement batch" : "Create batch"}</button>
    </section> : null}
    {variant === "organize" && mode === "focused" ? <section className="focus-filters" aria-label="Focused batch filters">
      <strong>Focus on</strong>
      <label>Type<select value={focusType} onChange={(event) => setFocusType(event.target.value)}><option value="">Any type</option>{[0, 1, 2, 3, 4, 5].map((value) => <option key={value} value={value}>Type {value}</option>)}</select></label>
      <label>Rating<select value={focusRating} onChange={(event) => setFocusRating(event.target.value)}><option value="">Any rating</option>{[1, 2, 3, 4, 5].map((value) => <option key={value} value={value}>{value} stars</option>)}</select></label>
      <label>Stunner<select value={focusBackground} onChange={(event) => setFocusBackground(event.target.value)}><option value="">Any score</option>{[1, 2, 3, 4, 5, 6, 7].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
      <label>Notes<select value={notesFilter} onChange={(event) => setNotesFilter(event.target.value as "" | "has" | "none")}><option value="">Any</option><option value="has">Has notes</option><option value="none">No notes</option></select></label>
      <label>Tag kind<select value={tagKind} onChange={(event) => setTagKind(event.target.value as "style" | "mood" | "issue")}><option value="style">Style</option><option value="mood">Mood</option><option value="issue">Issue</option></select></label>
      <label>Tag<input value={tags} onChange={(event) => setTags(event.target.value)} placeholder="e.g. Synth Pop" /></label>
    </section> : null}
    {error ? <div className="notice error" role="alert">{error}</div> : null}

    <div className="organize-list">
      {batch?.items.length === 0 ? <p className="empty-organize">No available catalog tracks match this batch.</p> : null}
      {batch && progress ? <p className="organize-progress" role="status"><strong>{progress.completed} completed</strong><span>{progress.skipped} skipped</span><span>{progress.pending} pending</span></p> : null}
      {batch?.items.map((item) => {
        const track = item.generation;
        const draft = drafts[track.id] ?? toDraft(track);
        const saveStatus = saveStates[track.id];
        const history = histories[track.id] ?? [];
        const isBusy = busyItems[track.id] || saveStatus === "saving";
        return <article className={`organize-card ${currentTrackId === track.id ? "organize-now-playing" : ""}`} key={track.id}>
          <div className="organize-card-heading">
            <div><span className={`organize-state ${item.state}`}>{item.state}</span><h2><button type="button" onClick={() => onPlay(track, queue)}>{track.title}</button></h2><p>{track.sourcePlaylistNames.join(", ") || "Imported source"}</p></div>
            <button type="button" className="play-organize" onClick={() => onPlay(track, queue)} aria-label={`Play ${track.title}`}>Play</button>
          </div>
          <div className="organize-edit-grid">
            <fieldset><legend>Rating</legend><div className="rating-controls">{[1, 2, 3, 4, 5].map((rating) => <button key={rating} type="button" className={`star-toggle ${rating <= (draft.personalRating ?? 0) ? "selected" : ""}`} aria-pressed={draft.personalRating === rating} onClick={() => changeDraft(track, draft, { personalRating: rating })}>★</button>)}<button type="button" className="clear-rating" onClick={() => changeDraft(track, draft, { personalRating: null })}>Clear</button></div></fieldset>
            <fieldset><legend>Types</legend><div className="type-controls">{[0, 1, 2, 3, 4, 5].map((type) => <button key={type} type="button" className={`type-chip type-toggle ${draft.types.includes(type) ? "selected" : ""} ${track.seededTypes.includes(type) ? "seeded" : ""}`} aria-pressed={draft.types.includes(type)} onClick={() => changeDraft(track, draft, { types: draft.types.includes(type) ? draft.types.filter((value) => value !== type) : [...draft.types, type].sort((left, right) => left - right) })}>T{type}</button>)}</div></fieldset>
            <label>Background-to-Stunner<select value={draft.backgroundToStunner ?? ""} onChange={(event) => changeDraft(track, draft, { backgroundToStunner: event.target.value ? Number(event.target.value) : null })}><option value="">Unrated</option>{[1, 2, 3, 4, 5, 6, 7].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
            <label>Suno version<select value={draft.version} onChange={(event) => changeDraft(track, draft, { version: event.target.value })}><option value="">Unknown</option>{["v3", "v3.5", "v4", "v4.5", "v4.5+", "v5", "v5.5"].map((version) => <option key={version} value={version}>{version}</option>)}</select></label>
            <label className="wide-field">Notes<textarea value={draft.notes} onChange={(event) => changeDraft(track, draft, { notes: event.target.value }, { afterIdle: true })} maxLength={2000} placeholder="What should you remember about this track?" /></label>
            <label>Styles <small>comma-separated</small><input value={draft.styles} onChange={(event) => changeDraft(track, draft, { styles: event.target.value }, { afterIdle: true })} placeholder="e.g. Synth Pop, Cinematic" /></label>
            <label>Primary style<select value={draft.primaryStyle} onChange={(event) => changeDraft(track, draft, { primaryStyle: event.target.value })}><option value="">None</option>{splitTags(draft.styles).map((style) => <option key={style} value={style}>{style}</option>)}</select></label>
            <label>Moods <small>comma-separated</small><input value={draft.moods} onChange={(event) => changeDraft(track, draft, { moods: event.target.value }, { afterIdle: true })} placeholder="e.g. Bright, Driving" /></label>
            <label>Issues <small>comma-separated</small><input value={draft.issues} onChange={(event) => changeDraft(track, draft, { issues: event.target.value }, { afterIdle: true })} placeholder="e.g. Long intro" /></label>
          </div>
          <div className="organize-card-actions">
            {statusText(saveStatus) ? <span className={`annotation-status ${saveStatus}`} role="status">{statusText(saveStatus)}</span> : null}
            {saveStatus === "error" ? <button type="button" onClick={() => retrySave(track, draft)} disabled={isBusy}>Retry save</button> : null}
            <span className="action-spacer" />
            {item.state === "pending" ? <><button type="button" onClick={() => void setItemState(track, "completed")} disabled={isBusy}>Mark complete</button><button type="button" onClick={() => void setItemState(track, "skipped")} disabled={isBusy}>Skip</button></> : <button type="button" onClick={() => void setItemState(track, "pending")} disabled={isBusy}>Review again</button>}
            <button type="button" onClick={() => void toggleHistory(track.id)} aria-expanded={historyOpen[track.id] ?? false}>History</button>
          </div>
          {historyOpen[track.id] ? <div className="annotation-history"><div><strong>Annotation history</strong><button type="button" onClick={() => void undo(track)} disabled={isBusy || history.length === 0}>Undo latest change</button></div>{history.length ? <ol>{history.slice().reverse().map((event) => <li key={event.id}><span>r{event.revision}</span>{event.summary}<small>{localDate(event.createdAt) ?? "Saved locally"}</small></li>)}</ol> : <p className="muted">No saved annotation changes yet.</p>}</div> : null}
        </article>;
      })}
    </div>
  </section>;
}
