import React, { useState } from 'react';
import { useAuthStore } from './useAuthStore';
import { AuthResponse } from './types';
import { apiClient } from '../../services/api';
import { ArrowRight, Eye, EyeOff, Loader2, Lock, Mail } from 'lucide-react';
import { useToastStore } from '../../components/ui/useToastStore';

interface LoginFormProps {
  onSuccess?: () => void;
  onToggleRegister: () => void;
}

export const LoginForm: React.FC<LoginFormProps> = ({ onSuccess, onToggleRegister }) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const setAuth = useAuthStore((state) => state.setAuth);
  const toast = useToastStore();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    try {
      const response = await apiClient.post<AuthResponse>(
        '/api/v1/auth/login/',
        { email, password },
        { withCredentials: true }
      );
      const { user, access, csrf_token } = response.data;
      setAuth(user, access, csrf_token ?? null);
      toast.success('Signed in', `Welcome back, ${user.first_name || user.email}.`);
      onSuccess?.();
    } catch (err: unknown) {
      const errData = (err as { response?: { data?: { non_field_errors?: string[]; detail?: string } } })
        ?.response?.data;
      const message =
        errData?.non_field_errors?.[0] ||
        errData?.detail ||
        'Authentication failed. Please verify your credentials.';
      setError(message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="w-full max-w-md r1-surface p-7 sm:p-8 r1-enter">
      <div className="mb-6">
        <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-full bg-brand-50 text-brand-800 text-[11px] font-semibold mb-3 border border-brand-200/80">
          RetailOne Account Access
        </div>
        <h2 className="text-2xl font-bold tracking-tight text-ink-900">Sign in to your workspace</h2>
        <p className="text-xs text-ink-500 mt-1">
          Access your organization shops, POS registers, malls, and buyer orders.
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="mb-4 p-3 bg-rose-50 border border-rose-200 text-rose-800 text-xs font-medium rounded-lg"
        >
          {error}
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="login-email" className="block text-xs font-semibold text-ink-700 mb-1.5">
            Email Address
          </label>
          <div className="relative">
            <Mail className="w-4 h-4 text-ink-400 absolute left-3 top-2.5 pointer-events-none" />
            <input
              id="login-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="r1-input pl-9"
              placeholder="owner@retailone.local"
            />
          </div>
        </div>

        <div>
          <label
            htmlFor="login-password"
            className="block text-xs font-semibold text-ink-700 mb-1.5"
          >
            Password
          </label>
          <div className="relative">
            <Lock className="w-4 h-4 text-ink-400 absolute left-3 top-2.5 pointer-events-none" />
            <input
              id="login-password"
              type={showPassword ? 'text' : 'password'}
              required
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="r1-input pl-9 pr-9"
              placeholder="••••••••"
            />
            <button
              type="button"
              onClick={() => setShowPassword((s) => !s)}
              aria-label={showPassword ? 'Hide password' : 'Show password'}
              className="absolute right-2.5 top-2 p-1 text-ink-400 hover:text-ink-700 rounded"
            >
              {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
            </button>
          </div>
        </div>

        <button type="submit" disabled={loading} className="r1-btn-primary w-full py-2.5">
          {loading ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              Signing in...
            </>
          ) : (
            <>
              Sign In
              <ArrowRight className="w-4 h-4" />
            </>
          )}
        </button>
      </form>

      <div className="mt-6 pt-5 border-t border-stone-100 text-center text-xs text-ink-500">
        New to RetailOne?{' '}
        <button
          type="button"
          onClick={onToggleRegister}
          className="text-brand-700 hover:text-brand-800 font-semibold hover:underline"
        >
          Create an account
        </button>
      </div>
    </div>
  );
};
