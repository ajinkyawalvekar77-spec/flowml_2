import React, { useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { Eye, Save, X } from 'lucide-react';

const CATEGORIES = [
  'Data Cleaning',
  'Feature Engineering',
  'Visualization',
  'Modeling',
  'Utilities',
];

export default function PythonBlockFormModal({ initialBlock, currentCode, onClose, onSave }) {
  const [form, setForm] = useState({
    name: initialBlock?.name || '',
    description: initialBlock?.description || '',
    code: initialBlock?.code ?? currentCode ?? '',
    category: initialBlock?.category || 'Utilities',
    tags: (initialBlock?.tags || []).join(', '),
  });
  const [preview, setPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const update = (field, value) => setForm((previous) => ({ ...previous, [field]: value }));

  const submit = async (event) => {
    event.preventDefault();
    setSaving(true);
    setError('');
    try {
      await onSave({
        name: form.name.trim(),
        description: form.description.trim(),
        code: form.code,
        category: form.category,
        tags: form.tags.split(',').map((tag) => tag.trim()).filter(Boolean),
      });
      onClose();
    } catch (err) {
      setError(err.message || 'Unable to save this block.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <AnimatePresence>
      <div className="fixed inset-0 z-[70] flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-sm">
        <motion.form
          initial={{ opacity: 0, y: 12, scale: 0.98 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: 12, scale: 0.98 }}
          onSubmit={submit}
          className="flex max-h-[92vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        >
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
            <div>
              <h2 className="text-base font-bold text-slate-900">{initialBlock ? 'Edit Python Block' : 'Create Python Block'}</h2>
              <p className="mt-1 text-xs text-slate-500">Code is validated, but never executed when you save or publish it.</p>
            </div>
            <button type="button" onClick={onClose} aria-label="Close" className="rounded-lg p-2 text-slate-500 hover:bg-slate-100">
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="grid min-h-0 gap-4 overflow-y-auto p-5 md:grid-cols-2">
            <div className="space-y-3">
              <label className="block text-xs font-semibold text-slate-700">
                Block name
                <input
                  required
                  maxLength={80}
                  value={form.name}
                  onChange={(event) => update('name', event.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-violet-500"
                  placeholder="e.g. Median imputation"
                />
              </label>
              <label className="block text-xs font-semibold text-slate-700">
                Description
                <textarea
                  maxLength={500}
                  rows={3}
                  value={form.description}
                  onChange={(event) => update('description', event.target.value)}
                  className="mt-1.5 w-full resize-y rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-violet-500"
                  placeholder="What does this block help with?"
                />
              </label>
              <label className="block text-xs font-semibold text-slate-700">
                Category
                <select
                  value={form.category}
                  onChange={(event) => update('category', event.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-violet-500"
                >
                  {CATEGORIES.map((category) => <option key={category}>{category}</option>)}
                </select>
              </label>
              <label className="block text-xs font-semibold text-slate-700">
                Tags <span className="font-normal text-slate-400">(comma separated)</span>
                <input
                  value={form.tags}
                  onChange={(event) => update('tags', event.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-violet-500"
                  placeholder="pandas, missing-values"
                />
              </label>
              <label className="block text-xs font-semibold text-slate-700">
                Python code
                <textarea
                  required
                  maxLength={20000}
                  rows={12}
                  value={form.code}
                  onChange={(event) => update('code', event.target.value)}
                  spellCheck={false}
                  className="mt-1.5 w-full resize-y rounded-lg border border-slate-200 bg-slate-950 px-3 py-2 font-mono text-xs leading-5 text-slate-100 outline-none focus:border-violet-500"
                />
              </label>
            </div>

            <section className="flex min-h-64 flex-col rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold text-slate-800">Preview</h3>
                <button
                  type="button"
                  onClick={() => setPreview((shown) => !shown)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-semibold text-slate-600 hover:border-violet-300"
                >
                  <Eye className="h-3.5 w-3.5" /> {preview ? 'Hide code' : 'Preview code'}
                </button>
              </div>
              <div className="mt-4">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-full bg-violet-100 px-2.5 py-1 text-[10px] font-semibold text-violet-700">
                    {form.category}
                  </span>
                  {initialBlock && (
                    <span className="text-[10px] font-semibold text-slate-500">Current version v{initialBlock.version}</span>
                  )}
                </div>
                <h4 className="mt-3 text-lg font-bold text-slate-900">{form.name || 'Untitled block'}</h4>
                <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-slate-600">
                  {form.description || 'Add a short description to help others discover this block.'}
                </p>
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {form.tags.split(',').map((tag) => tag.trim()).filter(Boolean).map((tag) => (
                    <span key={tag} className="rounded bg-slate-200 px-2 py-0.5 text-[10px] text-slate-600">#{tag}</span>
                  ))}
                </div>
              </div>
              {preview && (
                <pre className="mt-4 max-h-64 overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-emerald-200">
                  {form.code || '# Python code preview'}
                </pre>
              )}
            </section>
          </div>

          <div className="flex flex-col gap-3 border-t border-slate-200 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <p role="alert" className="min-h-4 text-xs text-rose-600">{error}</p>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={onClose} className="rounded-lg px-4 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-100">Cancel</button>
              <button
                type="submit"
                disabled={saving || !form.code.trim()}
                className="inline-flex items-center gap-2 rounded-lg bg-violet-600 px-4 py-2 text-xs font-bold text-white hover:bg-violet-700 disabled:opacity-50"
              >
                <Save className="h-3.5 w-3.5" /> {saving ? 'Saving…' : initialBlock ? 'Save changes' : 'Save draft'}
              </button>
            </div>
          </div>
        </motion.form>
      </div>
    </AnimatePresence>
  );
}
