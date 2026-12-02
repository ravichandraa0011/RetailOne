import axios from 'axios';
import { useAuthStore } from '../features/auth/useAuthStore';
import { useShopStore } from '../features/shops/useShopStore';

export function resolveApiBaseUrl(
  rawUrl: string | undefined = import.meta.env.VITE_API_URL ?? import.meta.env.VITE_API_BASE_URL,
  isProd: boolean = import.meta.env.PROD
): string {
  if (rawUrl !== undefined) {
    return rawUrl.replace(/\/+$/, '');
  }
  return isProd ? '' : 'http://localhost:8000';
}

export const API_BASE_URL = resolveApiBaseUrl();
const AUTH_NO_REFRESH_PATHS = ['/api/v1/auth/login/', '/api/v1/auth/refresh/', '/api/v1/auth/csrf/'];

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  xsrfCookieName: 'csrftoken',
  xsrfHeaderName: 'X-CSRFToken',
  headers: {
    'Content-Type': 'application/json',
  },
});

function getCookie(name: string): string | null {
  if (typeof document === 'undefined' || !document.cookie) {
    return null;
  }
  const prefix = `${name}=`;
  const cookies = document.cookie.split(';');
  for (const rawCookie of cookies) {
    const cookie = rawCookie.trim();
    if (cookie.startsWith(prefix)) {
      return decodeURIComponent(cookie.slice(prefix.length));
    }
  }
  return null;
}

export async function ensureCsrfToken(): Promise<string | null> {
  const cookieToken = getCookie('csrftoken');
  if (cookieToken) {
    return cookieToken;
  }

  const storeToken = useAuthStore.getState().csrfToken;
  if (storeToken) {
    return storeToken;
  }

  const response = await axios.get<{ csrf_token: string }>(
    `${API_BASE_URL}/api/v1/auth/csrf/`,
    { withCredentials: true }
  );
  const token = getCookie('csrftoken') || response.data?.csrf_token || null;
  if (token) {
    useAuthStore.getState().setCsrfToken(token);
  }
  return token;
}

let refreshPromise: Promise<string> | null = null;

async function refreshAccessToken(): Promise<string> {
  if (!refreshPromise) {
    refreshPromise = (async () => {
      const csrfToken = await ensureCsrfToken();
      const res = await axios.post<{ access: string }>(
        `${API_BASE_URL}/api/v1/auth/refresh/`,
        {},
        {
          withCredentials: true,
          headers: csrfToken ? { 'X-CSRFToken': csrfToken } : undefined,
        }
      );
      const newAccess = res.data.access;
      useAuthStore.getState().setAccessToken(newAccess);
      return newAccess;
    })().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

export async function logoutSession(): Promise<void> {
  const { isAuthenticated, logout } = useAuthStore.getState();
  try {
    if (isAuthenticated) {
      const csrfToken = await ensureCsrfToken();
      await apiClient.post(
        '/api/v1/auth/logout/',
        {},
        {
          withCredentials: true,
          headers: csrfToken ? { 'X-CSRFToken': csrfToken } : undefined,
        }
      );
    }
  } catch {
    // Clear local session state even if server-side revocation fails due to expiry/network
  } finally {
    logout();
  }
}

// Request interceptor injecting JWT Access Token and Active Tenant Context
apiClient.interceptors.request.use((config) => {
  const { accessToken, activeOrganization } = useAuthStore.getState();
  const { activeShop } = useShopStore.getState();

  if (accessToken) {
    config.headers.Authorization = `Bearer ${accessToken}`;
  }

  if (activeOrganization) {
    config.headers['X-Organization-ID'] = activeOrganization.organization_id;
  }

  if (activeShop && activeOrganization && activeShop.organization === activeOrganization.organization_id) {
    config.headers['X-Shop-ID'] = activeShop.id;
  }

  if (config.data instanceof FormData) {
    delete config.headers['Content-Type'];
  }

  return config;
});

// Response interceptor handling HttpOnly-cookie token refresh on 401
apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;
    const requestUrl = originalRequest?.url || '';
    const isExcludedAuthEndpoint = AUTH_NO_REFRESH_PATHS.some((path) => requestUrl.includes(path));

    if (
      error.response?.status === 401 &&
      originalRequest &&
      !originalRequest._retry &&
      !isExcludedAuthEndpoint &&
      useAuthStore.getState().isAuthenticated
    ) {
      originalRequest._retry = true;
      try {
        const newAccess = await refreshAccessToken();
        originalRequest.headers = originalRequest.headers || {};
        originalRequest.headers.Authorization = `Bearer ${newAccess}`;
        return apiClient(originalRequest);
      } catch {
        useAuthStore.getState().logout();
      }
    }

    return Promise.reject(error);
  }
);

export const bootstrapAuthSession = async (): Promise<boolean> => {
  try {
    const newAccess = await refreshAccessToken();
    const meRes = await apiClient.get('/api/v1/auth/me/', {
      headers: { Authorization: `Bearer ${newAccess}` },
    });
    useAuthStore.getState().setAuth(meRes.data, newAccess, useAuthStore.getState().csrfToken);
    return true;
  } catch {
    return false;
  }
};
