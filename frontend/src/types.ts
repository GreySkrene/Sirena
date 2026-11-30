export type Availability = "online" | "offline" | "missing" | "unknown";

export interface SourcePlaylist {
  id: string;
  name: string;
  trackCount: number | null;
  localFolder: string | null;
  sunoUrl: string | null;
  /** Locally assigned defaults; these never change the imported playlist. */
  styles: string[];
  styleAssignments: SourcePlaylistStyleAssignment[];
  styleRevision: number;
}

export interface SourcePlaylistStyleAssignment {
  id: string;
  value: string;
  source: string | null;
  provenance: string | null;
  createdAt: string | null;
}

/** A style supplied by a source playlist instead of directly tagged on the song. */
export interface InheritedStyle {
  value: string;
  sourcePlaylistId: string | null;
  sourcePlaylistName: string | null;
  source: string | null;
  provenance: string | null;
}

export interface Track {
  id: string;
  title: string;
  /** Direct Suno song page when the catalog has a URL or a canonical Suno UUID. */
  sunoUrl: string | null;
  durationSeconds: number | null;
  artist: string | null;
  availability: Availability;
  personalRating: number | null;
  types: number[];
  seededTypes: number[];
  annotationRevision: number;
  backgroundToStunner: number | null;
  notes: string | null;
  /** Direct song styles, editable on the generation itself. */
  styles: string[];
  /** Provenance-bearing playlist defaults; never sent by a song update. */
  inheritedStyles: InheritedStyle[];
  /** Direct plus inherited styles, for filtering and display only. */
  effectiveStyles: string[];
  primaryStyle: string | null;
  moods: string[];
  issues: string[];
  sourcePlaylistIds: string[];
  sourcePlaylistNames: string[];
  version: string | null;
  versionSource: string | null;
  versionConfidence: string | null;
  versionExplanation: string | null;
}

export type OrganizeMode = "discovery" | "cleanup" | "rediscovery" | "balanced" | "focused";
export type OrganizeItemState = "pending" | "completed" | "skipped";

export interface OrganizeFilters {
  personalRatings?: number[];
  types?: number[];
  backgroundToStunner?: number[];
  tagKind?: "style" | "mood" | "issue";
  tags?: string[];
  hasNotes?: boolean;
}

export interface OrganizeBatchItem {
  position: number;
  state: OrganizeItemState;
  generation: Track;
}

export interface OrganizeBatch {
  id: string;
  mode: OrganizeMode;
  size: number;
  filters: OrganizeFilters | null;
  status: "active" | "completed";
  createdAt: string | null;
  completedAt: string | null;
  items: OrganizeBatchItem[];
}

export interface AnnotationHistoryEvent {
  id: string;
  revision: number;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  action: "edit" | "undo";
  undoneRevision: number | null;
  summary: string;
  createdAt: string | null;
}

export type RepeatMode = "off" | "all" | "one";

export interface PlayerSnapshot {
  queue: Track[];
  currentIndex: number;
  position: number;
  volume: number;
  repeat: RepeatMode;
  shuffle: boolean;
  history: Track[];
}

export interface DurabilityStatus {
  backupRetentionCount: number;
  latestBackup: string | null;
  latestExport: string | null;
}

export interface DurabilityArtifact {
  filename: string;
  createdAt: string | null;
}

export interface DurabilitySnapshot {
  backup: DurabilityArtifact;
  export: DurabilityArtifact;
}

export interface CollectionLineage {
  id: string;
  relatedCollectionId: string;
  relation: "derived_from" | "merged_into" | "replaced_by";
}

export interface CollectionMember {
  position: number;
  generation: Track;
}

/** A user-owned logical list.  It references catalog generations; it never owns audio files. */
export interface Collection {
  id: string;
  name: string;
  description: string | null;
  purpose: string | null;
  parentCollectionId: string | null;
  aliases: string[];
  lineage: CollectionLineage[];
  archivedAt: string | null;
  revision: number;
  memberCount: number;
  createdAt: string | null;
  updatedAt: string | null;
  members?: CollectionMember[];
}

/** Filters accepted by the read-only, deterministic Explore queue endpoint. */
export interface ExploreFilters {
  styles?: string[];
  personalRatingFloor?: number;
  backgroundToStunner?: { min: number; max: number };
  types?: number[];
  sourcePlaylistId?: string;
  collectionId?: string;
}

export interface ExploreQueueItem {
  position: number;
  matchScore: number;
  matchReasons: string[];
  generation: Track;
}

export interface ExploreQueue {
  seed: string;
  size: number;
  filters: ExploreFilters | null;
  isAnyMusic: boolean;
  onlineCandidateCount: number;
  matchedCount: number;
  emptyReason: string | null;
  items: ExploreQueueItem[];
}
