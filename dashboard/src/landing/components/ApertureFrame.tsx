import { motion, useReducedMotion } from 'motion/react'

/**
 * ApertureFrame — the hero's right-column visual.
 * Four sharp angular geometric cuts forming a "frame within a frame"
 * — cinematic, dark, with electric-blue edges and metadata labels.
 * Rendered as inline SVG; decorative elements hidden from screen readers.
 */
export default function ApertureFrame() {
  const shouldReduce = useReducedMotion()

  return (
    <div className="relative w-full aspect-square max-w-[560px] mx-auto select-none">
      {/* Outer glow halo */}
      <div
        className="absolute inset-0 rounded-sm pointer-events-none"
        style={{
          boxShadow: '0 0 120px 0 var(--accent-glow)',
          transition: 'box-shadow 0.5s cubic-bezier(0.23,1,0.32,1)',
        }}
        aria-hidden="true"
      />

      {/* Main SVG frame */}
      <motion.svg
        viewBox="0 0 500 500"
        xmlns="http://www.w3.org/2000/svg"
        className="w-full h-full"
        aria-hidden="true"
        whileHover={shouldReduce ? {} : { scale: 1.025, filter: 'brightness(1.08)' }}
        transition={{ duration: 0.4, ease: [0.23, 1, 0.32, 1] }}
        style={{ transformOrigin: 'center' }}
      >
        <defs>
          {/* Outer rect clip */}
          <clipPath id="outer-clip">
            <rect x="0" y="0" width="500" height="500" />
          </clipPath>

          {/* Accent glow filter */}
          <filter id="glow" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>

          {/* Subtle edge glow for blades */}
          <filter id="edge-glow" x="-10%" y="-10%" width="120%" height="120%">
            <feGaussianBlur stdDeviation="1.5" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        {/* ── Dark field background ─────────────────────────────── */}
        <rect width="500" height="500" fill="#06070A" />

        {/* ── Subtle grid lines ─────────────────────────────────── */}
        {/* Vertical center */}
        <line x1="250" y1="0" x2="250" y2="500" stroke="rgba(255,255,255,0.03)" strokeWidth="1" />
        {/* Horizontal center */}
        <line x1="0" y1="250" x2="500" y2="250" stroke="rgba(255,255,255,0.03)" strokeWidth="1" />
        {/* Outer border */}
        <rect x="0.5" y="0.5" width="499" height="499" fill="none" stroke="rgba(255,255,255,0.05)" strokeWidth="1" />

        {/* ── Four angular blade cuts ───────────────────────────── */}
        {/* Each blade is a quadrilateral cut from one corner toward center */}
        {/* The open hexagonal "hole" in the middle is the aperture opening */}

        {/* Top blade */}
        <path
          d="M 0 0 L 500 0 L 370 130 L 130 130 Z"
          fill="#0D0F14"
          stroke="var(--accent)"
          strokeWidth="1.2"
          filter="url(#edge-glow)"
        />
        {/* Right blade */}
        <path
          d="M 500 0 L 500 500 L 370 370 L 370 130 Z"
          fill="#0A0C10"
          stroke="var(--accent)"
          strokeWidth="1.2"
          filter="url(#edge-glow)"
        />
        {/* Bottom blade */}
        <path
          d="M 500 500 L 0 500 L 130 370 L 370 370 Z"
          fill="#0D0F14"
          stroke="var(--accent)"
          strokeWidth="1.2"
          filter="url(#edge-glow)"
        />
        {/* Left blade */}
        <path
          d="M 0 500 L 0 0 L 130 130 L 130 370 Z"
          fill="#0A0C10"
          stroke="var(--accent)"
          strokeWidth="1.2"
          filter="url(#edge-glow)"
        />

        {/* ── Inner aperture rectangle ──────────────────────────── */}
        <rect
          x="130"
          y="130"
          width="240"
          height="240"
          fill="none"
          stroke="var(--accent)"
          strokeWidth="1.5"
          opacity="0.8"
        />

        {/* ── Inner field (the "shot") ──────────────────────────── */}
        <rect x="131" y="131" width="238" height="238" fill="#08090B" />

        {/* Corner cross-hair accents */}
        {/* Top-left */}
        <line x1="130" y1="150" x2="130" y2="130" stroke="var(--accent-soft, #8EA6FF)" strokeWidth="1" opacity="0.6" />
        <line x1="130" y1="130" x2="150" y2="130" stroke="var(--accent-soft, #8EA6FF)" strokeWidth="1" opacity="0.6" />
        {/* Top-right */}
        <line x1="370" y1="150" x2="370" y2="130" stroke="var(--accent-soft, #8EA6FF)" strokeWidth="1" opacity="0.6" />
        <line x1="370" y1="130" x2="350" y2="130" stroke="var(--accent-soft, #8EA6FF)" strokeWidth="1" opacity="0.6" />
        {/* Bottom-right */}
        <line x1="370" y1="350" x2="370" y2="370" stroke="var(--accent-soft, #8EA6FF)" strokeWidth="1" opacity="0.6" />
        <line x1="370" y1="370" x2="350" y2="370" stroke="var(--accent-soft, #8EA6FF)" strokeWidth="1" opacity="0.6" />
        {/* Bottom-left */}
        <line x1="130" y1="350" x2="130" y2="370" stroke="var(--accent-soft, #8EA6FF)" strokeWidth="1" opacity="0.6" />
        <line x1="130" y1="370" x2="150" y2="370" stroke="var(--accent-soft, #8EA6FF)" strokeWidth="1" opacity="0.6" />

        {/* ── Center reticle ────────────────────────────────────── */}
        <circle cx="250" cy="250" r="8" fill="none" stroke="var(--accent)" strokeWidth="1" opacity="0.5" />
        <circle cx="250" cy="250" r="2" fill="var(--accent)" opacity="0.7" />
        {/* Center cross */}
        <line x1="240" y1="250" x2="260" y2="250" stroke="var(--accent)" strokeWidth="0.8" opacity="0.4" />
        <line x1="250" y1="240" x2="250" y2="260" stroke="var(--accent)" strokeWidth="0.8" opacity="0.4" />

        {/* ── Diagonal accent lines on blades ───────────────────── */}
        <line x1="0" y1="0" x2="130" y2="130" stroke="var(--accent)" strokeWidth="0.5" opacity="0.25" />
        <line x1="500" y1="0" x2="370" y2="130" stroke="var(--accent)" strokeWidth="0.5" opacity="0.25" />
        <line x1="500" y1="500" x2="370" y2="370" stroke="var(--accent)" strokeWidth="0.5" opacity="0.25" />
        <line x1="0" y1="500" x2="130" y2="370" stroke="var(--accent)" strokeWidth="0.5" opacity="0.25" />
      </motion.svg>

      {/* ── Metadata labels ───────────────────────────────────── */}
      {/* Top-left label */}
      <div
        className="absolute top-3 left-3 pointer-events-none"
        aria-hidden="true"
      >
        <span className="font-mono-label text-[9px] uppercase tracking-[0.18em] text-[var(--smoke)] opacity-70">
          The Signature System
        </span>
      </div>

      {/* Top-right label */}
      <div
        className="absolute top-3 right-3 text-right pointer-events-none"
        aria-hidden="true"
      >
        <span className="font-mono-label text-[9px] uppercase tracking-[0.18em] text-[var(--accent)] opacity-80">
          Output / 001
        </span>
      </div>

      {/* Bottom-left label */}
      <div
        className="absolute bottom-3 left-3 pointer-events-none"
        aria-hidden="true"
      >
        <span className="font-mono-label text-[9px] uppercase tracking-[0.18em] text-[var(--smoke)] opacity-70">
          2560 × 1440
        </span>
      </div>

      {/* Bottom-right label */}
      <div
        className="absolute bottom-3 right-3 text-right pointer-events-none"
        aria-hidden="true"
      >
        <span className="font-mono-label text-[9px] uppercase tracking-[0.18em] text-[var(--smoke)] opacity-70">
          01 / 03
        </span>
      </div>
    </div>
  )
}
