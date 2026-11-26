import { apiClient } from '../../services/api';
import { PaginatedResponse } from '../marketplace/types';
import {
  MarkAllReadResponse,
  NotificationItem,
  NotificationListParams,
  UnreadCountResponse,
} from './types';

export const notificationsApi = {
  list: async (
    params: NotificationListParams = {}
  ): Promise<PaginatedResponse<NotificationItem>> => {
    const query: Record<string, string | number | boolean> = {};
    if (params.page !== undefined) query.page = params.page;
    if (params.page_size !== undefined) query.page_size = params.page_size;
    if (params.is_read !== undefined) query.is_read = params.is_read;
    if (params.category) query.category = params.category;
    if (params.organization_id) query.organization_id = params.organization_id;

    const res = await apiClient.get<PaginatedResponse<NotificationItem>>(
      '/api/v1/notifications/',
      { params: query }
    );
    return res.data;
  },

  getUnreadCount: async (organizationId?: string): Promise<UnreadCountResponse> => {
    const params = organizationId ? { organization_id: organizationId } : undefined;
    const res = await apiClient.get<UnreadCountResponse>(
      '/api/v1/notifications/unread-count/',
      { params }
    );
    return res.data;
  },

  getDetail: async (notificationId: string): Promise<NotificationItem> => {
    const res = await apiClient.get<NotificationItem>(
      `/api/v1/notifications/${notificationId}/`
    );
    return res.data;
  },

  markAsRead: async (notificationId: string): Promise<NotificationItem> => {
    const res = await apiClient.post<NotificationItem>(
      `/api/v1/notifications/${notificationId}/read/`
    );
    return res.data;
  },

  markAllAsRead: async (organizationId?: string): Promise<MarkAllReadResponse> => {
    const body = organizationId ? { organization_id: organizationId } : {};
    const res = await apiClient.post<MarkAllReadResponse>(
      '/api/v1/notifications/mark-all-read/',
      body
    );
    return res.data;
  },
};
