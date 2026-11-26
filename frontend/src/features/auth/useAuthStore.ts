import { create } from 'zustand';
import { User, UserMembershipSummary } from './types';
import { useShopStore } from '../shops/useShopStore';
import { useNotificationStore } from '../notifications/useNotificationStore';

interface AuthState {
  user: User | null;
  accessToken: string | null;
  csrfToken: string | null;
  activeOrganization: UserMembershipSummary | null;
  isAuthenticated: boolean;

  setAuth: (user: User, accessToken: string, csrfToken?: string | null) => void;
  setUser: (user: User) => void;
  setAccessToken: (accessToken: string, csrfToken?: string | null) => void;
  setCsrfToken: (csrfToken: string | null) => void;
  setActiveOrganization: (org: UserMembershipSummary | null) => void;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  accessToken: null,
  csrfToken: null,
  activeOrganization: null,
  isAuthenticated: false,

  setAuth: (user, accessToken, csrfToken = null) => {
    // Select the first active organization by default if available and clear prior user workspace/notification state
    useShopStore.getState().reset();
    useNotificationStore.getState().reset();
    const activeOrg = user.memberships?.length > 0 ? user.memberships[0] : null;
    set({
      user,
      accessToken,
      csrfToken,
      activeOrganization: activeOrg,
      isAuthenticated: true,
    });
  },

  setUser: (user) => {
    set((state) => {
      const stillValidOrg =
        state.activeOrganization &&
        user.memberships?.find((m) => m.organization_id === state.activeOrganization?.organization_id);
      return {
        user,
        activeOrganization: stillValidOrg || (user.memberships?.length > 0 ? user.memberships[0] : null),
      };
    });
  },

  setAccessToken: (accessToken, csrfToken) => {
    set((state) => ({
      accessToken,
      csrfToken: csrfToken !== undefined ? csrfToken : state.csrfToken,
    }));
  },

  setCsrfToken: (csrfToken) => {
    set({ csrfToken });
  },

  setActiveOrganization: (activeOrganization) => {
    useShopStore.getState().reset();
    set({ activeOrganization });
  },

  logout: () => {
    useShopStore.getState().reset();
    useNotificationStore.getState().reset();
    set({
      user: null,
      accessToken: null,
      csrfToken: null,
      activeOrganization: null,
      isAuthenticated: false,
    });
  },
}));
