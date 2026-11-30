import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import { ApiError, createCollection, createExploreQueue, getCollections, getGenerations, getSourcePlaylists, updateGeneration, type GenerationUpdate } from "./api";
import type { Collection, ExploreFilters, ExploreQueue, SourcePlaylist, Track } from "./types";

export const STARTER_STYLES = ["Epic", "Rock", "Sweet / Melodic", "EDM", "Calm / Ambient", "Funny / Novelty"] as const;

/**
 * The labels on the wheel are deliberately broader than a single catalog tag.
 * Keep their aliases here so a future style-vocabulary editor can share the
 * same canonical values without teaching the queue API about presentation
 * labels such as "Sweet / Melodic".
 */
export const EXPLORE_STYLE_TAGS: Record<(typeof STARTER_STYLES)[number], readonly string[]> = {
  Epic: ["Epic", "Cinematic", "Orchestral", "Soundtrack"],
  Rock: ["Rock", "Hard Rock", "Soft Rock", "Pop Rock", "Alternative Rock"],
  "Sweet / Melodic": ["Sweet", "Melodic"],
  EDM: ["EDM", "Electronic", "Dance", "House", "Techno", "Trance", "Dubstep"],
  "Calm / Ambient": ["Calm", "Ambient", "Relaxing", "Meditation"],
  "Funny / Novelty": ["Funny", "Novelty", "Comedy", "Parody"],
};

const wheelColors = ["#ba6cf5", "#ef708e", "#f3b35a", "#75cb93", "#59bfc9", "#6686ee"];
const HOLD_START_VELOCITY = 90;
const HOLD_ACCELERATION = 360;
const MAX_HOLD_VELOCITY = 1080;
const AUTO_START_VELOCITY = 840;
const COAST_DECELERATION = 330;
const SETTLE_DURATION = 260;

type WheelPhase = "idle" | "holding" | "coasting" | "settling";

export interface ExploreFilterInput {
  style: string; ratingFloor: string; minimum: string; maximum: string; types: number[]; sourcePlaylistId: string; collectionId: string;
}

export function freshExploreSeed(now = Date.now()): string {
  return `spin-${now.toString(36)}`;
}

export function filtersForExplore(input: ExploreFilterInput): ExploreFilters | undefined {
  const filters: ExploreFilters = {};
  if (input.style) filters.styles = [...(EXPLORE_STYLE_TAGS[input.style as keyof typeof EXPLORE_STYLE_TAGS] ?? [input.style])];
  if (input.ratingFloor) filters.personalRatingFloor = Number(input.ratingFloor);
  if (input.minimum && input.maximum) filters.backgroundToStunner = { min: Number(input.minimum), max: Number(input.maximum) };
  if (input.types.length) filters.types = input.types;
  if (input.sourcePlaylistId) filters.sourcePlaylistId = input.sourcePlaylistId;
  if (input.collectionId) filters.collectionId = input.collectionId;
  return Object.keys(filters).length ? filters : undefined;
}

export function normalizeDegrees(degrees: number): number {
  return ((degrees % 360) + 360) % 360;
}

/** The wheel rotates clockwise while its pointer stays fixed at twelve o'clock. */
export function styleIndexAtPointer(rotation: number, total = STARTER_STYLES.length): number {
  const segment = 360 / total;
  return Math.floor(normalizeDegrees(-rotation) / segment) % total;
}

export function holdVelocity(heldMilliseconds: number): number {
  return Math.min(MAX_HOLD_VELOCITY, HOLD_START_VELOCITY + HOLD_ACCELERATION * Math.max(0, heldMilliseconds) / 1000);
}

export function centeredRotationForStyle(index: number, total = STARTER_STYLES.length): number {
  return normalizeDegrees(-((index + 0.5) * (360 / total)));
}

export function nearestCenteredRotation(rotation: number, total = STARTER_STYLES.length): number {
  const index = styleIndexAtPointer(rotation, total);
  const centered = centeredRotationForStyle(index, total);
  const turns = Math.round((rotation - centered) / 360);
  return centered + turns * 360;
}

