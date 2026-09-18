import { useRef, useCallback } from 'react'

/** Subtle 3D tilt that follows the pointer. rAF-throttled, reduced-motion safe. */
export function useTilt(maxDeg = 7) {
  const ref = useRef<HTMLDivElement>(null)
  const raf = useRef(0)

  const onMove = useCallback((e: React.PointerEvent) => {
    const el = ref.current
    if (!el) return
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const r = el.getBoundingClientRect()
    const px = (e.clientX - r.left) / r.width - 0.5
    const py = (e.clientY - r.top) / r.height - 0.5
    cancelAnimationFrame(raf.current)
    raf.current = requestAnimationFrame(() => {
      el.style.transform = `perspective(1100px) rotateX(${(-py * maxDeg).toFixed(2)}deg) rotateY(${(px * maxDeg).toFixed(2)}deg)`
    })
  }, [maxDeg])

  const onLeave = useCallback(() => {
    const el = ref.current
    if (!el) return
    cancelAnimationFrame(raf.current)
    el.style.transform = 'rotateX(0deg) rotateY(0deg)'
  }, [])

  return { ref, onMouseMove: onMove, onMouseLeave: onLeave }
}
