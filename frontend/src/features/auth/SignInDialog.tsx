import React, { useRef, useState } from 'react';
import { KeyRound, Loader2, X } from 'lucide-react';
import { useVaultStore } from '@/store/useVaultStore';
import { Dialog } from '@/shared/ui/Dialog';
import { Button } from '@/shared/ui/Button';

/**
 * Asks for an API key and checks it with GET /api/session before keeping it.
 * The key is stored in sessionStorage only (gone when the tab closes) and is
 * never compiled into the bundle; an admin creates keys with
 * `python backend/manage_keys.py add <name> <role>`.
 */
export const SignInDialog: React.FC = () => {
  const isOpen = useVaultStore((s) => s.isSignInOpen);
  const setOpen = useVaultStore((s) => s.setSignInOpen);
  const signIn = useVaultStore((s) => s.signIn);

  const [apiKey, setApiKey] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const close = () => {
    setApiKey('');
    setError(null);
    setOpen(false);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await signIn(apiKey);
      setApiKey('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed');
      inputRef.current?.focus();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={isOpen} onClose={close} labelledBy="sign-in-title" describedBy="sign-in-help" initialFocusRef={inputRef}>
      <button
        type="button"
        onClick={close}
        className="absolute top-4 right-4 p-1 rounded-lg text-white/40 hover:text-white hover:bg-white/10 transition-colors"
        aria-label="Close sign-in dialog"
      >
        <X className="w-5 h-5" />
      </button>

      <div className="flex items-center space-x-3 mb-4">
        <div className="p-3 rounded-xl border border-[#2f6bff]/40 bg-[#2f6bff]/10 text-[#7fa4ff]">
          <KeyRound className="w-6 h-6" aria-hidden="true" />
        </div>
        <h3 id="sign-in-title" className="font-heading font-black text-xl uppercase tracking-wider">
          Operator Sign-in
        </h3>
      </div>

      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="space-y-1.5">
          <label htmlFor="api-key-input" className="block text-xs font-mono uppercase tracking-wider text-white/70">
            API key
          </label>
          <input
            ref={inputRef}
            id="api-key-input"
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? 'sign-in-error sign-in-help' : 'sign-in-help'}
            className="w-full px-3 py-2 rounded-lg bg-black/40 border border-white/15 font-mono text-sm text-white placeholder-white/30 focus:outline-none focus:border-[#2f6bff]"
            placeholder="paste your key"
          />
        </div>

        <p id="sign-in-help" className="text-[11px] text-white/50 leading-relaxed">
          The key is checked with the backend, kept only in this browser tab (sessionStorage) and
          sent in the X-API-Key header. Ask an admin for a key; viewers can read, operators can run
          simulations and request resets, admins approve requests.
        </p>

        {error && (
          <p id="sign-in-error" role="alert" className="text-xs font-mono text-[#ff4d5a]">
            {error}
          </p>
        )}

        <div className="flex justify-end space-x-3">
          <Button type="button" variant="secondary" onClick={close} className="py-2 px-4 text-xs font-mono">
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={submitting || !apiKey.trim()} className="py-2 px-5 text-xs font-mono">
            {submitting ? <Loader2 className="w-4 h-4 animate-spin" aria-label="Checking key" /> : 'Sign in'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
};
