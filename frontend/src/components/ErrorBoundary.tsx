import React from 'react';
import { RefreshCw, ShieldAlert } from 'lucide-react';

interface ErrorBoundaryProps {
  children: React.ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || 'An unexpected rendering error occurred.',
    };
  }

  handleReload = () => {
    this.setState({ hasError: false, errorMessage: '' });
    if (typeof window !== 'undefined') {
      window.location.reload();
    }
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-canvas flex items-center justify-center p-6">
          <div
            role="alert"
            className="max-w-md w-full r1-surface border-rose-200 p-7 text-center space-y-4 r1-modal-in"
          >
            <div className="w-12 h-12 mx-auto rounded-2xl bg-rose-50 border border-rose-200 flex items-center justify-center">
              <ShieldAlert className="w-6 h-6 text-rose-600" />
            </div>
            <h1 className="text-lg font-bold text-ink-900">Something went wrong</h1>
            <p className="text-sm text-ink-500 leading-relaxed">
              The interface encountered an unexpected error. Your active session remains protected.
            </p>
            <div className="p-2.5 bg-stone-50 border border-stone-200 rounded-lg text-xs text-ink-500 font-mono break-words">
              {this.state.errorMessage}
            </div>
            <button type="button" onClick={this.handleReload} className="r1-btn-primary">
              <RefreshCw className="w-4 h-4" />
              Reload Application
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
