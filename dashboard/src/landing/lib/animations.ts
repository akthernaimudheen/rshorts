import type { Variants } from 'motion/react'

/* ─── Ease curve matching the brand spec ──────────────────────────── */
const ease = [0.23, 1, 0.32, 1] as const

/* ─── Staggered container ─────────────────────────────────────────── */
export const staggerContainer: Variants = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: {
      staggerChildren: 0.08,
      delayChildren: 0.1,
    },
  },
}

/* ─── Fade-up item (hero text) ────────────────────────────────────── */
export const fadeUpItem: Variants = {
  hidden: { opacity: 0, y: 22 },
  visible: {
    opacity: 1,
    y: 0,
    transition: {
      duration: 0.65,
      ease,
    },
  },
}

/* ─── Scale-in (hero visual) ──────────────────────────────────────── */
export const scaleIn: Variants = {
  hidden: { opacity: 0, scale: 0.96 },
  visible: {
    opacity: 1,
    scale: 1,
    transition: {
      duration: 0.8,
      ease,
      delay: 0.2,
    },
  },
}

/* ─── Fade-in (generic) ───────────────────────────────────────────── */
export const fadeIn: Variants = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: { duration: 0.6, ease },
  },
}

/* ─── Slide in from left ──────────────────────────────────────────── */
export const slideInLeft: Variants = {
  hidden: { opacity: 0, x: -24 },
  visible: {
    opacity: 1,
    x: 0,
    transition: { duration: 0.6, ease },
  },
}

/* ─── Viewport trigger defaults ───────────────────────────────────── */
export const viewportOptions = {
  once: true,
  margin: '-60px',
}
