import { useEffect, useState } from 'react';

/** Whether the window matches a media query; `fallback` where there is no window to measure (tests). */
export const useMediaQuery = (query: string, fallback = false): boolean => {
  const [matches, setMatches] = useState(() => (window.matchMedia ? window.matchMedia(query).matches : fallback));
  useEffect(() => {
    if (!window.matchMedia) return;
    const media = window.matchMedia(query);
    const update = () => setMatches(media.matches);
    update();
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, [query]);
  return matches;
};

/** A phone: the bottom bar in place of the sidebar and tabs, lists in place of wide tables. */
export const usePhone = () => useMediaQuery('(max-width: 767px)');
