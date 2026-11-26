import React, { useState } from 'react';
import { useAuthStore } from './useAuthStore';
import { AuthResponse } from './types';
import { apiClient } from '../../services/api';
import { LogIn } from 'lucide-react';

interface LoginFormProps {
  onSuccess?: () => void;
  onToggleRegister: () => void;
}

export const LoginForm: React.FC<LoginFormProps> = ({ onSuccess, onToggleRegister }) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const setAuth = useAuthStore((state) => state.setAuth);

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
      onSuccess?.();
    } catch (err: any) {
      const message = err.response?.data?.non_field_errors?.[0] ||
        err.response?.data?.detail ||
        'Authentication failed. Please verify your credentials.';
      setError(message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="w-full max-w-md p-8 bg-white rounded-xl shadow-md border border-gray-100">
      <div className="flex items-center space-x-2 mb-6">
        <LogIn className="w-6 h-6 text-brand-600" />
        <h2 className="text-2xl font-bold text-gray-900">Sign in to RetailOne</h2>
      </div>

      {error && (
        <div className="mb-4 p-3 bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg">
          {error}
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Email Address</label>
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-brand-500 focus:border-brand-500 text-sm"
            placeholder="admin@retailone.local"
          />
        </div>

        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Password</label>
          <input
            type="password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-brand-500 focus:border-brand-500 text-sm"
            placeholder="••••••••"
          />
        </div>

        <button
          type="submit"
          disabled={loading}
          className="w-full py-2.5 px-4 bg-brand-600 hover:bg-brand-700 text-white font-medium rounded-lg text-sm transition-colors duration-150 disabled:opacity-50"
        >
          {loading ? 'Signing in...' : 'Sign In'}
        </button>
      </form>

      <div className="mt-6 text-center text-sm text-gray-600">
        Don't have an account?{' '}
        <button
          type="button"
          onClick={onToggleRegister}
          className="text-brand-600 hover:text-brand-700 font-medium"
        >
          Create account
        </button>
      </div>
    </div>
  );
};
