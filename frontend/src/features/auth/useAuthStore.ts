import { create } from 'zustand';
import { User, UserMembershipSummary } from './types';
import { useShopStore } from '../shops/useShopStore';
import { useNotificationStore } from '../notifications/useNotificationStore';

interface AuthState {
  user: User | null;
  accessToken: string | null;
  refreshToken: string | null;
  activeOrganization: UserMembershipSummary | null;
  isAuthenticated: boolean;

  setAuth: (user: User, accessToken: string, refreshToken: string) => void;
  setUser: (user: User) => void;
  setTokens: (accessToken: string, refreshToken: string) => void;
  setActiveOrganization: (org: UserMembershipSummary | null) => void;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  accessToken: null,
  refreshToken: null,
  activeOrganization: null,
  isAuthenticated: false,

  setAuth: (user, accessToken, refreshToken) => {
    // Select the first active organization by default if available and clear prior user workspace/notification state
    useShopStore.getState().reset();
    useNotificationStore.getState().reset();
    const activeOrg = user.memberships?.length > 0 ? user.memberships[0] : null;
    set({
      user,
      accessToken,
      refreshToken,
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

  setTokens: (accessToken, refreshToken) => {
    set({ accessToken, refreshToken });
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
      refreshToken: null,
      activeOrganization: null,
      isAuthenticated: false,
    });
  },
}));
