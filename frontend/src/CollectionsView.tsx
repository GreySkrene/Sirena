import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  ApiError, addCollectionMember, createCollection, getCollection, getCollections, getGenerations,
  removeCollectionMember, reorderCollectionMembers, setCollectionArchived, updateCollection,
} from "./api";
import type { Collection, Track } from "./types";

export function collectionAliases(value: string): string[] {
  const seen = new Set<string>();
  return value.split(",").map((item) => item.trim()).filter((item) => {
    const key = item.toLocaleLowerCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

interface CollectionDraft {
  name: string;
  description: string;
  purpose: string;
  parentCollectionId: string;
  aliases: string;
}

function draftFor(collection: Collection | null): CollectionDraft {
  return {
    name: collection?.name ?? "",
    description: collection?.description ?? "",
    purpose: collection?.purpose ?? "",
    parentCollectionId: collection?.parentCollectionId ?? "",
    aliases: collection?.aliases.join(", ") ?? "",
  };
}

function messageFor(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

export function CollectionsView({ active, onPlay }: { active: boolean; onPlay: (track: Track, queue?: Track[]) => void }) {
  const [collections, setCollections] = useState<Collection[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<Collection | null>(null);
  const [draft, setDraft] = useState<CollectionDraft>(() => draftFor(null));
  const [includeArchived, setIncludeArchived] = useState(false);
  const [search, setSearch] = useState("");
  const [candidates, setCandidates] = useState<Track[]>([]);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function refreshList(showArchived = includeArchived) {
    const next = await getCollections(showArchived);
    setCollections(next);
    return next;
  }

  async function refreshDetail(id: string) {
    const next = await getCollection(id);
    setDetail(next);
    setDraft(draftFor(next));
    return next;
  }

  useEffect(() => {
    if (!active) return;
    setError(null);
    void refreshList().catch((reason) => setError(`Could not load collections: ${messageFor(reason, "request failed")}`));
  }, [active, includeArchived]);

  useEffect(() => {
    if (!active || !selectedId) return;
    setBusy(true);
    setError(null);
    void refreshDetail(selectedId)
      .catch((reason) => setError(`Could not load this collection: ${messageFor(reason, "request failed")}`))
      .finally(() => setBusy(false));
  }, [active, selectedId]);

  useEffect(() => {
    if (!active) return;
    const term = search.trim();
    if (!term) { setCandidates([]); return; }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      getGenerations({ search: term, pageSize: 10 }).then((result) => {
        if (!cancelled) setCandidates(result.items);
      }).catch((reason) => {
        if (!cancelled) setError(`Could not search catalog generations: ${messageFor(reason, "request failed")}`);
      });
    }, 180);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [active, search]);

  const parentOptions = useMemo(() => collections.filter((item) => item.id !== detail?.id && !item.archivedAt), [collections, detail?.id]);
  const memberIds = useMemo(() => detail?.members?.map((member) => member.generation.id) ?? [], [detail]);

  function selectCollection(id: string) {
    setSelectedId(id);
    setDetail(null);
    setStatus(null);
    setError(null);
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !draft.name.trim()) return;
    setBusy(true); setError(null); setStatus(null);
    try {
      const created = await createCollection({
        name: draft.name.trim(), description: draft.description.trim() || null, purpose: draft.purpose.trim() || null,
        parentCollectionId: draft.parentCollectionId || null, aliases: collectionAliases(draft.aliases),
      });
      await refreshList();
      setSelectedId(created.id);
      setDetail(created);
      setDraft(draftFor(created));
      setStatus("Collection created. It stores catalog references only; no audio was copied.");
    } catch (reason) { setError(`Could not create collection: ${messageFor(reason, "request failed")}`); }
    finally { setBusy(false); }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!detail || busy || !draft.name.trim()) return;
    setBusy(true); setError(null); setStatus(null);
    try {
      const updated = await updateCollection(detail.id, {
        expectedRevision: detail.revision, name: draft.name.trim(), description: draft.description.trim() || null,
        purpose: draft.purpose.trim() || null, parentCollectionId: draft.parentCollectionId || null,
        aliases: collectionAliases(draft.aliases),
      });
      setDetail(updated); setDraft(draftFor(updated)); await refreshList(); setStatus("Collection details saved.");
    } catch (reason) { await handleMutationFailure(reason); }
    finally { setBusy(false); }
  }

  async function handleMutationFailure(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 409 && selectedId) {
      try { await refreshDetail(selectedId); } catch { /* Preserve the conflict message even if reload also fails. */ }
      setError("Conflict: this collection changed elsewhere. The latest saved version was reloaded.");
      return;
    }
    setError(messageFor(reason, "The collection could not be updated."));
  }

  async function changeArchiveState() {
    if (!detail || busy) return;
    setBusy(true); setError(null); setStatus(null);
    try {
      const updated = await setCollectionArchived(detail.id, detail.revision, !detail.archivedAt);
      setDetail(updated); setDraft(draftFor(updated)); await refreshList();
      setStatus(updated.archivedAt ? "Collection archived. Its references and history were kept." : "Collection restored.");
    } catch (reason) { await handleMutationFailure(reason); }
    finally { setBusy(false); }
  }

  async function addMember(track: Track) {
    if (!detail || busy) return;
    setBusy(true); setError(null); setStatus(null);
    try {
      const updated = await addCollectionMember(detail.id, track.id, detail.revision);
      setDetail(updated); setSearch(""); setCandidates([]); await refreshList(); setStatus(`Added “${track.title}” as a catalog reference.`);
    } catch (reason) { await handleMutationFailure(reason); }
    finally { setBusy(false); }
  }

  async function removeMember(track: Track) {
    if (!detail || busy) return;
    setBusy(true); setError(null); setStatus(null);
    try {
      const updated = await removeCollectionMember(detail.id, track.id, detail.revision);
      setDetail(updated); await refreshList(); setStatus(`Removed “${track.title}” from this collection.`);
    } catch (reason) { await handleMutationFailure(reason); }
    finally { setBusy(false); }
  }

  async function moveMember(index: number, direction: -1 | 1) {
    if (!detail || busy || !detail.members) return;
    const destination = index + direction;
    if (destination < 0 || destination >= detail.members.length) return;
    const ids = [...memberIds]; [ids[index], ids[destination]] = [ids[destination], ids[index]];
    setBusy(true); setError(null); setStatus(null);
    try {
      const updated = await reorderCollectionMembers(detail.id, ids, detail.revision);
      setDetail(updated); setStatus("Member order saved.");
    } catch (reason) { await handleMutationFailure(reason); }
    finally { setBusy(false); }
  }

  return <section className={`collections-view ${active ? "" : "view-hidden"}`} aria-hidden={!active}>
    <header className="collections-header">
      <div><p className="eyebrow">Logical collections</p><h1>Your editable listening lists</h1><p className="muted">Source playlists stay immutable. Collections hold ordered catalog references, never duplicate audio files.</p></div>
      <label className="archived-toggle"><input type="checkbox" checked={includeArchived} onChange={(event) => setIncludeArchived(event.target.checked)} /> Show archived</label>
    </header>
    {error ? <div className="notice error" role="alert">{error}</div> : null}
    {status ? <div className="notice success" role="status">{status}</div> : null}
    <div className="collections-workspace">
      <aside className="collection-list-panel" aria-label="Editable collections">
        <div className="collection-list-heading"><strong>Collections</strong><button type="button" onClick={() => { setSelectedId(null); setDetail(null); setDraft(draftFor(null)); setStatus(null); setError(null); }}>New collection</button></div>
        <div className="collection-list">
          {collections.map((collection) => <button type="button" key={collection.id} onClick={() => selectCollection(collection.id)} className={collection.id === selectedId ? "selected" : ""}>
            <span>{collection.name}{collection.archivedAt ? <em>Archived</em> : null}</span><small>{collection.memberCount} member{collection.memberCount === 1 ? "" : "s"}</small>
          </button>)}
          {!collections.length ? <p className="muted small-copy">No collections yet. Create one for an editable, audio-free list.</p> : null}
        </div>
      </aside>
      <div className="collection-editor">
        {!selectedId ? <form className="collection-form" onSubmit={create}>
          <div className="collection-editor-heading"><div><p className="eyebrow">New collection</p><h2>Make a logical listening list</h2></div></div>
          <CollectionFields draft={draft} setDraft={setDraft} parentOptions={parentOptions} disabled={busy} />
          <div className="collection-actions"><button className="primary-action" type="submit" disabled={busy || !draft.name.trim()}>{busy ? "Creating…" : "Create collection"}</button></div>
        </form> : detail ? <>
          <form className="collection-form" onSubmit={save}>
            <div className="collection-editor-heading"><div><p className="eyebrow">{detail.archivedAt ? "Archived collection" : "Editable collection"}</p><h2>{detail.name}</h2><small>Revision {detail.revision} · {detail.memberCount} ordered member{detail.memberCount === 1 ? "" : "s"}</small></div><button type="button" className="subtle-action" disabled={busy} onClick={() => void changeArchiveState()}>{detail.archivedAt ? "Unarchive" : "Archive"}</button></div>
            <CollectionFields draft={draft} setDraft={setDraft} parentOptions={parentOptions} disabled={busy || Boolean(detail.archivedAt)} />
            <div className="collection-actions"><button className="primary-action" type="submit" disabled={busy || Boolean(detail.archivedAt) || !draft.name.trim()}>{busy ? "Saving…" : "Save details"}</button>{detail.archivedAt ? <span className="muted">Unarchive to edit metadata or members.</span> : null}</div>
          </form>
          <section className="collection-members">
            <div className="collection-section-heading"><div><p className="eyebrow">Ordered members</p><h2>Catalog references</h2></div><small>No source media is moved or copied.</small></div>
            {!detail.archivedAt ? <div className="member-search"><input className="search-input" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search catalog to add a generation…" aria-label="Search catalog generations" />{candidates.length ? <div className="member-candidates">{candidates.map((track) => <button type="button" key={track.id} disabled={busy || memberIds.includes(track.id)} onClick={() => void addMember(track)}><span>{track.title}<small>{track.artist ?? track.sourcePlaylistNames[0] ?? "Catalog generation"}</small></span><em>{memberIds.includes(track.id) ? "Added" : "Add"}</em></button>)}</div> : null}</div> : null}
            <ol className="collection-members-list">
              {detail.members?.map((member, index) => <li key={member.generation.id}>
                <span className="member-position">{index + 1}</span><div><button type="button" className="member-title" onClick={() => onPlay(member.generation, detail.members?.map((item) => item.generation))}>{member.generation.title}</button><small>{member.generation.artist ?? (member.generation.sourcePlaylistNames.join(", ") || "Catalog generation")} · {member.generation.availability}</small></div>
                {!detail.archivedAt ? <div className="member-actions"><button type="button" disabled={busy || index === 0} onClick={() => void moveMember(index, -1)} aria-label={`Move ${member.generation.title} up`}>↑</button><button type="button" disabled={busy || index === (detail.members?.length ?? 1) - 1} onClick={() => void moveMember(index, 1)} aria-label={`Move ${member.generation.title} down`}>↓</button><button type="button" disabled={busy} onClick={() => void removeMember(member.generation)}>Remove</button></div> : null}
              </li>)}
              {!busy && !detail.members?.length ? <li className="empty-members">No members yet. Search the catalog above to add references.</li> : null}
            </ol>
          </section>
        </> : <p className="muted">Loading collection…</p>}
      </div>
    </div>
  </section>;
}

function CollectionFields({ draft, setDraft, parentOptions, disabled }: { draft: CollectionDraft; setDraft: (next: CollectionDraft) => void; parentOptions: Collection[]; disabled: boolean }) {
  const update = (field: keyof CollectionDraft, value: string) => setDraft({ ...draft, [field]: value });
  return <div className="collection-fields">
    <label>Name<input value={draft.name} disabled={disabled} onChange={(event) => update("name", event.target.value)} required maxLength={255} /></label>
    <label>Parent collection<select value={draft.parentCollectionId} disabled={disabled} onChange={(event) => update("parentCollectionId", event.target.value)}><option value="">No parent</option>{parentOptions.map((collection) => <option key={collection.id} value={collection.id}>{collection.name}</option>)}</select></label>
    <label>Purpose<input value={draft.purpose} disabled={disabled} onChange={(event) => update("purpose", event.target.value)} maxLength={1000} placeholder="Why this list exists" /></label>
    <label>Aliases<small>Comma-separated alternate names</small><input value={draft.aliases} disabled={disabled} onChange={(event) => update("aliases", event.target.value)} placeholder="Late-night, headphones" /></label>
    <label className="wide">Description<textarea value={draft.description} disabled={disabled} onChange={(event) => update("description", event.target.value)} maxLength={4000} placeholder="A note about this collection…" /></label>
  </div>;
}
