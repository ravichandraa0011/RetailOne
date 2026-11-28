import React from 'react';

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  ErrorBoundaryState
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, message: '' };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      message: error?.message || 'An unexpected interface error occurred.',
    };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    console.error('Unhandled RetailOne UI error:', error, info);
  }

  handleReload = (): void => {
    window.location.reload();
  };

  render(): React.ReactNode {
    if (this.state.hasError) {
      return (
        <div
          role="alert"
          className="min-h-screen bg-slate-50 flex items-center justify-center p-6"
        >
          <div className="max-w-md w-full bg-white border border-red-200 rounded-xl shadow-sm p-6 space-y-4">
            <div className="flex items-center space-x-2">
              <div className="w-8 h-8 rounded-lg bg-red-100 text-red-700 font-bold flex items-center justify-center">
                !
              </div>
              <h1 className="text-lg font-bold text-gray-900">Something went wrong</h1>
            </div>
            <p className="text-sm text-gray-600">
              RetailOne encountered an unexpected rendering error. Reload the workspace to restore
              your session cleanly.
            </p>
            {this.state.message && (
              <p className="text-xs font-mono bg-red-50 text-red-700 px-3 py-2 rounded border border-red-100 break-words">
                {this.state.message}
              </p>
            )}
            <div className="flex justify-end">
              <button
                type="button"
                onClick={this.handleReload}
                className="px-4 py-2 bg-brand-600 hover:bg-brand-700 text-white text-sm font-medium rounded-lg"
              >
                Reload Application
              </button>
            </div>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
