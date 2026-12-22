import React, { useState } from 'react';
import { Bot, Loader2, Sparkles } from 'lucide-react';
import { useVaultStore, describeError } from '@/store/useVaultStore';
import { AiInvestigation, fetchAiInvestigation } from '@/services/apiClient';

/**
 * Asks the backend to explain one window (GET /api/ai-investigate?window_id=N).
 * The backend uses a local LLM when available and a rule-based explanation
 * otherwise; we show which one answered so nobody mistakes rules for AI.
 */
export const AiInvestigationPanel: React.FC<{ windowId: number }> = ({ windowId }) => {
  const dataMode = useVaultStore((s) => s.dataMode);
  const session = useVaultStore((s) => s.session);
  const llmAvailable = useVaultStore((s) => s.llmAvailable);
  const setSignInOpen = useVaultStore((s) => s.setSignInOpen);

  const [result, setResult] = useState<AiInvestigation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const run = async () => {
    setLoading(true);
    setError(null);
    try {
      setResult(await fetchAiInvestigation(windowId));
    } catch (err) {
      setResult(null);
      setError(describeError(err, 'Investigation failed'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <section
      aria-labelledby={`ai-investigation-${windowId}`}
      className="p-3 rounded-xl bg-purple-500/5 border border-purple-500/20 space-y-2 text-xs"
    >
      <div className="flex items-center justify-between gap-2">
        <h4
          id={`ai-investigation-${windowId}`}
          className="flex items-center space-x-1.5 font-heading font-bold uppercase tracking-wider text-purple-300 text-[11px]"
        >
          <Bot className="w-3.5 h-3.5" aria-hidden="true" />
          <span>AI Investigation</span>
        </h4>
        {dataMode === 'live' && session && (
          <button
            type="button"
            onClick={run}
            disabled={loading}
            className="inline-flex items-center space-x-1 px-2 py-1 rounded-lg bg-purple-500/15 hover:bg-purple-500/25 text-purple-200 border border-purple-500/30 font-mono text-[10px] uppercase tracking-wider disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-purple-300"
          >
            {loading ? <Loader2 className="w-3 h-3 animate-spin" /> : <Sparkles className="w-3 h-3" />}
            <span>{result ? 'Re-run' : 'Investigate'}</span>
          </button>
        )}
      </div>

      {dataMode === 'demo' && (
        <p className="text-white/50 text-[11px]">Available when a live backend is connected.</p>
      )}
      {dataMode === 'live' && !session && (
        <p className="text-white/50 text-[11px]">
          <button type="button" onClick={() => setSignInOpen(true)} className="underline text-purple-200">
            Sign in
          </button>{' '}
          to ask the backend for an explanation of this window.
        </p>
      )}
      {dataMode === 'live' && session && !result && !error && !loading && (
        <p className="text-white/50 text-[11px]">
          {llmAvailable
            ? 'Uses the local LLM on the backend.'
            : 'Local LLM offline: the backend will answer with its rule-based explanation.'}
        </p>
      )}

      {error && (
        <p role="alert" className="text-[#ff4d5a] text-[11px] font-mono">
          {error}
        </p>
      )}

      {result && (
        <div className="space-y-1.5" aria-live="polite">
          <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono uppercase">
            <span className="px-1.5 py-0.5 rounded border border-white/10 bg-white/5 text-white/70">
              {result.source === 'ollama' ? `LLM: ${result.model ?? 'unknown model'}` : 'Rule-based'}
            </span>
            <span className="px-1.5 py-0.5 rounded border border-white/10 bg-white/5 text-white/70">
              Status: {result.status}
            </span>
          </div>
          <p className="text-white/85 font-sans text-[12px] leading-relaxed whitespace-pre-line">
            {result.explanation}
          </p>
        </div>
      )}
    </section>
  );
};
