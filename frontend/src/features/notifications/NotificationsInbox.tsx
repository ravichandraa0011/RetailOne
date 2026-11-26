import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  ArrowUpRight,
  Bell,
  Check,
  CheckCheck,
  ChevronLeft,
  ChevronRight,
  Inbox,
  Loader2,
  RefreshCw,
} from 'lucide-react';
import { useAuthStore } from '../auth/useAuthStore';
import { notificationsApi } from './notificationsApi';
import {
  NotificationCategory,
  NotificationItem,
  NotificationListParams,
} from './types';
import { useNotificationStore } from './useNotificationStore';
import {
  canNavigateNotification,
  CATEGORY_BADGE_CLASS,
  CATEGORY_LABEL,
  extractNotificationError,
  extractSafeMetadataChips,
  formatNotificationFullTimestamp,
  formatNotificationTime,
  NOTIFICATION_CATEGORIES,
} from './utils';

interface NotificationsInboxProps {
  onNavigateNotification: (notif: NotificationItem) => void;
}

const PAGE_SIZE = 20;

export const NotificationsInbox: React.FC<NotificationsInboxProps> = ({
  onNavigateNotification,
}) => {
  const { user, isAuthenticated } = useAuthStore();
  const {
    unreadCount,
    bellRevision,
    setUnreadCount,
    markOneReadLocally,
    markAllReadLocally,
  } = useNotificationStore();

  const [items, setItems] = useState<NotificationItem[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [hasNext, setHasNext] = useState(false);
  const [hasPrevious, setHasPrevious] = useState(false);

  const [page, setPage] = useState(1);
  const [readFilter, setReadFilter] = useState<'all' | 'unread' | 'read'>('all');
  const [categoryFilter, setCategoryFilter] = useState<NotificationCategory | ''>('');
  const [orgFilter, setOrgFilter] = useState<string>('');

  const [loading, setLoading] = useState(false);
  const [busyMarkAll, setBusyMarkAll] = useState(false);
  const [markingId, setMarkingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const userId = isAuthenticated && user?.id ? user.id : null;
  const [syncedUserId, setSyncedUserId] = useState<string | null>(userId);
  const activeUserIdRef = useRef<string | null>(userId);
  const lastBellRevisionRef = useRef(bellRevision);
  activeUserIdRef.current = userId;

  const memberships = useMemo(
    () => user?.memberships?.filter((m) => m.status === 'ACTIVE') || [],
    [user?.memberships]
  );

  // Synchronously bind filters to the current user before any fetch executes
  useEffect(() => {
    if (syncedUserId === userId) return;
    setItems([]);
    setTotalCount(0);
    setHasNext(false);
    setHasPrevious(false);
    setPage(1);
    setReadFilter('all');
    setCategoryFilter('');
    setOrgFilter('');
    setError(null);
    lastBellRevisionRef.current = 0;
    setSyncedUserId(userId);
  }, [userId, syncedUserId]);

  const loadInbox = useCallback(async () => {
    if (!userId || syncedUserId !== userId) return;
    if (orgFilter && !memberships.some((m) => m.organization_id === orgFilter)) {
      setOrgFilter('');
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const params: NotificationListParams = {
        page,
        page_size: PAGE_SIZE,
      };
      if (readFilter === 'unread') params.is_read = false;
      if (readFilter === 'read') params.is_read = true;
      if (categoryFilter) params.category = categoryFilter;
      if (orgFilter) params.organization_id = orgFilter;

      const [listRes, unreadRes] = await Promise.all([
        notificationsApi.list(params),
        notificationsApi.getUnreadCount(),
      ]);

      if (activeUserIdRef.current !== userId) return;
      setItems(listRes.results || []);
      setTotalCount(listRes.count || 0);
      setHasNext(Boolean(listRes.next));
      setHasPrevious(Boolean(listRes.previous));
      setUnreadCount(userId, unreadRes.unread_count);
    } catch (err) {
      if (activeUserIdRef.current !== userId) return;
      const errStatus = (err as { response?: { status?: number } })?.response?.status;
      if (errStatus === 404 && page > 1) {
        setPage((p) => Math.max(1, p - 1));
        return;
      }
      setError(extractNotificationError(err, 'Failed to load notifications.'));
    } finally {
      if (activeUserIdRef.current === userId) {
        setLoading(false);
      }
    }
  }, [userId, syncedUserId, page, readFilter, categoryFilter, orgFilter, memberships, setUnreadCount]);

  useEffect(() => {
    void loadInbox();
  }, [loadInbox]);

  useEffect(() => {
    if (bellRevision !== lastBellRevisionRef.current) {
      lastBellRevisionRef.current = bellRevision;
      if (bellRevision > 0) {
        void loadInbox();
      }
    }
  }, [bellRevision, loadInbox]);

  if (!userId) {
    return null;
  }

  const totalPages = Math.max(1, Math.ceil(totalCount / PAGE_SIZE));

  const handleMarkOneRead = async (notif: NotificationItem) => {
    if (notif.is_read || markingId === notif.id) return;
    setMarkingId(notif.id);
    setError(null);
    try {
      const updated = await notificationsApi.markAsRead(notif.id);
      if (activeUserIdRef.current !== userId) return;

      markOneReadLocally(userId, updated, !notif.is_read);
      if (readFilter === 'unread') {
        const remainingOnPage = items.filter((item) => item.id !== updated.id);
        setItems(remainingOnPage);
        setTotalCount((c) => Math.max(0, c - 1));
        if (remainingOnPage.length === 0 && page > 1) {
          setPage((p) => Math.max(1, p - 1));
        }
      } else {
        setItems((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      }

      const unreadRes = await notificationsApi.getUnreadCount();
      if (activeUserIdRef.current === userId) {
        setUnreadCount(userId, unreadRes.unread_count);
      }
    } catch (err) {
      if (activeUserIdRef.current === userId) {
        setError(extractNotificationError(err, 'Could not mark notification as read.'));
      }
    } finally {
      setMarkingId(null);
    }
  };

  const handleMarkAllRead = async () => {
    if (busyMarkAll || unreadCount === 0) return;
    setBusyMarkAll(true);
    setError(null);
    try {
      const targetOrgId = orgFilter || undefined;
      const res = await notificationsApi.markAllAsRead(targetOrgId);
      if (activeUserIdRef.current !== userId) return;

      markAllReadLocally(userId, res.unread_count, targetOrgId);
      if (readFilter === 'unread' && page !== 1) {
        setPage(1);
      } else {
        await loadInbox();
      }
    } catch (err) {
      if (activeUserIdRef.current === userId) {
        setError(extractNotificationError(err, 'Could not mark notifications as read.'));
      }
    } finally {
      setBusyMarkAll(false);
    }
  };

  const handleOpenNotification = async (notif: NotificationItem) => {
    if (!canNavigateNotification(notif, user)) return;
    if (!notif.is_read) {
      await handleMarkOneRead(notif);
    }
    onNavigateNotification(notif);
  };

  return (
    <div className="bg-white border border-gray-200 rounded-xl shadow-sm p-6 space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-gray-100 pb-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-brand-50 border border-brand-200 flex items-center justify-center text-brand-700">
            <Bell className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-xl font-bold text-gray-900">Notifications Inbox</h2>
              {unreadCount > 0 && (
                <span className="px-2.5 py-0.5 text-xs font-semibold rounded-full bg-red-50 text-red-700 border border-red-200">
                  {unreadCount} unread
                </span>
              )}
            </div>
            <p className="text-xs text-gray-500 mt-0.5">
              In-app alerts for your marketplace orders, shop & mall leases, and organization subscriptions.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busyMarkAll || unreadCount === 0 || loading}
            onClick={() => void handleMarkAllRead()}
            className="inline-flex items-center px-3 py-1.5 text-xs font-semibold bg-brand-600 hover:bg-brand-700 text-white rounded-lg disabled:opacity-50 transition-colors"
          >
            {busyMarkAll ? (
              <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" />
            ) : (
              <CheckCheck className="w-3.5 h-3.5 mr-1.5" />
            )}
            {orgFilter ? 'Mark filtered org read' : 'Mark all as read'}
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={() => void loadInbox()}
            className="inline-flex items-center px-3 py-1.5 text-xs font-medium bg-gray-100 hover:bg-gray-200 text-gray-700 rounded-lg disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1.5 bg-gray-100 p-1 rounded-lg">
          {(['all', 'unread', 'read'] as const).map((statusTab) => (
            <button
              key={statusTab}
              type="button"
              onClick={() => {
                setReadFilter(statusTab);
                setPage(1);
              }}
              className={`px-3 py-1 text-xs font-semibold rounded-md capitalize transition-colors ${
                readFilter === statusTab
                  ? 'bg-white text-gray-900 shadow-sm'
                  : 'text-gray-600 hover:text-gray-900'
              }`}
            >
              {statusTab}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter by notification category"
            value={categoryFilter}
            onChange={(e) => {
              setCategoryFilter(e.target.value as NotificationCategory | '');
              setPage(1);
            }}
            className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs bg-white text-gray-700"
          >
            <option value="">All Categories</option>
            {NOTIFICATION_CATEGORIES.map((cat) => (
              <option key={cat.value} value={cat.value}>
                {cat.label}
              </option>
            ))}
          </select>

          {memberships.length > 0 && (
            <select
              aria-label="Filter by organization"
              value={orgFilter}
              onChange={(e) => {
                setOrgFilter(e.target.value);
                setPage(1);
              }}
              className="px-3 py-1.5 border border-gray-300 rounded-lg text-xs bg-white text-gray-700"
            >
              <option value="">All Workspaces & Personal</option>
              {memberships.map((m) => (
                <option key={m.organization_id} value={m.organization_id}>
                  {m.organization_name} ({m.role})
                </option>
              ))}
            </select>
          )}
        </div>
      </div>

      {/* Error State */}
      {error && (
        <div className="p-3.5 bg-red-50 border border-red-200 rounded-lg flex flex-wrap items-center justify-between gap-3 text-sm text-red-800">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void loadInbox()}
            className="px-3 py-1 bg-white border border-red-200 rounded-md text-xs font-semibold text-red-700 hover:bg-red-100"
          >
            Retry
          </button>
        </div>
      )}

      {/* List / Loading / Empty */}
      {loading && items.length === 0 ? (
        <div className="py-16 flex items-center justify-center text-sm text-gray-500">
          <Loader2 className="w-5 h-5 mr-2 animate-spin" />
          Loading notifications...
        </div>
      ) : items.length === 0 ? (
        <div className="py-14 px-4 border border-dashed border-gray-200 rounded-xl text-center space-y-2">
          <Inbox className="w-8 h-8 text-gray-300 mx-auto" />
          <h3 className="text-sm font-semibold text-gray-800">
            {readFilter === 'unread' ? "You're all caught up" : 'No notifications found'}
          </h3>
          <p className="text-xs text-gray-500 max-w-md mx-auto">
            {readFilter !== 'all' || categoryFilter || orgFilter
              ? 'Try adjusting or clearing your filters to view older notifications.'
              : 'New order updates, mall lease requests, and subscription alerts will appear here.'}
          </p>
        </div>
      ) : (
        <div className="divide-y divide-gray-200 border border-gray-200 rounded-xl overflow-hidden">
          {items.map((notif) => {
            const navigable = canNavigateNotification(notif, user);
            const metadataChips = extractSafeMetadataChips(notif.metadata);
            const orgLabel = notif.organization_id
              ? memberships.find((m) => m.organization_id === notif.organization_id)?.organization_name
              : 'Personal / Marketplace';

            return (
              <div
                key={notif.id}
                className={`p-4 transition-colors ${
                  notif.is_read
                    ? 'bg-white'
                    : 'bg-brand-50/30 border-l-4 border-l-brand-600'
                }`}
              >
                <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
                  <div className="space-y-1.5 min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      {!notif.is_read && (
                        <span className="inline-flex items-center px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide rounded bg-brand-600 text-white">
                          Unread
                        </span>
                      )}
                      <span
                        className={`px-2 py-0.5 text-[11px] font-semibold rounded-full border ${
                          CATEGORY_BADGE_CLASS[notif.category] || CATEGORY_BADGE_CLASS.SYSTEM
                        }`}
                      >
                        {CATEGORY_LABEL[notif.category] || notif.category}
                      </span>
                      {orgLabel && (
                        <span className="text-[11px] text-gray-500 font-medium">
                          {orgLabel}
                        </span>
                      )}
                      <span
                        className="text-xs text-gray-400"
                        title={formatNotificationFullTimestamp(notif.created_at)}
                      >
                        {formatNotificationTime(notif.created_at)}
                      </span>
                    </div>

                    <h3
                      className={`text-sm ${
                        notif.is_read ? 'font-medium text-gray-800' : 'font-bold text-gray-900'
                      }`}
                    >
                      {notif.title}
                    </h3>

                    <p className="text-sm text-gray-600 whitespace-pre-line">{notif.message}</p>

                    {metadataChips.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 pt-1">
                        {metadataChips.map((chip) => (
                          <span
                            key={`${notif.id}-${chip.label}`}
                            className="inline-flex items-center px-2 py-0.5 text-[11px] bg-gray-100 text-gray-700 rounded border border-gray-200"
                          >
                            <span className="text-gray-500 mr-1">{chip.label}:</span>
                            <span className="font-medium">{chip.value}</span>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="flex sm:flex-col items-center sm:items-end gap-2 shrink-0">
                    {navigable && (
                      <button
                        type="button"
                        onClick={() => void handleOpenNotification(notif)}
                        className="inline-flex items-center px-3 py-1.5 text-xs font-semibold bg-brand-50 text-brand-700 border border-brand-200 rounded-lg hover:bg-brand-100 transition-colors"
                      >
                        Open
                        <ArrowUpRight className="w-3.5 h-3.5 ml-1" />
                      </button>
                    )}

                    {!notif.is_read ? (
                      <button
                        type="button"
                        disabled={markingId === notif.id}
                        onClick={() => void handleMarkOneRead(notif)}
                        className="inline-flex items-center px-2.5 py-1.5 text-xs font-medium text-gray-700 bg-white border border-gray-200 rounded-lg hover:bg-gray-50 disabled:opacity-50"
                      >
                        {markingId === notif.id ? (
                          <Loader2 className="w-3.5 h-3.5 mr-1 animate-spin" />
                        ) : (
                          <Check className="w-3.5 h-3.5 mr-1 text-brand-600" />
                        )}
                        Mark read
                      </button>
                    ) : (
                      <span
                        className="text-[11px] text-gray-400"
                        title={notif.read_at ? formatNotificationFullTimestamp(notif.read_at) : undefined}
                      >
                        Read
                      </span>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Pagination */}
      {totalCount > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-gray-100 text-xs text-gray-600">
          <span>
            Showing page <span className="font-semibold text-gray-900">{page}</span> of{' '}
            <span className="font-semibold text-gray-900">{totalPages}</span> ({totalCount} total)
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!hasPrevious || loading || page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="inline-flex items-center px-2.5 py-1.5 border border-gray-200 rounded-lg bg-white hover:bg-gray-50 disabled:opacity-40"
            >
              <ChevronLeft className="w-4 h-4 mr-0.5" />
              Previous
            </button>
            <button
              type="button"
              disabled={!hasNext || loading}
              onClick={() => setPage((p) => p + 1)}
              className="inline-flex items-center px-2.5 py-1.5 border border-gray-200 rounded-lg bg-white hover:bg-gray-50 disabled:opacity-40"
            >
              Next
              <ChevronRight className="w-4 h-4 ml-0.5" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
