import { useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { type Palette, PALETTES } from '../types'
import { viewportOptions, fadeUpItem, staggerContainer } from '../lib/animations'

interface BrandSystemProps {
  activePalette: Palette
  onPaletteChange: (p: Palette) => void
}

export default function BrandSystem({ activePalette, onPaletteChange }: BrandSystemProps) {
  const shouldReduce = useReducedMotion()
  const [hoveredSwatch, setHoveredSwatch] = useState<string | null>(null)

  const current = PALETTES.find((p) => p.id === activePalette)!

  return (
    <section
      id="brand"
      aria-label="Brand system section"
      className="py-24 lg:py-36"
    >
      <div className="max-w-[1280px] mx-auto px-6">

        {/* ── Two-column layout ──────────────────────────────────── */}
        <div className="grid grid-cols-1 lg:grid-cols-[1fr_1fr] gap-16 lg:gap-24 items-start">

          {/* Left: Copy ──────────────────────────────────────────── */}
          <motion.div
            variants={shouldReduce ? undefined : staggerContainer}
            initial={shouldReduce ? false : 'hidden'}
            whileInView="visible"
            viewport={viewportOptions}
            className="flex flex-col gap-6"
          >
            {/* Section label */}
            <motion.span
              variants={shouldReduce ? undefined : fadeUpItem}
              className="font-mono-label text-[10px] uppercase tracking-[0.2em]"
              style={{
                fontFamily: "'DM Mono', monospace",
                color: 'var(--accent)',
                transition: 'color 0.5s cubic-bezier(0.23,1,0.32,1)',
              }}
            >
              Brand System
            </motion.span>

            {/* Headline */}
            <motion.h2
              variants={shouldReduce ? undefined : fadeUpItem}
              className="font-display font-semibold text-[clamp(2rem,4vw,3rem)] leading-[1.08] tracking-[-0.04em] text-[var(--soft-white)]"
              style={{ fontFamily: "'Space Grotesk', sans-serif" }}
            >
              A brand with a{' '}
              <em
                className="not-italic"
                style={{
                  color: 'var(--accent)',
                  transition: 'color 0.5s cubic-bezier(0.23,1,0.32,1)',
                }}
              >
                point of view.
              </em>
            </motion.h2>

            {/* Body */}
            <motion.p
              variants={shouldReduce ? undefined : fadeUpItem}
              className="text-[1.0625rem] leading-[1.7] text-[var(--smoke)] max-w-[400px]"
              style={{ fontFamily: "'Manrope', sans-serif" }}
            >
              Minimal on the surface. Kinetic underneath. Prompt to Short is designed to
              feel like a creative instrument—not another noisy AI dashboard.
            </motion.p>

            {/* Active palette info */}
            <motion.div
              variants={shouldReduce ? undefined : fadeUpItem}
              className="pt-2"
            >
              <p
                className="font-mono-label text-[10px] uppercase tracking-[0.18em] text-[var(--smoke)] opacity-60 mb-1"
                style={{ fontFamily: "'DM Mono', monospace" }}
              >
                Active palette
              </p>
              <p
                className="font-mono-label text-[13px] tracking-[0.04em]"
                style={{
                  fontFamily: "'DM Mono', monospace",
                  color: 'var(--accent)',
                  transition: 'color 0.5s cubic-bezier(0.23,1,0.32,1)',
                }}
              >
                {current.label}
              </p>
            </motion.div>
          </motion.div>

          {/* Right: Palette selector ─────────────────────────────── */}
          <motion.div
            initial={shouldReduce ? false : { opacity: 0, x: 20 }}
            whileInView={{ opacity: 1, x: 0 }}
            transition={{ duration: 0.65, ease: [0.23, 1, 0.32, 1], delay: 0.15 }}
            viewport={viewportOptions}
            className="flex flex-col gap-6"
          >
            {/* Palette label */}
            <p
              className="font-mono-label text-[10px] uppercase tracking-[0.2em] text-[var(--smoke)] opacity-60"
              style={{ fontFamily: "'DM Mono', monospace" }}
            >
              Campaign Palettes
            </p>

            {/* Swatches */}
            <div className="flex flex-col gap-3" role="group" aria-label="Select palette">
              {PALETTES.map((palette) => {
                const isActive = palette.id === activePalette
                const isHovered = hoveredSwatch === palette.id

                return (
                  <motion.button
                    key={palette.id}
                    role="radio"
                    aria-checked={isActive}
                    onClick={() => onPaletteChange(palette.id)}
                    onMouseEnter={() => setHoveredSwatch(palette.id)}
                    onMouseLeave={() => setHoveredSwatch(null)}
                    whileTap={shouldReduce ? {} : { scale: 0.98 }}
                    className={[
                      'flex items-center gap-4 px-4 py-3.5 rounded-lg border text-left w-full outline-none',
                      'transition-all duration-300 cursor-pointer',
                      'focus-visible:ring-2',
                      isActive
                        ? 'border-[var(--accent)] bg-white/[0.03]'
                        : 'border-white/[0.07] hover:border-white/[0.15] hover:bg-white/[0.02]',
                    ].join(' ')}
                    style={{
                      boxShadow: isActive ? '0 0 24px var(--accent-glow)' : 'none',
                      transition: 'all 0.3s cubic-bezier(0.23,1,0.32,1)',
                    }}
                  >
                    {/* Swatch circle */}
                    <div
                      className="w-8 h-8 rounded-full flex-shrink-0 border-2 transition-transform duration-300"
                      style={{
                        backgroundColor: palette.accent,
                        borderColor: isActive || isHovered ? palette.soft : 'transparent',
                        transform: isHovered ? 'scale(1.1)' : 'scale(1)',
                        boxShadow: isActive
                          ? `0 0 12px ${palette.accent}55`
                          : 'none',
                      }}
                      aria-hidden="true"
                    />

                    {/* Labels */}
                    <div className="flex flex-col gap-0.5 flex-1 min-w-0">
                      <span
                        className="font-display text-[13px] font-medium tracking-[-0.02em] text-[var(--soft-white)]"
                        style={{ fontFamily: "'Space Grotesk', sans-serif" }}
                      >
                        {palette.label}
                      </span>
                      <span
                        className="font-mono-label text-[10px] tracking-[0.1em] opacity-50"
                        style={{
                          fontFamily: "'DM Mono', monospace",
                          color: isActive ? palette.accent : 'var(--smoke)',
                          transition: 'color 0.3s cubic-bezier(0.23,1,0.32,1)',
                        }}
                      >
                        {palette.hex}
                      </span>
                    </div>

                    {/* Soft accent bar */}
                    <div
                      className="w-4 h-4 rounded-sm flex-shrink-0 opacity-60"
                      style={{ backgroundColor: palette.soft }}
                      aria-hidden="true"
                    />

                    {/* Active indicator */}
                    {isActive && (
                      <div
                        className="w-1.5 h-1.5 rounded-full flex-shrink-0"
                        style={{ backgroundColor: palette.accent }}
                        aria-hidden="true"
                      />
                    )}
                  </motion.button>
                )
              })}
            </div>

            {/* Typography specimen */}
            <div
              className="mt-4 p-5 rounded-lg border flex flex-col gap-3"
              style={{ borderColor: 'rgba(244,244,242,0.06)', backgroundColor: 'rgba(244,244,242,0.02)' }}
            >
              <p
                className="font-mono-label text-[9px] uppercase tracking-[0.2em] text-[var(--smoke)] opacity-50"
                style={{ fontFamily: "'DM Mono', monospace" }}
              >
                Type specimen
              </p>
              <p
                className="font-display font-medium text-[1.25rem] tracking-[-0.035em] text-[var(--soft-white)]"
                style={{ fontFamily: "'Space Grotesk', sans-serif" }}
              >
                Sharp prompt.
              </p>
              <p
                className="text-[0.8125rem] text-[var(--smoke)] leading-[1.6]"
                style={{ fontFamily: "'Manrope', sans-serif" }}
              >
                Finished direction.
              </p>
              <p
                className="font-mono-label text-[10px] tracking-[0.15em]"
                style={{
                  fontFamily: "'DM Mono', monospace",
                  color: 'var(--accent)',
                  transition: 'color 0.5s cubic-bezier(0.23,1,0.32,1)',
                }}
              >
                DM MONO / METADATA LABEL
              </p>
            </div>
          </motion.div>
        </div>
      </div>
    </section>
  )
}
