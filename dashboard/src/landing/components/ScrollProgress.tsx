import { useEffect, useState } from 'react'

export default function ScrollProgress() {
  const [pct, setPct] = useState(0)

  useEffect(() => {
    let raf = 0
    const onScroll = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => {
        const max = document.documentElement.scrollHeight - innerHeight
        setPct(max > 0 ? Math.min(100, (scrollY / max) * 100) : 0)
      })
    }
    onScroll()
    addEventListener('scroll', onScroll, { passive: true })
    addEventListener('resize', onScroll)
    return () => { removeEventListener('scroll', onScroll); removeEventListener('resize', onScroll); cancelAnimationFrame(raf) }
  }, [])

  return (
    <div className="fixed top-0 left-0 right-0 z-[80] pointer-events-none" aria-hidden="true">
      <div
        className="h-[2px] origin-left bg-gradient-to-r from-blue-500 via-sky-400 to-indigo-400 transition-transform duration-100 ease-linear"
        style={{ transform: `scaleX(${pct / 100})` }}
      />
    </div>
  )
}
