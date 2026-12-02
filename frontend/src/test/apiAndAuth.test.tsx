import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import axios from 'axios';
import { API_BASE_URL, apiClient, bootstrapAuthSession, resolveApiBaseUrl } from '../services/api';
import { useAuthStore } from '../features/auth/useAuthStore';
import { ErrorBoundary } from '../components/ErrorBoundary';
import { App } from '../App';

vi.mock('axios', async () => {
  const actual = await vi.importActual<typeof import('axios')>('axios');
  return {
    ...actual,
    default: {
      ...actual.default,
      create: actual.default.create,
      get: vi.fn(),
      post: vi.fn(),
    },
  };
});

describe('Auth Session Hydration & ErrorBoundary', () => {
  beforeEach(() => {
    useAuthStore.getState().logout();
    vi.restoreAllMocks();
  });

  it('bootstrapAuthSession silently restores access token and user profile on reload', async () => {
    useAuthStore.getState().setCsrfToken('csrf-test-123');
    vi.spyOn(axios, 'post').mockResolvedValueOnce({ data: { access: 'new-jwt-access' } });
    vi.spyOn(apiClient, 'get').mockResolvedValueOnce({
      data: {
        id: 'u-1',
        email: 'owner@r1.test',
        first_name: 'Owner',
        last_name: 'One',
        phone_number: '+919900112233',
        is_platform_operator: false,
        platform_role: null,
        memberships: [
          {
            organization_id: 'org-1',
            organization_name: 'RetailOne Shop',
            role: 'OWNER',
            status: 'ACTIVE',
          },
        ],
      },
    });

    const ok = await bootstrapAuthSession();
    expect(ok).toBe(true);
    const state = useAuthStore.getState();
    expect(state.isAuthenticated).toBe(true);
    expect(state.accessToken).toBe('new-jwt-access');
    expect(state.user?.email).toBe('owner@r1.test');
    expect(state.activeOrganization?.organization_id).toBe('org-1');
  });

  it('bootstrapAuthSession returns false cleanly without throwing on unauthenticated 401', async () => {
    useAuthStore.getState().setCsrfToken('csrf-test-123');
    vi.spyOn(axios, 'post').mockRejectedValueOnce(new Error('401 Unauthorized'));

    const ok = await bootstrapAuthSession();
    expect(ok).toBe(false);
    expect(useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it('ErrorBoundary catches rendering errors and displays accessible recovery alert', async () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const ThrowingChild = () => {
      throw new Error('Boom render failure');
    };

    render(
      <ErrorBoundary>
        <ThrowingChild />
      </ErrorBoundary>
    );

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
    });
    expect(screen.getByText(/Something went wrong/i)).toBeInTheDocument();
    expect(screen.getByText(/Boom render failure/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Reload Application/i })).toBeInTheDocument();
    consoleSpy.mockRestore();
  });

  it('App renders skip link, primary navigation landmark, and restores session on mount', async () => {
    vi.spyOn(axios, 'get').mockResolvedValueOnce({ data: { csrfToken: 'csrf-1' } });
    vi.spyOn(axios, 'post').mockResolvedValueOnce({ data: { access: 'tok-rehydrate' } });
    vi.spyOn(apiClient, 'get').mockImplementation(async (url: string) => {
      if (url.includes('/auth/me/')) {
        return {
          data: {
            id: 'u-1',
            email: 'owner@r1.test',
            first_name: 'Alice',
            last_name: 'Owner',
            phone_number: '',
            is_platform_operator: false,
            platform_role: null,
            memberships: [],
          },
        };
      }
      return { data: { count: 0, results: [], unread_count: 0 } };
    });

    render(<App />);
    expect(screen.getByRole('link', { name: /Skip to main content/i })).toHaveAttribute(
      'href',
      '#main-content'
    );
    expect(screen.getByRole('navigation', { name: /Primary navigation/i })).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('owner@r1.test')).toBeInTheDocument();
    });
  });

  it('resolveApiBaseUrl honors empty same-origin string in production and defaults safely in dev', () => {
    expect(resolveApiBaseUrl('', true)).toBe('');
    expect(resolveApiBaseUrl('', false)).toBe('');
    expect(resolveApiBaseUrl('https://api.retailone.in/', true)).toBe('https://api.retailone.in');
    expect(resolveApiBaseUrl(undefined, true)).toBe('');
    expect(resolveApiBaseUrl(undefined, false)).toBe('http://localhost:8000');
    expect(typeof API_BASE_URL).toBe('string');
  });
});
