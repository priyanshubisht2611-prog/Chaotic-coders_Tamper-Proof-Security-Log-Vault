import React from 'react';
import { motion, Variants } from 'framer-motion';

/** How one crack line is drawn in: final opacity and timing. */
interface CrackTiming {
  opacity: number;
  duration: number;
  delay: number;
}

/**
 * The SVG paths draw themselves in via `pathLength`. The animation targets
 * live in a typed `Variants` object and the elements only reference the
 * labels "hidden" / "visible". Passing `{ pathLength }` objects straight to
 * `initial` / `animate` on motion.path made `tsc -b` fail with some
 * framer-motion / @types/react combinations (TS2322, pathLength vs
 * CustomValueType); variant labels avoid that prop typing entirely.
 */
const crackVariants: Variants = {
  hidden: { pathLength: 0, opacity: 0 },
  visible: (t: CrackTiming) => ({
    pathLength: 1,
    opacity: t.opacity,
    transition: { duration: t.duration, delay: t.delay, ease: 'easeOut' },
  }),
};

interface CrackPath {
  label: string;
  d: string;
  stroke: string;
  strokeWidth: number;
  join?: 'round';
  timing: CrackTiming;
}

const CRACK_PATHS: CrackPath[] = [
  {
    label: 'radiating fracture lines',
    d: 'M100 60 L20 15 M100 60 L180 20 M100 60 L190 100 M100 60 L30 110 M100 60 L100 10 M100 60 L100 115 M100 60 L140 5 M100 60 L60 118 M100 60 L10 65 M100 60 L195 55',
    stroke: '#e11d2e',
    strokeWidth: 1.6,
    timing: { opacity: 0.85, duration: 0.7, delay: 0 },
  },
  {
    label: 'inner web ring',
    d: 'M80 48 L100 42 L120 48 L125 65 L118 78 L100 82 L82 78 L75 62 Z',
    stroke: '#ff4d5a',
    strokeWidth: 1.2,
    join: 'round',
    timing: { opacity: 0.75, duration: 0.8, delay: 0.15 },
  },
  {
    label: 'outer web ring',
    d: 'M55 35 L100 25 L145 35 L160 65 L145 95 L100 102 L55 95 L40 62 Z',
    stroke: '#e11d2e',
    strokeWidth: 1.0,
    join: 'round',
    timing: { opacity: 0.65, duration: 0.9, delay: 0.25 },
  },
  {
    label: 'secondary filaments',
    d: 'M30 20 L55 35 M170 30 L145 35 M175 90 L145 95 M40 100 L55 95',
    stroke: '#ff6b77',
    strokeWidth: 0.8,
    timing: { opacity: 0.6, duration: 0.8, delay: 0.35 },
  },
];

/** Decorative "cracked glass" overlay on a tampered window card. */
export const SpiderWebCrack: React.FC = () => (
  <div className="absolute inset-0 pointer-events-none overflow-hidden z-20 rounded-xl" aria-hidden="true">
    <svg viewBox="0 0 200 120" fill="none" xmlns="http://www.w3.org/2000/svg" className="w-full h-full">
      {CRACK_PATHS.map((p) => (
        <motion.path
          key={p.label}
          d={p.d}
          stroke={p.stroke}
          strokeWidth={p.strokeWidth}
          strokeLinecap="round"
          strokeLinejoin={p.join}
          variants={crackVariants}
          custom={p.timing}
          initial="hidden"
          animate="visible"
        />
      ))}
    </svg>
  </div>
);