export function normalizeSpectrumRange(minimum: number, maximum: number, changed: "minimum" | "maximum") {
  const nextMinimum = Math.min(7, Math.max(1, minimum));
  const nextMaximum = Math.min(7, Math.max(1, maximum));
  if (nextMinimum <= nextMaximum) return { minimum: nextMinimum, maximum: nextMaximum };
  return changed === "minimum"
    ? { minimum: nextMinimum, maximum: nextMinimum }
    : { minimum: nextMaximum, maximum: nextMaximum };
}

function point(angle: number, radius: number) {
  const radians = (angle - 90) * Math.PI / 180;
  return { x: 50 + radius * Math.cos(radians), y: 50 + radius * Math.sin(radians) };
}

function wedgePath(index: number, total: number) {
  const start = (360 / total) * index;
  const end = start + 360 / total;
  const first = point(start, 47);
  const last = point(end, 47);
  return `M 50 50 L ${first.x} ${first.y} A 47 47 0 0 1 ${last.x} ${last.y} Z`;
}

function labelPoint(index: number, total: number) {
  return point((360 / total) * index + 360 / total / 2, 34);
}

function queueCollectionName(seed: string) {
  return `Explore queue — ${seed}`;
}

interface ExploreViewProps {
  active: boolean;
  onPlay: (track: Track, queue: Track[]) => void;
  currentTrackId?: string;
  onTrackUpdated?: (track: Track) => void;
}

type AnnotationSaveState = "saving" | "saved" | "conflict" | "error";

function annotationStatusText(status: AnnotationSaveState | undefined): string | null {
  if (status === "saving") return "Saving…";
  if (status === "saved") return "Saved";
  if (status === "conflict") return "Conflict — refreshed";
  if (status === "error") return "Couldn’t save";
  return null;
}

