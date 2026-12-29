import { lazy, Suspense, useEffect, useRef, type ReactNode } from 'react';
import { BrowserRouter, Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router';
import { ToastViewport } from '../components/Toast';
import { GalleryPage } from '../features/gallery/GalleryPage';
import { CookieConsent } from './CookieConsent';
import { Providers } from './providers';
import { ThemeToggle } from './ThemeToggle';
import './app.css';

import { loadWorkspace } from './lazyRoutes';
const LandingPage = lazy(() =>
  import('../features/landing/LandingPage').then((m) => ({ default: m.LandingPage })),
);
const WorkspacePage = lazy(() => loadWorkspace().then((m) => ({ default: m.WorkspacePage })));
const ComponentCatalogue = lazy(() =>
  import('../features/dev/ComponentCatalogue').then((m) => ({ default: m.ComponentCatalogue })),
);
const FieldPage = lazy(() =>
  import('../features/field/FieldPage').then((m) => ({ default: m.FieldPage })),
);

function Lazy({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="route-loading" role="status">
          {label}
        </div>
      }
    >
      {children}
    </Suspense>
  );
}

/** `/` was the gallery: filtered links people saved (`/?type=dam`) still open it. */
function Home() {
  const { search } = useLocation();
  const q = new URLSearchParams(search);
  if (q.has('type') || q.has('q')) return <Navigate to={`/assets${search}`} replace />;
  return (
    <Lazy label="Loading…">
      <LandingPage />
    </Lazy>
  );
}

export function Shell() {
  const { pathname } = useLocation();
  const landing = pathname === '/';
  const main = useRef<HTMLElement>(null);
  // <main> is the scroller and outlives the routes: start each page at its top.
  useEffect(() => {
    if (main.current) main.current.scrollTop = 0;
  }, [pathname]);

  return (
    <div className={landing ? 'app is-landing theme-light' : 'app'}>
      <CookieConsent />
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
        <nav className="topnav" aria-label="Main">
          <NavLink to="/assets" end>
            Assets
          </NavLink>
        </nav>
        {!landing && <ThemeToggle />}
      </header>
      <main className="app-main" ref={main}>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/assets" element={<GalleryPage />} />
          <Route
            path="/assets/:assetId"
            element={
              <Lazy label="Loading 3D workspace…">
                <WorkspacePage />
              </Lazy>
            }
          />
          <Route
            path="/dev/components"
            element={
              <Lazy label="Loading component catalogue…">
                <ComponentCatalogue />
              </Lazy>
            }
          />
          <Route
            path="/field/:assetId"
            element={
              <Lazy label="Loading field page…">
                <FieldPage />
              </Lazy>
            }
          />
          <Route path="*" element={<GalleryPage />} />
        </Routes>
      </main>
      <ToastViewport />
    </div>
  );
}

export function App() {
  return (
    <Providers>
      <BrowserRouter>
        <Shell />
      </BrowserRouter>
    </Providers>
  );
}
