import { useEffect, useRef } from 'react';

/** Runs `onScroll` once on mount, then on every scroll (any scroller) and resize. */
export function useScroll(onScroll: () => void) {
  const cb = useRef(onScroll);
  cb.current = onScroll;
  useEffect(() => {
    const run = () => cb.current();
    run();
    document.addEventListener('scroll', run, { capture: true, passive: true });
    window.addEventListener('resize', run);
    return () => {
      document.removeEventListener('scroll', run, { capture: true });
      window.removeEventListener('resize', run);
    };
  }, []);
}
