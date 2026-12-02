import React, { useState } from 'react';
import { apiClient } from '../../services/api';
import { ArrowRight, Eye, EyeOff, Loader2, UserPlus } from 'lucide-react';

interface RegisterFormProps {
  onSuccess: () => void;
  onToggleLogin: () => void;
}

export const RegisterForm: React.FC<RegisterFormProps> = ({ onSuccess, onToggleLogin }) => {
  const [formData, setFormData] = useState({
    email: '',
    first_name: '',
    last_name: '',
    phone_number: '',
    password: '',
    password_confirm: '',
  });
  const [showPasswords, setShowPasswords] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setFormData((prev) => ({ ...prev, [e.target.name]: e.target.value }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (formData.password !== formData.password_confirm) {
      setError('Passwords do not match.');
      return;
    }

    setLoading(true);
    try {
      await apiClient.post('/api/v1/auth/register/', formData);
      onSuccess();
    } catch (err: unknown) {
      const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
      const firstKey = data && typeof data === 'object' ? Object.keys(data)[0] : undefined;
      const firstVal = firstKey ? data?.[firstKey] : undefined;
      const message =
        (typeof data?.detail === 'string' ? data.detail : null) ||
        (Array.isArray(firstVal) && typeof firstVal[0] === 'string'
          ? firstVal[0]
          : typeof firstVal === 'string'
          ? firstVal
          : null) ||
        'Registration failed.';
      setError(message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="w-full max-w-md r1-surface p-7 sm:p-8 r1-enter">
      <div className="mb-5">
        <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-brand-50 text-brand-800 text-[11px] font-semibold mb-3 border border-brand-200/80">
          <UserPlus className="w-3.5 h-3.5" />
          New Account
        </div>
        <h2 className="text-2xl font-bold tracking-tight text-ink-900">Create your RetailOne ID</h2>
        <p className="text-xs text-ink-500 mt-1">
          Start as a consumer or onboard your retail organization and shops.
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

      <form onSubmit={handleSubmit} className="space-y-3.5">
        <div>
          <label className="block text-xs font-semibold text-ink-700 mb-1">Email Address</label>
          <input
            type="email"
            name="email"
            required
            autoComplete="email"
            value={formData.email}
            onChange={handleChange}
            className="r1-input"
            placeholder="you@brand.in"
          />
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-xs font-semibold text-ink-700 mb-1">First Name</label>
            <input
              type="text"
              name="first_name"
              value={formData.first_name}
              onChange={handleChange}
              className="r1-input"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-ink-700 mb-1">Last Name</label>
            <input
              type="text"
              name="last_name"
              value={formData.last_name}
              onChange={handleChange}
              className="r1-input"
            />
          </div>
        </div>

        <div>
          <label className="block text-xs font-semibold text-ink-700 mb-1">Phone Number</label>
          <input
            type="tel"
            name="phone_number"
            value={formData.phone_number}
            onChange={handleChange}
            className="r1-input"
            placeholder="+91 ..."
          />
        </div>

        <div>
          <div className="flex items-center justify-between mb-1">
            <label className="block text-xs font-semibold text-ink-700">Password</label>
            <button
              type="button"
              onClick={() => setShowPasswords((v) => !v)}
              className="inline-flex items-center gap-1 text-[11px] text-ink-500 hover:text-ink-800"
            >
              {showPasswords ? <EyeOff className="w-3 h-3" /> : <Eye className="w-3 h-3" />}
              {showPasswords ? 'Hide' : 'Show'}
            </button>
          </div>
          <input
            type={showPasswords ? 'text' : 'password'}
            name="password"
            required
            autoComplete="new-password"
            value={formData.password}
            onChange={handleChange}
            className="r1-input"
          />
        </div>

        <div>
          <label className="block text-xs font-semibold text-ink-700 mb-1">Confirm Password</label>
          <input
            type={showPasswords ? 'text' : 'password'}
            name="password_confirm"
            required
            autoComplete="new-password"
            value={formData.password_confirm}
            onChange={handleChange}
            className="r1-input"
          />
        </div>

        <button type="submit" disabled={loading} className="r1-btn-primary w-full py-2.5 mt-1">
          {loading ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              Creating account...
            </>
          ) : (
            <>
              Create Account
              <ArrowRight className="w-4 h-4" />
            </>
          )}
        </button>
      </form>

      <div className="mt-5 pt-4 border-t border-stone-100 text-center text-xs text-ink-500">
        Already have an account?{' '}
        <button
          type="button"
          onClick={onToggleLogin}
          className="text-brand-700 hover:text-brand-800 font-semibold hover:underline"
        >
          Sign In
        </button>
      </div>
    </div>
  );
};
