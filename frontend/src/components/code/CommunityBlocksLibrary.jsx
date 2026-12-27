import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle, ArrowDownToLine, BookOpen, Code2, Copy,
  ExternalLink, Search, Share2, ShieldAlert, Tag, X,
} from 'lucide-react';
import {
  createCommunityBlock,
  getCommunityBlock,
  listCommunityBlocks,
  listMyCommunityBlocks,
  recordCommunityBlockUse, reportCommunityBlock,
  setCommunityBlockPublished,
  updateCommunityBlock,
} from '../../services/api';
import { useAuth } from '../../context/AuthContext';
import PythonBlockFormModal from './PythonBlockFormModal';

const CATEGORIES = [
  'Data Cleaning',
  'Feature Engineering',
  'Visualization',
  'Modeling',
  'Utilities',
];

export default function CommunityBlocksLibrary({ compact = false, onInsertCode }) {
  const navigate = useNavigate();
  const { user } = useAuth();
  const [blocks, setBlocks] = useState([]);
  const [view, setView] = useState('public');
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('all');
  const [sort, setSort] = useState('recent');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selected, setSelected] = useState(null);
  const [formBlock, setFormBlock] = useState(null);
  const [showForm, setShowForm] = useState(false);
  const [reportTarget, setReportTarget] = useState(null);
  const [reportReason, setReportReason] = useState('');
  const [notice, setNotice] = useState('');
  const [workingId, setWorkingId] = useState(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const result = view === 'mine'
        ? await listMyCommunityBlocks()
        : await listCommunityBlocks({ search, category, sort });
      setBlocks(Array.isArray(result) ? result : []);
    } catch (err) {
      setError(err.message || 'Unable to load community blocks.');
    } finally {
      setLoading(false);
    }
  }, [view, search, category, sort]);

  useEffect(() => {
    const timer = window.setTimeout(reload, compact ? 180 : 120);
    return () => window.clearTimeout(timer);
  }, [reload, compact]);

  const message = (text) => {
    setNotice(text);
    window.setTimeout(() => setNotice(''), 3000);
  };

  const openDetails = async (block) => {
    setWorkingId(block.id);
    try {
      setSelected(await getCommunityBlock(block.id));
    } catch (err) {
      setError(err.message || 'Unable to open this block.');
    } finally {
      setWorkingId(null);
    }
  };

  const insertBlock = async (block) => {
    setWorkingId(block.id);
    try {
      const used = view === 'mine'
        ? (block.code ? block : await getCommunityBlock(block.id))
        : await recordCommunityBlockUse(block.id);
      if (onInsertCode) {
        onInsertCode(used.code);
        setSelected(null);
        message(`Inserted "${used.name}" at the editor cursor.`);
      } else {
        navigate('/app/code', {
          state: {
            communityBlockCode: used.code,
            communityBlockToken: Date.now(),
          },
        });
      }
      if (view !== 'mine') {
        setBlocks((current) => current.map((item) =>
          item.id === used.id ? { ...item, use_count: used.use_count } : item
        ));
      }
      setSelected((current) => current?.id === used.id ? used : current);
    } catch (err) {
      setError(err.message || 'Unable to add this block to Python Studio.');
    } finally {
      setWorkingId(null);
    }
  };

  const copyBlock = async (block) => {
    try {
      const fullBlock = block.code ? block : await getCommunityBlock(block.id);
      await navigator.clipboard.writeText(fullBlock.code);
      message(`Copied "${fullBlock.name}" code.`);
    } catch (err) {
      setError(err.message || 'Unable to copy block code.');
    }
  };

  const saveBlock = async (fields) => {
    if (formBlock) {
      await updateCommunityBlock(formBlock.id, fields, user || {});
      message('Block updated.');
    } else {
      await createCommunityBlock(fields, user || {});
      message('Draft saved. Publish it from My Blocks when ready.');
    }
    await reload();
  };

  const togglePublished = async (block) => {
    setWorkingId(block.id);
    try {
      const updated = await setCommunityBlockPublished(block.id, !block.published);
      message(updated.published ? 'Block published to the community.' : 'Block unpublished.');
      await reload();
    } catch (err) {
      setError(err.message || 'Unable to update publishing status.');
    } finally {
      setWorkingId(null);
    }
  };

  const submitReport = async (event) => {
    event.preventDefault();
    if (!reportTarget) return;
    setWorkingId(reportTarget.id);
    try {
      await reportCommunityBlock(reportTarget.id, reportReason);
      setReportTarget(null);
      setReportReason('');
      message('Report submitted for review.');
    } catch (err) {
      setError(err.message || 'Unable to submit report.');
    } finally {
      setWorkingId(null);
    }
  };

  const handleDragStart = (event, block) => {
    event.dataTransfer.effectAllowed = 'copy';
    event.dataTransfer.setData('application/x-flowml-python-block', block.id);
    event.dataTransfer.setData('text/plain', block.code || '');
  };

  const Card = ({ block }) => (
    <article
      draggable
      onDragStart={(event) => handleDragStart(event, block)}
      title="Drag this block to the Python Studio editor"
      className={`rounded-xl border border-slate-200 bg-white p-4 shadow-sm transition hover:border-violet-300 hover:shadow-md ${
        compact ? 'cursor-grab active:cursor-grabbing' : ''
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <span className="rounded-full bg-violet-50 px-2 py-1 text-[10px] font-semibold text-violet-700">{block.category}</span>
          <h3 className="mt-2 truncate text-sm font-bold text-slate-900">{block.name}</h3>
        </div>
        <span className="shrink-0 rounded-md bg-slate-100 px-2 py-1 text-[10px] font-semibold text-slate-500">v{block.version}</span>
      </div>
      <p className="mt-2 line-clamp-2 min-h-8 text-xs leading-relaxed text-slate-600">
        {block.description || 'No description provided.'}
      </p>
      <div className="mt-3 flex items-center gap-2">
        {block.author_avatar_url ? (
          <img src={block.author_avatar_url} alt="" referrerPolicy="no-referrer" className="h-6 w-6 rounded-full object-cover" />
        ) : (
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-gradient-to-tr from-violet-600 to-indigo-600 text-[9px] font-bold text-white">
            {(block.author_name || 'U').slice(0, 1).toUpperCase()}
          </span>
        )}
        <span className="min-w-0 truncate text-[11px] font-semibold text-slate-600">{block.author_name || 'FlowML user'}</span>
        {view === 'public' && (
          <span className="ml-auto shrink-0 text-[10px] text-slate-400">{block.use_count || 0} uses</span>
        )}
      </div>
      {block.tags?.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1">
          {block.tags.slice(0, 4).map((tag) => (
            <span key={tag} className="rounded bg-slate-100 px-1.5 py-0.5 text-[9px] text-slate-500">#{tag}</span>
          ))}
        </div>
      )}
      <div className="mt-4 flex flex-wrap gap-1.5 border-t border-slate-100 pt-3">
        <button type="button" onClick={() => openDetails(block)} className="rounded-lg bg-slate-100 px-2.5 py-1.5 text-[10px] font-semibold text-slate-700 hover:bg-slate-200">
          View code
        </button>
        {view === 'mine' ? (
          <>
            <button type="button" onClick={() => { setFormBlock(block); setShowForm(true); }} className="rounded-lg bg-violet-50 px-2.5 py-1.5 text-[10px] font-semibold text-violet-700 hover:bg-violet-100">Edit</button>
            <button type="button" disabled={workingId === block.id} onClick={() => togglePublished(block)} className={`rounded-lg px-2.5 py-1.5 text-[10px] font-semibold disabled:opacity-50 ${block.published ? 'bg-amber-50 text-amber-700 hover:bg-amber-100' : 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100'}`}>
              {block.published ? 'Unpublish' : 'Publish'}
            </button>
          </>
        ) : (
          <button type="button" disabled={workingId === block.id} onClick={() => insertBlock(block)} className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1.5 text-[10px] font-bold text-white hover:bg-violet-700 disabled:opacity-50">
            <ArrowDownToLine className="h-3 w-3" /> {onInsertCode ? 'Insert code' : 'Add to Studio'}
          </button>
        )}
      </div>
    </article>
  );

  return (
    <div className={compact ? 'flex h-full min-h-0 flex-col bg-slate-50' : 'mx-auto max-w-7xl space-y-5 pb-10'}>
      {!compact && (
        <header className="rounded-2xl bg-gradient-to-br from-slate-900 via-indigo-950 to-slate-900 p-6 text-white shadow-lg sm:p-8">
          <div className="flex flex-col justify-between gap-5 sm:flex-row sm:items-center">
            <div>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-400/20 bg-indigo-400/10 px-3 py-1 text-[10px] font-semibold text-indigo-200">
                <Share2 className="h-3.5 w-3.5" /> Community Library
              </span>
              <h1 className="mt-3 text-2xl font-extrabold tracking-tight sm:text-3xl">Community Python Blocks</h1>
              <p className="mt-2 max-w-2xl text-xs leading-relaxed text-slate-300">
                Discover reusable code shared by FlowML users. Review every block before inserting it; blocks are never run automatically.
              </p>
            </div>
            <button
              type="button"
              onClick={() => navigate('/app/code', { state: { openCreateBlock: true } })}
              className="inline-flex shrink-0 items-center justify-center gap-2 rounded-xl bg-violet-600 px-4 py-3 text-xs font-bold text-white shadow-lg hover:bg-violet-500"
            >
              <Code2 className="h-4 w-4" /> Create in Python Studio
            </button>
          </div>
        </header>
      )}

      <div className={compact ? 'border-b border-slate-200 bg-white p-3' : 'rounded-2xl border border-slate-200 bg-white p-4 shadow-sm'}>
        <div className="flex gap-2">
          <button type="button" onClick={() => setView('public')} className={`rounded-lg px-3 py-2 text-[11px] font-bold ${view === 'public' ? 'bg-violet-600 text-white' : 'bg-slate-100 text-slate-600'}`}>Explore</button>
          <button type="button" onClick={() => setView('mine')} className={`rounded-lg px-3 py-2 text-[11px] font-bold ${view === 'mine' ? 'bg-violet-600 text-white' : 'bg-slate-100 text-slate-600'}`}>My blocks</button>
        </div>
        {view === 'public' && (
          <div className={`mt-3 flex gap-2 ${compact ? 'flex-col' : 'flex-col md:flex-row'}`}>
            <label className="relative min-w-0 flex-1">
              <Search className="absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search blocks, authors, or tags…" className="w-full rounded-lg border border-slate-200 py-2 pl-9 pr-3 text-xs outline-none focus:border-violet-400" />
            </label>
            <select value={category} onChange={(event) => setCategory(event.target.value)} aria-label="Filter by category" className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700">
              <option value="all">All categories</option>
              {CATEGORIES.map((item) => <option key={item}>{item}</option>)}
            </select>
            <select value={sort} onChange={(event) => setSort(event.target.value)} aria-label="Sort blocks" className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700">
              <option value="recent">Recently published</option>
              <option value="popular">Popular</option>
            </select>
          </div>
        )}
      </div>

      {notice && <p role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-semibold text-emerald-700">{notice}</p>}
      {error && <div role="alert" className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-700"><span>{error}</span><button type="button" onClick={() => setError('')} aria-label="Dismiss error"><X className="h-4 w-4" /></button></div>}

      <div className={compact ? 'min-h-0 flex-1 overflow-y-auto p-3' : ''}>
        {loading ? (
          <div className="py-12 text-center text-xs text-slate-500">Loading community blocks…</div>
        ) : blocks.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-300 bg-white px-5 py-10 text-center">
            <BookOpen className="mx-auto h-8 w-8 text-violet-500" />
            <p className="mt-3 text-sm font-bold text-slate-800">{view === 'mine' ? 'No blocks created yet' : 'No blocks match your search'}</p>
            <p className="mt-1 text-xs text-slate-500">{view === 'mine' ? 'Save reusable code from Python Studio, then publish it here.' : 'Try another search or category.'}</p>
            {view === 'mine' && <button type="button" onClick={() => navigate('/app/code', { state: { openCreateBlock: true } })} className="mt-4 rounded-lg bg-violet-600 px-4 py-2 text-xs font-bold text-white">Open Python Studio</button>}
          </div>
        ) : (
          <div className={compact ? 'grid grid-cols-1 gap-3' : 'grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3'}>
            {blocks.map((block) => <Card key={block.id} block={block} />)}
          </div>
        )}
      </div>

      {selected && (
        <div className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-950/65 p-4 backdrop-blur-sm" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelected(null); }}>
          <section role="dialog" aria-modal="true" aria-label={`${selected.name} details`} className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
            <header className="flex items-start justify-between gap-4 border-b border-slate-200 p-5">
              <div>
                <span className="rounded-full bg-violet-50 px-2.5 py-1 text-[10px] font-semibold text-violet-700">{selected.category}</span>
                <h2 className="mt-2 text-xl font-bold text-slate-900">{selected.name}</h2>
                <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-slate-600">{selected.description || 'No description provided.'}</p>
                <div className="mt-3 flex items-center gap-2 text-[11px] text-slate-500">
                  <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-violet-600 text-[9px] font-bold text-white">{(selected.author_name || 'U').slice(0, 1).toUpperCase()}</span>
                  Created by <strong className="text-slate-700">{selected.author_name || 'FlowML user'}</strong> · v{selected.version} · {selected.use_count || 0} uses
                </div>
              </div>
              <button type="button" onClick={() => setSelected(null)} aria-label="Close details" className="rounded-lg p-2 text-slate-500 hover:bg-slate-100"><X className="h-4 w-4" /></button>
            </header>
            <div className="min-h-0 flex-1 overflow-auto p-5">
              {selected.tags?.length > 0 && <div className="mb-3 flex flex-wrap gap-1.5">{selected.tags.map((tag) => <span key={tag} className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-1 text-[10px] text-slate-600"><Tag className="h-3 w-3" />{tag}</span>)}</div>}
              <pre className="max-h-[50vh] overflow-auto rounded-xl bg-slate-950 p-4 font-mono text-xs leading-relaxed text-emerald-200"><code>{selected.code}</code></pre>
              <p className="mt-2 flex items-center gap-1 text-[10px] text-amber-700"><AlertTriangle className="h-3 w-3" /> Community code is untrusted. Review it before running in the sandbox.</p>
            </div>
            <footer className="flex flex-wrap justify-between gap-2 border-t border-slate-200 p-4">
              {view === 'public' && <button type="button" onClick={() => setReportTarget(selected)} className="inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-[11px] font-semibold text-rose-600 hover:bg-rose-50"><ShieldAlert className="h-3.5 w-3.5" /> Report block</button>}
              <div className="flex flex-wrap gap-2">
                <button type="button" onClick={() => copyBlock(selected)} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-2 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"><Copy className="h-3.5 w-3.5" /> Copy code</button>
                {view === 'mine' ? (
                  <button type="button" onClick={() => insertBlock(selected)} className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3 py-2 text-[11px] font-bold text-white hover:bg-violet-700"><ExternalLink className="h-3.5 w-3.5" /> Open in Studio</button>
                ) : (
                  <button type="button" onClick={() => insertBlock(selected)} className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3 py-2 text-[11px] font-bold text-white hover:bg-violet-700"><ArrowDownToLine className="h-3.5 w-3.5" /> {onInsertCode ? 'Insert Code' : 'Add to Studio'}</button>
                )}
              </div>
            </footer>
          </section>
        </div>
      )}

      {reportTarget && (
        <div className="fixed inset-0 z-[80] flex items-center justify-center bg-slate-950/65 p-4">
          <form onSubmit={submitReport} className="w-full max-w-md space-y-3 rounded-2xl bg-white p-5 shadow-2xl">
            <div className="flex items-center justify-between"><h2 className="text-sm font-bold text-slate-900">Report “{reportTarget.name}”</h2><button type="button" onClick={() => setReportTarget(null)} aria-label="Close report form"><X className="h-4 w-4" /></button></div>
            <label className="block text-xs font-semibold text-slate-700">Why should this block be reviewed?
              <textarea required minLength={5} maxLength={500} value={reportReason} onChange={(event) => setReportReason(event.target.value)} rows={4} className="mt-1.5 w-full rounded-lg border border-slate-200 p-3 text-xs outline-none focus:border-violet-500" />
            </label>
            <div className="flex justify-end gap-2"><button type="button" onClick={() => setReportTarget(null)} className="rounded-lg px-3 py-2 text-xs text-slate-600">Cancel</button><button disabled={workingId === reportTarget.id} className="rounded-lg bg-rose-600 px-3 py-2 text-xs font-bold text-white disabled:opacity-50">Submit report</button></div>
          </form>
        </div>
      )}

      {showForm && (
        <PythonBlockFormModal
          key={formBlock?.id || 'new-community-block'}
          initialBlock={formBlock}
          currentCode=""
          onClose={() => { setShowForm(false); setFormBlock(null); }}
          onSave={saveBlock}
        />
      )}
    </div>
  );
}
