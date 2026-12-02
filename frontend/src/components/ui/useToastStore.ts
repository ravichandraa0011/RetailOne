import { create } from 'zustand';

export type ToastTone = 'success' | 'error' | 'info' | 'warning';

export interface ToastItem {
  id: string;
  title: string;
  description?: string;
  tone: ToastTone;
}

interface ToastState {
  toasts: ToastItem[];
  push: (toast: Omit<ToastItem, 'id'>) => void;
  dismiss: (id: string) => void;
  success: (title: string, description?: string) => void;
  error: (title: string, description?: string) => void;
  info: (title: string, description?: string) => void;
  warning: (title: string, description?: string) => void;
}

let toastSeq = 0;

export const useToastStore = create<ToastState>((set) => ({
  toasts: [],
  push: ({ title, description, tone }) => {
    const id = `r1-toast-${++toastSeq}`;
    set((state) => ({
      toasts: [...state.toasts.slice(-3), { id, title, description, tone }],
    }));
    window.setTimeout(() => {
      set((state) => ({
        toasts: state.toasts.filter((t) => t.id !== id),
      }));
    }, 4500);
  },
  dismiss: (id) =>
    set((state) => ({
      toasts: state.toasts.filter((t) => t.id !== id),
    })),
  success: (title, description) =>
    useToastStore.getState().push({ title, description, tone: 'success' }),
  error: (title, description) =>
    useToastStore.getState().push({ title, description, tone: 'error' }),
  info: (title, description) =>
    useToastStore.getState().push({ title, description, tone: 'info' }),
  warning: (title, description) =>
    useToastStore.getState().push({ title, description, tone: 'warning' }),
}));
