import { lazy, Suspense } from 'react';
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom';
import { ToastViewport } from '../components/Toast';
import { GalleryPage } from '../features/gallery/GalleryPage';
import { Providers } from './providers';
import { ThemeToggle } from './ThemeToggle';
import './app.css';

import { loadWorkspace } from './lazyRoutes';
const WorkspacePage = lazy(() => loadWorkspace().then((m) => ({ default: m.WorkspacePage })));
const ComponentCatalogue = lazy(() =>
  import('../features/dev/ComponentCatalogue').then((m) => ({ default: m.ComponentCatalogue })),
);
const FieldPage = lazy(() =>
  import('../features/field/FieldPage').then((m) => ({ default: m.FieldPage })),
);

function WorkspaceFallback() {
  return (
    <div className="route-loading" role="status">
      Loading 3D workspace…
    </div>
  );
}

export function App() {
  return (
    <Providers>
      <BrowserRouter>
        <div className="app">
          <header className="topbar">
            <Link to="/" className="brand" aria-label="SensorSense home">
              <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
                <circle cx="12" cy="12" r="3" fill="currentColor" />
                <path
                  d="M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                />
              </svg>
              SensorSense
            </Link>
            <ThemeToggle />
          </header>
          <main className="app-main">
            <Routes>
              <Route path="/" element={<GalleryPage />} />
              <Route
                path="/assets/:assetId"
                element={
                  <Suspense fallback={<WorkspaceFallback />}>
                    <WorkspacePage />
                  </Suspense>
                }
              />
              <Route
                path="/dev/components"
                element={
                  <Suspense
                    fallback={
                      <div className="route-loading" role="status">
                        Loading component catalogue…
                      </div>
                    }
                  >
                    <ComponentCatalogue />
                  </Suspense>
                }
              />
              <Route
                path="/field/:assetId"
                element={
                  <Suspense
                    fallback={
                      <div className="route-loading" role="status">
                        Loading field page…
                      </div>
                    }
                  >
                    <FieldPage />
                  </Suspense>
                }
              />
              <Route path="*" element={<GalleryPage />} />
            </Routes>
          </main>
          <ToastViewport />
        </div>
      </BrowserRouter>
    </Providers>
  );
}
