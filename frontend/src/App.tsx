import React from 'react';

export const App: React.FC = () => {
  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50">
      <div className="text-center p-8 bg-white rounded-lg shadow-sm border border-gray-200">
        <h1 className="text-2xl font-bold text-gray-900">RetailOne Foundation</h1>
        <p className="mt-2 text-sm text-gray-600">
          Modular Monolith project foundation initialized.
        </p>
      </div>
    </div>
  );
};

export default App;
