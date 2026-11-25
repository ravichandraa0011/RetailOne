import axios from 'axios';
import { useAuthStore } from '../features/auth/useAuthStore';
import { useShopStore } from '../features/shops/useShopStore';

const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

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

// Response interceptor handling token refresh on 401
apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;

    if (error.response?.status === 401 && !originalRequest._retry) {
      originalRequest._retry = true;
      const { refreshToken, logout, setTokens } = useAuthStore.getState();

      if (refreshToken) {
        try {
          const res = await axios.post(`${API_BASE_URL}/api/v1/auth/refresh/`, {
            refresh: refreshToken,
          });
          const newAccess = res.data.access;
          const newRefresh = res.data.refresh || refreshToken;
          setTokens(newAccess, newRefresh);
          originalRequest.headers.Authorization = `Bearer ${newAccess}`;
          return apiClient(originalRequest);
        } catch {
          logout();
        }
      } else {
        logout();
      }
    }

    return Promise.reject(error);
  }
);
