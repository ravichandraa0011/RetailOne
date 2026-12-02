import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  ArrowUpRight,
  Bell,
  Check,
  CheckCheck,
  Inbox,
  Loader2,
  RefreshCw,
} from 'lucide-react';
import { useAuthStore } from '../auth/useAuthStore';
import { notificationsApi } from './notificationsApi';
import { NotificationItem } from './types';
import { useNotificationStore } from './useNotificationStore';
import {
  canNavigateNotification,
  CATEGORY_BADGE_CLASS,
  CATEGORY_LABEL,
  extractNotificationError,
  formatNotificationFullTimestamp,
  formatNotificationTime,
  formatUnreadBadge,
} from './utils';

interface NotificationBellProps {
  isInboxOpen: boolean;
  onOpenInbox: () => void;
  onNavigateNotification: (notif: NotificationItem) => void;
}

const POLL_INTERVAL_MS = 30_000;
const DROPDOWN_PAGE_SIZE = 8;

export const NotificationBell: React.FC<NotificationBellProps> = ({
  isInboxOpen,
  onOpenInbox,
  onNavigateNotification,
}) => {
  const { user, isAuthenticated } = useAuthStore();
  const {
    ownerUserId,
    unreadCount,
    recentNotifications,
    bindUser,
    setUnreadCount,
    setRecentNotifications,
    markOneReadLocally,
    markAllReadLocally,
    bumpBellRevision,
    reset,
  } = useNotificationStore();

  const [isOpen, setIsOpen] = useState(false);
  const [loadingList, setLoadingList] = useState(false);
  const [busyMarkAll, setBusyMarkAll] = useState(false);
  const [markingId, setMarkingId] = useState<string | null>(null);
  const [dropdownError, setDropdownError] = useState<string | null>(null);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const inFlightUnreadUserRef = useRef<string | null>(null);
  const activeUserIdRef = useRef<string | null>(null);

  const userId = isAuthenticated && user?.id ? user.id : null;
  activeUserIdRef.current = userId;

  const refreshUnreadCount = useCallback(async () => {
    if (!userId || inFlightUnreadUserRef.current === userId) return;
    inFlightUnreadUserRef.current = userId;
    try {
      const res = await notificationsApi.getUnreadCount();
      if (activeUserIdRef.current === userId) {
        setUnreadCount(userId, res.unread_count);
      }
    } catch {
      // Auth interceptor handles 401; ignore transient badge errors so header stays resilient
    } finally {
      if (inFlightUnreadUserRef.current === userId) {
        inFlightUnreadUserRef.current = null;
      }
    }
  }, [userId, setUnreadCount]);

  const loadDropdownNotifications = useCallback(async () => {
    if (!userId) return;
    setLoadingList(true);
    setDropdownError(null);
    try {
      const [listRes, countRes] = await Promise.all([
        notificationsApi.list({ page: 1, page_size: DROPDOWN_PAGE_SIZE }),
        notificationsApi.getUnreadCount(),
      ]);
      if (activeUserIdRef.current !== userId) return;
      setRecentNotifications(userId, listRes.results || []);
      setUnreadCount(userId, countRes.unread_count);
    } catch (err) {
      if (activeUserIdRef.current === userId) {
        setDropdownError(extractNotificationError(err, 'Could not load recent notifications.'));
      }
    } finally {
      if (activeUserIdRef.current === userId) {
        setLoadingList(false);
      }
    }
  }, [userId, setRecentNotifications, setUnreadCount]);

  // Bind store strictly to current user ID; clear immediately on logout or user change
  useEffect(() => {
    if (!userId) {
      setIsOpen(false);
      setDropdownError(null);
      reset();
      return;
    }
    if (ownerUserId !== userId) {
      setIsOpen(false);
      setDropdownError(null);
      bindUser(userId);
    }
  }, [userId, ownerUserId, bindUser, reset]);

  // Fetch unread count & poll while authenticated and tab visible
  useEffect(() => {
    if (!userId) return;
    void refreshUnreadCount();

    const timer = window.setInterval(() => {
      if (typeof document === 'undefined' || document.visibilityState === 'visible') {
        void refreshUnreadCount();
      }
    }, POLL_INTERVAL_MS);

    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        void refreshUnreadCount();
      }
    };
    document.addEventListener('visibilitychange', handleVisibility);

    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', handleVisibility);
    };
  }, [userId, refreshUnreadCount]);

  // Close dropdown on outside click or Escape
  useEffect(() => {
    if (!isOpen) return;
    const handleOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    };
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleEscape);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleEscape);
    };
  }, [isOpen]);

  if (!userId) {
    return null;
  }

  const handleToggle = () => {
    const next = !isOpen;
    setIsOpen(next);
    if (next) {
      void loadDropdownNotifications();
    }
  };

  const handleMarkOneRead = async (
    e: React.MouseEvent,
    notif: NotificationItem
  ) => {
    e.stopPropagation();
    if (notif.is_read || markingId === notif.id) return;
    setMarkingId(notif.id);
    setDropdownError(null);
    try {
      const updated = await notificationsApi.markAsRead(notif.id);
      if (activeUserIdRef.current === userId) {
        markOneReadLocally(userId, updated, !notif.is_read);
        bumpBellRevision(userId);
        void refreshUnreadCount();
      }
    } catch (err) {
      if (activeUserIdRef.current === userId) {
        setDropdownError(extractNotificationError(err, 'Failed to mark notification as read.'));
      }
    } finally {
      setMarkingId(null);
    }
  };

  const handleMarkAllRead = async () => {
    if (busyMarkAll || unreadCount === 0) return;
    setBusyMarkAll(true);
    setDropdownError(null);
    try {
      const res = await notificationsApi.markAllAsRead();
      if (activeUserIdRef.current === userId) {
        markAllReadLocally(userId, res.unread_count);
        bumpBellRevision(userId);
      }
    } catch (err) {
      if (activeUserIdRef.current === userId) {
        setDropdownError(extractNotificationError(err, 'Failed to mark all notifications as read.'));
      }
    } finally {
      setBusyMarkAll(false);
    }
  };

  const handleItemClick = async (notif: NotificationItem) => {
    if (!notif.is_read) {
      try {
        const updated = await notificationsApi.markAsRead(notif.id);
        if (activeUserIdRef.current === userId) {
          markOneReadLocally(userId, updated, true);
          bumpBellRevision(userId);
          void refreshUnreadCount();
        }
      } catch {
        // Still allow viewing/opening inbox if allowed even if read call had transient issue
      }
    }
    const navigable = canNavigateNotification(notif, user);
    setIsOpen(false);
    if (navigable) {
      onNavigateNotification(notif);
    } else {
      onOpenInbox();
    }
  };

  const badgeText = formatUnreadBadge(unreadCount);

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={handleToggle}
        aria-haspopup="menu"
        aria-expanded={isOpen}
        aria-label={
          unreadCount > 0 ? `Notifications (${unreadCount} unread)` : 'Notifications'
        }
        title="Notifications"
        className={`relative inline-flex items-center justify-center p-2 rounded-xl border transition-colors ${
          isOpen || isInboxOpen
            ? 'bg-brand-50 text-brand-700 border-brand-200'
            : 'bg-white text-ink-500 border-stone-200 hover:bg-stone-50 hover:text-ink-900'
        }`}
      >
        <Bell className="w-4 h-4" />
        {badgeText && (
          <span className="absolute -top-1.5 -right-1.5 min-w-[18px] h-[18px] px-1 rounded-full bg-rose-600 text-white text-[10px] font-bold flex items-center justify-center leading-none shadow-sm r1-tabular">
            {badgeText}
          </span>
        )}
      </button>

      {isOpen && (
        <div
          role="menu"
          aria-label="Recent notifications"
          className="r1-modal-in absolute right-0 mt-2 w-80 sm:w-96 max-w-[calc(100vw-2rem)] bg-white border border-stone-200 rounded-2xl shadow-popover z-50 overflow-hidden"
        >
          <div className="px-4 py-3 border-b border-gray-100 flex items-center justify-between gap-2 bg-gray-50/70">
            <div className="flex items-center gap-2">
              <span className="text-sm font-bold text-gray-900">Notifications</span>
              {unreadCount > 0 && (
                <span className="px-2 py-0.5 text-[11px] font-semibold rounded-full bg-red-50 text-red-700 border border-red-200">
                  {unreadCount} unread
                </span>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              {unreadCount > 0 && (
                <button
                  type="button"
                  disabled={busyMarkAll}
                  onClick={handleMarkAllRead}
                  className="inline-flex items-center px-2 py-1 text-xs font-medium text-brand-700 hover:bg-brand-50 rounded-md disabled:opacity-50"
                >
                  {busyMarkAll ? (
                    <Loader2 className="w-3 h-3 mr-1 animate-spin" />
                  ) : (
                    <CheckCheck className="w-3 h-3 mr-1" />
                  )}
                  Mark all read
                </button>
              )}
              <button
                type="button"
                disabled={loadingList}
                onClick={loadDropdownNotifications}
                title="Refresh notifications"
                className="p-1 text-gray-500 hover:text-gray-800 hover:bg-gray-100 rounded-md disabled:opacity-50"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${loadingList ? 'animate-spin' : ''}`} />
              </button>
            </div>
          </div>

          {dropdownError && (
            <div className="mx-3 mt-3 p-2.5 bg-red-50 border border-red-200 rounded-lg text-xs text-red-700 flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                <span>{dropdownError}</span>
              </div>
              <button
                type="button"
                onClick={loadDropdownNotifications}
                className="font-semibold underline shrink-0"
              >
                Retry
              </button>
            </div>
          )}

          <div className="max-h-96 overflow-y-auto divide-y divide-gray-100">
            {loadingList && recentNotifications.length === 0 ? (
              <div className="py-10 flex items-center justify-center text-xs text-gray-500">
                <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                Loading notifications...
              </div>
            ) : recentNotifications.length === 0 ? (
              <div className="py-10 px-4 text-center space-y-1.5">
                <Inbox className="w-6 h-6 text-gray-300 mx-auto" />
                <p className="text-sm font-medium text-gray-700">No notifications yet</p>
                <p className="text-xs text-gray-500">
                  Order, lease, and subscription updates will appear here.
                </p>
              </div>
            ) : (
              recentNotifications.map((notif) => {
                const navigable = canNavigateNotification(notif, user);
                return (
                  <div
                    key={notif.id}
                    role="menuitem"
                    tabIndex={0}
                    onClick={() => void handleItemClick(notif)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        void handleItemClick(notif);
                      }
                    }}
                    className={`px-4 py-3 cursor-pointer transition-colors hover:bg-gray-50 focus:outline-none focus:bg-gray-50 ${
                      notif.is_read ? 'bg-white' : 'bg-brand-50/40'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        {!notif.is_read && (
                          <span
                            className="w-2 h-2 rounded-full bg-brand-600 shrink-0"
                            title="Unread"
                          />
                        )}
                        <span
                          className={`px-1.5 py-0.5 text-[10px] font-semibold rounded border ${
                            CATEGORY_BADGE_CLASS[notif.category] || CATEGORY_BADGE_CLASS.SYSTEM
                          }`}
                        >
                          {CATEGORY_LABEL[notif.category] || notif.category}
                        </span>
                        <span
                          className="text-[11px] text-gray-400"
                          title={formatNotificationFullTimestamp(notif.created_at)}
                        >
                          {formatNotificationTime(notif.created_at)}
                        </span>
                      </div>

                      <div className="flex items-center gap-1 shrink-0">
                        {!notif.is_read && (
                          <button
                            type="button"
                            disabled={markingId === notif.id}
                            onClick={(e) => void handleMarkOneRead(e, notif)}
                            title="Mark as read"
                            className="inline-flex items-center px-1.5 py-0.5 text-[11px] font-medium text-brand-700 hover:bg-brand-100/70 rounded disabled:opacity-50"
                          >
                            {markingId === notif.id ? (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            ) : (
                              <Check className="w-3 h-3" />
                            )}
                          </button>
                        )}
                        {navigable && (
                          <ArrowUpRight className="w-3.5 h-3.5 text-gray-400" />
                        )}
                      </div>
                    </div>

                    <div
                      className={`mt-1 text-xs ${
                        notif.is_read ? 'font-medium text-gray-700' : 'font-semibold text-gray-900'
                      }`}
                    >
                      {notif.title}
                    </div>
                    <p className="mt-0.5 text-xs text-gray-600 line-clamp-2">
                      {notif.message}
                    </p>
                  </div>
                );
              })
            )}
          </div>

          <div className="px-4 py-2.5 border-t border-gray-100 bg-gray-50 flex items-center justify-between">
            <button
              type="button"
              onClick={() => {
                setIsOpen(false);
                onOpenInbox();
              }}
              className="w-full text-center text-xs font-semibold text-brand-700 hover:text-brand-800 py-1"
            >
              View all notifications
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