export function ExploreView({ active, onPlay, currentTrackId, onTrackUpdated = () => {} }: ExploreViewProps) {
  const [style, setStyle] = useState("");
  const [ratingFloor, setRatingFloor] = useState("");
  const [minimum, setMinimum] = useState("");
  const [maximum, setMaximum] = useState("");
  const [types, setTypes] = useState<number[]>([]);
  const [sourcePlaylistId, setSourcePlaylistId] = useState("");
  const [collectionId, setCollectionId] = useState("");
  const [seed, setSeed] = useState(() => freshExploreSeed());
  const [queue, setQueue] = useState<ExploreQueue | null>(null);
  const [queueKind, setQueueKind] = useState<"style" | "random" | null>(null);
  const [fallbackStyle, setFallbackStyle] = useState<string | null>(null);
  const [playlists, setPlaylists] = useState<SourcePlaylist[]>([]);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [rotation, setRotation] = useState(0);
  const [phase, setPhase] = useState<WheelPhase>("idle");
  const [reducedMotion, setReducedMotion] = useState(() => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [wheelStatus, setWheelStatus] = useState("Ready. Hold Spin to build speed, then release to choose a style.");
  const [reviewTrackId, setReviewTrackId] = useState<string | null>(null);
  const [annotationStates, setAnnotationStates] = useState<Record<string, AnnotationSaveState>>({});
  const rotationRef = useRef(0);
  const velocityRef = useRef(0);
  const phaseRef = useRef<WheelPhase>("idle");
  const rafRef = useRef<number | null>(null);
  const lastFrameRef = useRef<number | null>(null);
  const pressedAtRef = useRef<number | null>(null);
  const settleRef = useRef<{ start: number; from: number; to: number } | null>(null);
  const requestRef = useRef(0);
  const snapshotRef = useRef<ExploreFilterInput | null>(null);
  const resultsRef = useRef<HTMLElement | null>(null);
  const savingAnnotationIds = useRef(new Set<string>());

  useEffect(() => {
    let cancelled = false;
    Promise.all([getSourcePlaylists({ pageSize: 500 }), getCollections()])
      .then(([nextPlaylists, nextCollections]) => {
        if (!cancelled) { setPlaylists(nextPlaylists.items); setCollections(nextCollections); }
      })
      .catch(() => { if (!cancelled) setError("Explore controls could not load all catalog filters."); });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReducedMotion(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  useEffect(() => () => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    requestRef.current += 1;
  }, []);

  useEffect(() => {
    if (currentTrackId) setReviewTrackId(null);
  }, [currentTrackId]);

  const queueTracks = queue?.items.map((item) => item.generation) ?? [];
  const hasIncompleteSpectrum = Boolean(minimum) !== Boolean(maximum);
  const wheelBusy = phase !== "idle" || loading;
  const sliderMinimum = minimum ? Number(minimum) : 1;
  const sliderMaximum = maximum ? Number(maximum) : 7;
  const spectrumStyle = {
    "--range-start": `${((sliderMinimum - 1) / 6) * 100}%`,
    "--range-end": `${((sliderMaximum - 1) / 6) * 100}%`,
  } as CSSProperties;

  function setWheelPhase(next: WheelPhase) {
    phaseRef.current = next;
    setPhase(next);
  }

  function setWheelRotation(next: number) {
    rotationRef.current = next;
    setRotation(next);
  }

  function snapshotFilters(): ExploreFilterInput {
    return { style, ratingFloor, minimum, maximum, types: [...types], sourcePlaylistId, collectionId };
  }

  function stopAnimation() {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = null;
    lastFrameRef.current = null;
  }

  function discardQueue() {
    setQueue(null);
    setFallbackStyle(null);
    setQueueKind(null);
    setReviewTrackId(null);
  }

  async function createQueueForLanding(nextSeed: string, landedStyle: string, snapshot: ExploreFilterInput, requestId: number, selectedDirectly = false) {
    setLoading(true);
    setError(null);
    setSaveMessage(null);
    try {
      let result = await createExploreQueue({ seed: nextSeed, size: 12, filters: filtersForExplore({ ...snapshot, style: landedStyle }) });
      let usedStyleFallback = false;
      if (!result.items.length) {
        const fallback = await createExploreQueue({ seed: nextSeed, size: 12, filters: filtersForExplore({ ...snapshot, style: "" }) });
        if (fallback.items.length) {
          result = fallback;
          usedStyleFallback = true;
        }
      }
      if (requestId !== requestRef.current) return;
      setSeed(result.seed);
      setQueue(result);
      setQueueKind("style");
      setFallbackStyle(usedStyleFallback ? landedStyle : null);
      const styleAction = selectedDirectly ? `Selected ${landedStyle}` : `Landed on ${landedStyle}`;
      setWheelStatus(usedStyleFallback ? `${styleAction}. No tagged matches yet, so a fallback queue is ready.` : `${styleAction}. Queue ready.`);
      requestAnimationFrame(() => resultsRef.current?.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" }));
    } catch (cause) {
      if (requestId !== requestRef.current) return;
      setError(cause instanceof Error ? `Could not create this queue: ${cause.message}` : "Could not create this queue.");
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }

  function completeSpin(nextSeed: string, requestId: number) {
    const snapshot = snapshotRef.current;
    if (!snapshot || requestId !== requestRef.current) return;
    stopAnimation();
    const landedStyle = STARTER_STYLES[styleIndexAtPointer(rotationRef.current)];
    setStyle(landedStyle);
    discardQueue();
    setWheelPhase("idle");
    setWheelStatus(`Landed on ${landedStyle}. Building your 12-track queue.`);
    void createQueueForLanding(nextSeed, landedStyle, snapshot, requestId);
  }

  function settleWheel(nextSeed: string, requestId: number) {
    const target = nearestCenteredRotation(rotationRef.current);
    if (reducedMotion) {
      setWheelRotation(target);
      completeSpin(nextSeed, requestId);
      return;
    }
    setWheelPhase("settling");
    settleRef.current = { start: performance.now(), from: rotationRef.current, to: target };
    const tick = (now: number) => {
      if (phaseRef.current !== "settling" || requestId !== requestRef.current || !settleRef.current) return;
      const progress = Math.min(1, (now - settleRef.current.start) / SETTLE_DURATION);
      const eased = 1 - Math.pow(1 - progress, 3);
      setWheelRotation(settleRef.current.from + (settleRef.current.to - settleRef.current.from) * eased);
      if (progress >= 1) {
        setWheelRotation(settleRef.current.to);
        completeSpin(nextSeed, requestId);
        return;
      }
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  }

  function coastWheel(nextSeed: string, requestId: number) {
    setWheelPhase("coasting");
    lastFrameRef.current = null;
    const tick = (now: number) => {
      if (phaseRef.current !== "coasting" || requestId !== requestRef.current) return;
      const previous = lastFrameRef.current ?? now;
      const elapsed = Math.min(32, Math.max(0, now - previous)) / 1000;
      lastFrameRef.current = now;
      const nextVelocity = Math.max(0, velocityRef.current - COAST_DECELERATION * elapsed);
      setWheelRotation(rotationRef.current + ((velocityRef.current + nextVelocity) / 2) * elapsed);
      velocityRef.current = nextVelocity;
      if (nextVelocity <= 0) {
        settleWheel(nextSeed, requestId);
        return;
      }
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  }

  function startSpin(nextSeed = seed, holding = false) {
    if (phaseRef.current !== "idle" || loading) return;
    if (hasIncompleteSpectrum) {
      setError("Choose both ends of the Background-to-Stunner range, or leave both at Any.");
      return;
    }
    const requestId = requestRef.current + 1;
    requestRef.current = requestId;
    snapshotRef.current = snapshotFilters();
    setError(null);
    setSaveMessage(null);
    discardQueue();
    setWheelStatus(holding ? "Spinning. Keep holding to build speed." : "Spinning the wheel.");
    if (reducedMotion) {
      const target = centeredRotationForStyle(styleIndexAtPointer(rotationRef.current + AUTO_START_VELOCITY));
      setWheelRotation(target);
      completeSpin(nextSeed, requestId);
      return;
    }
    velocityRef.current = holding ? HOLD_START_VELOCITY : AUTO_START_VELOCITY;
    lastFrameRef.current = null;
    if (!holding) {
      coastWheel(nextSeed, requestId);
      return;
    }
    pressedAtRef.current = performance.now();
    setWheelPhase("holding");
    const tick = (now: number) => {
      if (phaseRef.current !== "holding" || requestId !== requestRef.current) return;
      const previous = lastFrameRef.current ?? now;
      const elapsed = Math.min(32, Math.max(0, now - previous)) / 1000;
      lastFrameRef.current = now;
      const heldMilliseconds = now - (pressedAtRef.current ?? now);
      velocityRef.current = holdVelocity(heldMilliseconds);
      setWheelRotation(rotationRef.current + velocityRef.current * elapsed);
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  }

  function releaseHeldSpin(nextSeed = seed) {
    if (phaseRef.current !== "holding") return;
    const heldMilliseconds = performance.now() - (pressedAtRef.current ?? performance.now());
    velocityRef.current = holdVelocity(heldMilliseconds);
    pressedAtRef.current = null;
    stopAnimation();
    coastWheel(nextSeed, requestRef.current);
  }

  function respin() {
    const nextSeed = freshExploreSeed();
    setSeed(nextSeed);
    startSpin(nextSeed);
  }

  function spin() {
    startSpin();
  }

  function generateSelectedStyleQueue() {
    if (wheelBusy || !style) return;
    if (hasIncompleteSpectrum) {
      setError("Choose both ends of the Background-to-Stunner range, or leave both at Any.");
      return;
    }
    const requestId = requestRef.current + 1;
    requestRef.current = requestId;
    const snapshot = snapshotFilters();
    setError(null);
    setSaveMessage(null);
    discardQueue();
    setWheelStatus(`Building your 12-track ${style} queue.`);
    void createQueueForLanding(seed, style, snapshot, requestId, true);
  }

  async function generateRandomQueue() {
    if (wheelBusy) return;
    const requestId = requestRef.current + 1;
    requestRef.current = requestId;
    // A random queue is deliberately independent of the replay seed and every
    // Tune control. It must remain a quick, catalog-wide listening option.
    const nextSeed = `random-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    setSeed(nextSeed);
    setError(null);
    setSaveMessage(null);
    discardQueue();
    setWheelStatus("Building your random 15-track queue.");
    setLoading(true);
    try {
      const result = await createExploreQueue({ seed: nextSeed, size: 15 });
      if (requestId !== requestRef.current) return;
      setSeed(result.seed);
      setQueue(result);
      setQueueKind("random");
      setWheelStatus("Random 15 queue ready.");
      requestAnimationFrame(() => resultsRef.current?.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" }));
    } catch (cause) {
      if (requestId !== requestRef.current) return;
      setError(cause instanceof Error ? `Could not create the random queue: ${cause.message}` : "Could not create the random queue.");
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }

  function chooseStyle(next: string) {
    if (wheelBusy) return;
    setStyle(next);
    discardQueue();
    setSaveMessage(null);
  }

  function toggleType(value: number) {
    if (wheelBusy) return;
    setTypes((previous) => previous.includes(value) ? previous.filter((entry) => entry !== value) : [...previous, value].sort((a, b) => a - b));
    discardQueue();
  }

  function setSpectrumFromSelect(changed: "minimum" | "maximum", value: string) {
    if (wheelBusy) return;
    if (!value) {
      if (changed === "minimum") setMinimum(""); else setMaximum("");
      discardQueue();
      return;
    }
    const other = changed === "minimum" ? maximum : minimum;
    if (!other) {
      if (changed === "minimum") setMinimum(value); else setMaximum(value);
      discardQueue();
      return;
    }
    const normalized = normalizeSpectrumRange(
      changed === "minimum" ? Number(value) : Number(other),
      changed === "maximum" ? Number(value) : Number(other),
      changed,
    );
    setMinimum(String(normalized.minimum));
    setMaximum(String(normalized.maximum));
    discardQueue();
  }

  function setSpectrumFromSlider(changed: "minimum" | "maximum", value: number) {
    if (wheelBusy) return;
    const normalized = normalizeSpectrumRange(
      changed === "minimum" ? value : sliderMinimum,
      changed === "maximum" ? value : sliderMaximum,
      changed,
    );
    setMinimum(String(normalized.minimum));
    setMaximum(String(normalized.maximum));
    discardQueue();
  }

  async function saveQueue() {
    if (!queue?.items.length) return;
    setSaving(true);
    setError(null);
    try {
      const collection = await createCollection({
        name: queueCollectionName(queue.seed),
        description: "A saved Explore result. It references catalog generations and never changes source audio.",
        purpose: "Explore listening queue",
        generationIds: queue.items.map((item) => item.generation.id),
      });
      setCollections((previous) => [...previous, collection]);
      setSaveMessage(`Saved ${queue.items.length} tracks as “${collection.name}”.`);
    } catch (cause) {
      setError(cause instanceof Error ? `Could not save this queue: ${cause.message}` : "Could not save this queue.");
    } finally {
      setSaving(false);
    }
  }

  function replaceQueueTrack(track: Track) {
    setQueue((previous) => previous ? {
      ...previous,
      items: previous.items.map((item) => item.generation.id === track.id ? { ...item, generation: track } : item),
    } : previous);
    onTrackUpdated(track);
  }

  async function saveAnnotation(track: Track, update: Omit<GenerationUpdate, "expectedRevision">) {
    if (savingAnnotationIds.current.has(track.id)) return;
    savingAnnotationIds.current.add(track.id);
    setAnnotationStates((previous) => ({ ...previous, [track.id]: "saving" }));
    setError(null);
    try {
      replaceQueueTrack(await updateGeneration(track.id, { ...update, expectedRevision: track.annotationRevision }));
      setAnnotationStates((previous) => ({ ...previous, [track.id]: "saved" }));
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 409) {
        try {
          const latest = (await getGenerations({ search: track.id, pageSize: 1 })).items.find((item) => item.id === track.id);
          if (latest) {
            replaceQueueTrack(latest);
            setAnnotationStates((previous) => ({ ...previous, [track.id]: "conflict" }));
          } else {
            setAnnotationStates((previous) => ({ ...previous, [track.id]: "error" }));
            setError("Another annotation edit was saved first, but this track could not be refreshed.");
          }
        } catch {
          setAnnotationStates((previous) => ({ ...previous, [track.id]: "error" }));
          setError("Another annotation edit was saved first, but this track could not be refreshed.");
        }
      } else {
        setAnnotationStates((previous) => ({ ...previous, [track.id]: "error" }));
        setError(cause instanceof Error ? `Could not save annotation: ${cause.message}` : "Could not save annotation.");
      }
    } finally {
      savingAnnotationIds.current.delete(track.id);
    }
  }

  return <section className={`explore-view ${active ? "" : "view-hidden"}`} aria-hidden={!active}>
    <header className="explore-header">
      <div><p className="eyebrow">Explore instrument</p><h1>Find a new way in</h1><p className="muted">A deterministic, temporary queue from the catalog you have today. The wheel never changes media; if a landed style has no tags yet, Sirena clearly falls back while preserving your other filters.</p></div>
      <label className="explore-seed">Replay seed<input value={seed} disabled={wheelBusy} onChange={(event) => setSeed(event.target.value)} aria-label="Replay seed" /></label>
    </header>

    <div className="explore-layout">
      <section className="wheel-panel" aria-label="Style wheel">
        <div className="wheel-stage">
        <svg className="explore-wheel" viewBox="0 0 100 100" role="img" aria-label="A style wheel. The arrow at the top marks the selected style.">
          <circle cx="50" cy="50" r="49" className="wheel-rim" />
          <g className="wheel-rotor" transform={`rotate(${rotation} 50 50)`}>
          {STARTER_STYLES.map((name, index) => {
            const label = labelPoint(index, STARTER_STYLES.length);
            return <g key={name} className={style === name ? "wheel-selected" : ""}>
              <path d={wedgePath(index, STARTER_STYLES.length)} fill={wheelColors[index]} onClick={() => chooseStyle(name)} />
              <text x={label.x} y={label.y} textAnchor="middle" dominantBaseline="middle">{name.includes(" /") ? <><tspan x={label.x} dy="-.45em">{name.split(" / ")[0]}</tspan><tspan x={label.x} dy="1.1em">{name.split(" / ")[1]}</tspan></> : name}</text>
            </g>;
          })}
          </g>
          <path className="wheel-pointer" d="M 50 1.5 L 45.5 9 L 54.5 9 Z" aria-hidden="true" />
        </svg>
        <button type="button" className={`wheel-core-button ${phase !== "idle" ? "wheel-core-active" : ""}`} aria-label="Hold to build wheel speed, then release to choose a style" aria-describedby="wheel-status" disabled={loading || (phase !== "idle" && phase !== "holding")}
          onPointerDown={(event) => { if (event.button !== 0) return; event.preventDefault(); event.currentTarget.setPointerCapture(event.pointerId); startSpin(seed, true); }}
          onPointerUp={(event) => { if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId); releaseHeldSpin(); }}
          onPointerCancel={() => releaseHeldSpin()} onLostPointerCapture={() => releaseHeldSpin()}
          onKeyDown={(event) => { if ((event.key === " " || event.key === "Enter") && !event.repeat) { event.preventDefault(); startSpin(seed, true); } }}
          onKeyUp={(event) => { if (event.key === " " || event.key === "Enter") { event.preventDefault(); releaseHeldSpin(); } }}><strong>{phase === "holding" ? "Hold" : phase === "coasting" || phase === "settling" ? "Landing" : "Spin"}</strong><small>12 tracks</small></button>
        </div>
        <p id="wheel-status" className="sr-only" aria-live="polite">{wheelStatus}</p>
        <button type="button" className="wheel-main-action" onClick={() => void spin()} disabled={wheelBusy}>{loading ? "Building queue…" : "Spin the wheel"}</button>
        <button type="button" className="wheel-selected-action" onClick={generateSelectedStyleQueue} disabled={wheelBusy || !style}>{style ? `Generate ${style} queue` : "Choose a style to generate"}</button>
        <button type="button" className="wheel-random-action" onClick={() => void generateRandomQueue()} disabled={wheelBusy}>Random 15</button>
        <p className="wheel-caption">Each colored region matches a small group of related style tags. When a landed style has no tagged tracks yet, Sirena tells you and builds from your other filters.</p>
        <div className="style-buttons" aria-label="Style choices">
          <button type="button" disabled={wheelBusy} aria-pressed={!style} className={!style ? "selected" : ""} onClick={() => chooseStyle("")}>Any music</button>
          {STARTER_STYLES.map((name) => <button key={name} type="button" disabled={wheelBusy} aria-pressed={style === name} className={style === name ? "selected" : ""} onClick={() => chooseStyle(name)}>{name}</button>)}
        </div>
      </section>

      <section className="explore-controls" aria-label="Tune Explore queue">
        <div className="control-heading"><div><span>Tune</span><h2>Hard filters</h2></div><button type="button" disabled={wheelBusy} className="clear-explore" onClick={() => { setStyle(""); setRatingFloor(""); setMinimum(""); setMaximum(""); setTypes([]); setSourcePlaylistId(""); setCollectionId(""); discardQueue(); }}>Clear all</button></div>
        <fieldset className="spectrum-control">
          <legend>Background → Stunner</legend>
          <div className="spectrum-line">
            <span>Background</span>
            <div className="spectrum-slider" style={spectrumStyle}>
              <input type="range" min="1" max="7" value={sliderMinimum} disabled={wheelBusy} aria-label="Background-to-Stunner range minimum" aria-valuetext={`From ${sliderMinimum}`} onChange={(event) => setSpectrumFromSlider("minimum", Number(event.target.value))} />
              <input type="range" min="1" max="7" value={sliderMaximum} disabled={wheelBusy} aria-label="Background-to-Stunner range maximum" aria-valuetext={`To ${sliderMaximum}`} onChange={(event) => setSpectrumFromSlider("maximum", Number(event.target.value))} />
            </div>
            <span>Stunner</span>
          </div>
          <div className="range-selects">
            <label>From<select disabled={wheelBusy} value={minimum} onChange={(event) => setSpectrumFromSelect("minimum", event.target.value)}><option value="">Any</option>{[1, 2, 3, 4, 5, 6, 7].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
            <label>To<select disabled={wheelBusy} value={maximum} onChange={(event) => setSpectrumFromSelect("maximum", event.target.value)}><option value="">Any</option>{[1, 2, 3, 4, 5, 6, 7].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
          </div>
        </fieldset>
        <label>Rating floor<select disabled={wheelBusy} value={ratingFloor} onChange={(event) => { if (wheelBusy) return; setRatingFloor(event.target.value); discardQueue(); }}><option value="">Any rating</option>{[1, 2, 3, 4, 5].map((value) => <option key={value} value={value}>{value} stars or more</option>)}</select></label>
        <fieldset className="explore-types"><legend>Types <small>matches any selected</small></legend><div>{[0, 1, 2, 3, 4, 5].map((value) => <button type="button" disabled={wheelBusy} key={value} aria-pressed={types.includes(value)} className={types.includes(value) ? "selected" : ""} onClick={() => toggleType(value)}>Type {value}</button>)}</div></fieldset>
        <label>Source playlist<select disabled={wheelBusy} value={sourcePlaylistId} onChange={(event) => { setSourcePlaylistId(event.target.value); discardQueue(); }}><option value="">All source playlists</option>{playlists.map((playlist) => <option key={playlist.id} value={playlist.id}>{playlist.name}</option>)}</select></label>
        <label>Logical collection<select disabled={wheelBusy} value={collectionId} onChange={(event) => { setCollectionId(event.target.value); discardQueue(); }}><option value="">All logical collections</option>{collections.map((collection) => <option key={collection.id} value={collection.id}>{collection.name}</option>)}</select></label>
        <p className="catalog-note">Not available as Explore filters yet: version, energy, vocal/instrumental, duration, familiarity, or AI signals. Version remains editable while grading a queue song.</p>
      </section>
    </div>

    {error ? <div className="notice error" role="alert">{error}</div> : null}
    {saveMessage ? <div className="notice success" role="status">{saveMessage}</div> : null}
    <section ref={resultsRef} className="explore-results" aria-live="polite">
      {fallbackStyle ? <div className="notice explore-fallback" role="status"><strong>No tracks are tagged “{fallbackStyle}” yet.</strong> Showing tracks that match your other filters instead.</div> : null}
      <div className="explore-results-heading"><div><span>Generated queue</span><h2>{queue ? `${queue.items.length}-track queue` : "Ready when you are"}</h2><p>{queue ? (queueKind === "random" ? `Random 15 queue ready. Chosen from ${queue.onlineCandidateCount} online catalog tracks.` : fallbackStyle ? `${queue.matchedCount} tracks match your remaining filters.` : queue.isAnyMusic ? `Chosen from ${queue.onlineCandidateCount} online catalog tracks.` : `${queue.matchedCount} tracks match every selected filter.`) : "Set the feel with the wheel, then spin."}</p></div><div className="queue-actions"><button type="button" onClick={respin} disabled={wheelBusy}>Re-spin</button><button type="button" className="primary-action" onClick={() => queueTracks[0] && onPlay(queueTracks[0], queueTracks)} disabled={!queueTracks.length || wheelBusy}>Play queue</button><button type="button" onClick={() => void saveQueue()} disabled={!queueTracks.length || saving || wheelBusy}>{saving ? "Saving…" : "Save as collection"}</button></div></div>
      {queue?.emptyReason ? <div className="explore-empty"><strong>No substitutions made.</strong><p>{queue.emptyReason}</p><p>Change a filter or choose Any music to try a broader request yourself.</p></div> : null}
      {queue?.items.length ? <ol className="explore-track-list">{queue.items.map((item) => {
        const track = item.generation;
        const isReviewing = reviewTrackId === track.id || currentTrackId === track.id;
        const annotationState = annotationStates[track.id];
        const annotationBusy = annotationState === "saving";
        return <li key={track.id} className={currentTrackId === track.id ? "explore-now-playing" : ""}>
          <span className="queue-position">{String(item.position + 1).padStart(2, "0")}</span>
          <div className="explore-track-summary"><button type="button" onClick={() => onPlay(track, queueTracks)}>{track.title}</button>{currentTrackId === track.id ? <span className="now-playing-badge">Now playing</span> : null}<small>{track.sourcePlaylistNames.join(" · ") || "Imported source"}</small><p>{item.matchReasons.join(" · ")}</p></div>
          <div className="explore-track-actions"><button type="button" className="queue-play" onClick={() => onPlay(track, queueTracks)} aria-label={`Play ${track.title}`}>Play</button>{!isReviewing ? <button type="button" className="queue-rate" onClick={() => setReviewTrackId(track.id)}>Rate this song</button> : null}</div>
          {isReviewing ? <section className="explore-annotation-panel" aria-label={`Rate ${track.title}`}>
            <div className="explore-annotation-heading"><strong>Rate this song</strong>{currentTrackId === track.id ? <span>Listening now</span> : <button type="button" onClick={() => setReviewTrackId((previous) => previous === track.id ? null : previous)}>Close</button>}</div>
            <fieldset><legend>Rating</legend><div className="rating-controls" role="group" aria-label={`Personal rating for ${track.title}`}>{[1, 2, 3, 4, 5].map((rating) => <button key={rating} type="button" className={`star-toggle ${rating <= (track.personalRating ?? 0) ? "selected" : ""}`} aria-pressed={track.personalRating === rating} aria-label={`${rating} star${rating === 1 ? "" : "s"}`} disabled={annotationBusy} onClick={() => void saveAnnotation(track, { personalRating: rating })}>★</button>)}<button type="button" className="clear-rating" aria-pressed={track.personalRating === null} disabled={annotationBusy} onClick={() => void saveAnnotation(track, { personalRating: null })}>Clear</button></div></fieldset>
            <fieldset><legend>Types</legend><div className="type-controls" role="group" aria-label={`Types for ${track.title}`}>{[0, 1, 2, 3, 4, 5].map((type) => <button key={type} type="button" className={`type-chip type-toggle ${track.types.includes(type) ? "selected" : ""} ${track.seededTypes.includes(type) ? "seeded" : ""}`} aria-pressed={track.types.includes(type)} disabled={annotationBusy} onClick={() => void saveAnnotation(track, { types: track.types.includes(type) ? track.types.filter((value) => value !== type) : [...track.types, type].sort((left, right) => left - right) })}>T{type}</button>)}</div></fieldset>
            <label>Background-to-Stunner<select className="inline-annotation-select" aria-label={`Background-to-Stunner for ${track.title}`} value={track.backgroundToStunner ?? ""} disabled={annotationBusy} onChange={(event) => void saveAnnotation(track, { backgroundToStunner: event.target.value ? Number(event.target.value) : null })}><option value="">Unrated</option><option value="1">1 · Background</option><option value="2">2</option><option value="3">3</option><option value="4">4 · Midpoint</option><option value="5">5</option><option value="6">6</option><option value="7">7 · Stunner</option></select></label>
            <label>Suno version<select className="inline-annotation-select" aria-label={`Suno version for ${track.title}`} value={track.version ?? ""} disabled={annotationBusy} onChange={(event) => void saveAnnotation(track, { version: event.target.value || null })}><option value="">Unknown</option>{["v3", "v3.5", "v4", "v4.5", "v4.5+", "v5", "v5.5"].map((version) => <option key={version} value={version}>{version}</option>)}</select></label>
            {annotationStatusText(annotationState) ? <small className={`annotation-status ${annotationState}`} role="status">{annotationStatusText(annotationState)}</small> : null}
          </section> : null}
        </li>;
      })}</ol> : queue ? null : <div className="explore-placeholder">No queue yet. Choose a style, spin the wheel, or generate a random queue to begin.</div>}
    </section>
  </section>;
}
