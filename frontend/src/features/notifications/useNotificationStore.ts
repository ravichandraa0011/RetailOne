import { create } from 'zustand';
import { NotificationItem } from './types';

interface NotificationState {
  ownerUserId: string | null;
  unreadCount: number;
  recentNotifications: NotificationItem[];
  lastFetchedAt: number | null;
  bellRevision: number;

  bindUser: (userId: string | null) => void;
  setUnreadCount: (userId: string, count: number) => void;
  setRecentNotifications: (userId: string, items: NotificationItem[]) => void;
  markOneReadLocally: (userId: string, updated: NotificationItem, wasUnread: boolean) => void;
  markAllReadLocally: (userId: string, remainingUnread: number, organizationId?: string) => void;
  bumpBellRevision: (userId: string) => void;
  reset: () => void;
}

export const useNotificationStore = create<NotificationState>((set) => ({
  ownerUserId: null,
  unreadCount: 0,
  recentNotifications: [],
  lastFetchedAt: null,
  bellRevision: 0,

  bindUser: (userId) =>
    set((state) => {
      if (!userId) {
        return {
          ownerUserId: null,
          unreadCount: 0,
          recentNotifications: [],
          lastFetchedAt: null,
          bellRevision: 0,
        };
      }
      if (state.ownerUserId === userId) {
        return state;
      }
      return {
        ownerUserId: userId,
        unreadCount: 0,
        recentNotifications: [],
        lastFetchedAt: null,
        bellRevision: 0,
      };
    }),

  setUnreadCount: (userId, count) =>
    set((state) => {
      if (state.ownerUserId && state.ownerUserId !== userId) {
        return state;
      }
      return {
        ownerUserId: userId,
        unreadCount: Math.max(0, count),
      };
    }),

  setRecentNotifications: (userId, items) =>
    set((state) => {
      if (state.ownerUserId && state.ownerUserId !== userId) {
        return state;
      }
      return {
        ownerUserId: userId,
        recentNotifications: items,
        lastFetchedAt: Date.now(),
      };
    }),

  markOneReadLocally: (userId, updated, wasUnread) =>
    set((state) => {
      if (state.ownerUserId && state.ownerUserId !== userId) {
        return state;
      }
      const nextRecent = state.recentNotifications.map((item) =>
        item.id === updated.id ? updated : item
      );
      const nextUnread = wasUnread ? Math.max(0, state.unreadCount - 1) : state.unreadCount;
      return {
        ownerUserId: userId,
        recentNotifications: nextRecent,
        unreadCount: nextUnread,
      };
    }),

  markAllReadLocally: (userId, remainingUnread, organizationId) =>
    set((state) => {
      if (state.ownerUserId && state.ownerUserId !== userId) {
        return state;
      }
      const nowIso = new Date().toISOString();
      const nextRecent = state.recentNotifications.map((item) => {
        if (item.is_read) return item;
        if (organizationId && item.organization_id !== organizationId) return item;
        return { ...item, is_read: true, read_at: item.read_at || nowIso };
      });
      return {
        ownerUserId: userId,
        recentNotifications: nextRecent,
        unreadCount: organizationId ? state.unreadCount : Math.max(0, remainingUnread),
      };
    }),

  bumpBellRevision: (userId) =>
    set((state) => {
      if (state.ownerUserId !== userId) {
        return state;
      }
      return { bellRevision: state.bellRevision + 1 };
    }),

  reset: () =>
    set({
      ownerUserId: null,
      unreadCount: 0,
      recentNotifications: [],
      lastFetchedAt: null,
      bellRevision: 0,
    }),
}));
