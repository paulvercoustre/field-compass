import React from 'react';

/**
 * The logo: a grid of submissions, and a needle pointing at the one worth a
 * look. The same drawing as site/logo.svg, for the sidebar and sign-in page.
 * The browser tab has a simpler one (index.html, site/favicon.svg).
 */
export const LogoTile: React.FC<{ size?: 'sm' | 'lg' }> = ({ size = 'sm' }) => (
  <svg className={`flex-shrink-0 ${size === 'lg' ? 'h-11 w-11' : 'h-7 w-7'}`} viewBox="0 0 64 64" aria-hidden="true">
    <rect width="64" height="64" rx="14.5" fill="#4f46e5" />
    <g transform="translate(11 12.2) scale(0.64)">
      <g fill="#a5b4fc">
        <circle cx="10" cy="10" r="5.4" />
        <circle cx="32" cy="10" r="5.4" />
        <circle cx="10" cy="32" r="5.4" />
        <circle cx="54" cy="32" r="5.4" />
        <circle cx="32" cy="54" r="5.4" />
        <circle cx="54" cy="54" r="5.4" />
      </g>
      <path
        d="M45.8 18.2 35.2 40.8 10.4 53.6 23.2 28.8Z"
        fill="#fff"
        stroke="#fff"
        strokeWidth="2.6"
        strokeLinejoin="round"
      />
      <circle cx="54" cy="10" r="7.6" fill="#fbbf24" />
    </g>
  </svg>
);
