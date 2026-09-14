import { useState, useEffect } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { Menu, X, Sparkles, ArrowRight, LayoutDashboard } from 'lucide-react'
import { useAuth } from '../context/AuthContext'
import EngineSettingsModal from './auth/EngineSettingsModal'

interface NavLink {
  label: string
  href: string
}

const navLinks: NavLink[] = [
  { label: 'Studio Playground', href: '#studio' },
  { label: 'Pipeline', href: '#pipeline' },
  { label: 'Features', href: '#features' },
  { label: 'Showcase', href: '#showcase' },
  { label: 'Pricing', href: '#pricing' },
  { label: 'FAQ', href: '#faq' },
]

export default function Nav() {
  const shouldReduce = useReducedMotion()
  const { user, isAuthenticated, openAuthModal, onOpenStudio } = useAuth()
  const [scrolled, setScrolled] = useState<boolean>(false)
  const [mobileOpen, setMobileOpen] = useState<boolean>(false)
  const [isSettingsOpen, setIsSettingsOpen] = useState<boolean>(false)

  useEffect(() => {
    const handleScroll = () => {
      setScrolled(window.scrollY > 20)
    }
    window.addEventListener('scroll', handleScroll, { passive: true })
    return () => window.removeEventListener('scroll', handleScroll)
  }, [])

  const handleOpenStudio = () => {
    if (onOpenStudio) {
      onOpenStudio()
    } else {
      window.location.href = '/app'
    }
  }

  return (
    <motion.header
      role="banner"
      initial={shouldReduce ? false : { y: -20, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
      transition={{ duration: 0.45, ease: [0.23, 1, 0.32, 1] }}
      className={`fixed top-0 left-0 right-0 z-50 w-full transition-all duration-300 ${
        scrolled
          ? 'border-b border-white/[0.08] bg-black/85 backdrop-blur-xl shadow-2xl py-3'
          : 'bg-transparent py-4'
      }`}
    >
      <nav
        role="navigation"
        aria-label="Main navigation"
        className="w-full max-w-[1280px] mx-auto px-4 sm:px-6 lg:px-8 flex items-center justify-between"
      >
        {/* Brand logo */}
        <a
          href="/"
          className="flex items-center gap-3 group outline-none"
          aria-label="PromptToShort home"
        >
          <motion.div
            whileHover={shouldReduce ? undefined : { rotate: 90 }}
            transition={{ duration: 0.35, ease: [0.23, 1, 0.32, 1] }}
            className="w-8 h-8 rounded-xl flex items-center justify-center bg-blue-600/10 border border-blue-500/20 shadow-[0_0_15px_rgba(36,87,255,0.3)]"
          >
            <svg width="20" height="20" viewBox="0 0 40 40" fill="none">
              <rect x="18" y="18" width="4" height="4" fill="#8EA6FF"/>
              <path d="M2 2 L16 2 L10 10 L2 16 Z" fill="#2457FF"/>
              <path d="M38 2 L24 2 L30 10 L38 16 Z" fill="#2457FF"/>
              <path d="M38 38 L24 38 L30 30 L38 24 Z" fill="#2457FF"/>
              <path d="M2 38 L16 38 L10 30 L2 24 Z" fill="#2457FF"/>
              <path d="M10 10 L14 12 L12 14 Z" fill="#8EA6FF" opacity="0.7"/>
              <path d="M30 10 L26 12 L28 14 Z" fill="#8EA6FF" opacity="0.7"/>
              <path d="M30 30 L26 28 L28 26 Z" fill="#8EA6FF" opacity="0.7"/>
              <path d="M10 30 L14 28 L12 26 Z" fill="#8EA6FF" opacity="0.7"/>
            </svg>
          </motion.div>
          <span
            className="font-display font-extrabold text-[17px] tracking-[-0.03em] text-white flex items-center gap-1.5"
            style={{ fontFamily: "'Space Grotesk', sans-serif" }}
          >
            PromptToShort
            <span className="text-[10px] px-1.5 py-0.5 rounded bg-blue-500/20 border border-blue-400/30 text-blue-400 font-mono font-medium">
              AI
            </span>
          </span>
        </a>

        {/* Desktop nav links */}
        <div className="hidden lg:flex items-center gap-1">
          {navLinks.map((link) => (
            <a
              key={link.href}
              href={link.href}
              className="px-3.5 py-2 text-xs font-medium text-zinc-300 hover:text-white transition-colors duration-200 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
            >
              {link.label}
            </a>
          ))}

          {/* Separator */}
          <div className="w-px h-4 bg-white/10 mx-2" aria-hidden="true" />

          {/* User Status / Studio Launch */}
          {isAuthenticated && user ? (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setIsSettingsOpen(true)}
                className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.1] border border-white/10 text-xs font-medium text-white transition-all shadow-sm outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                title="Engine Settings & API Key"
              >
                <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
                <span className="max-w-[100px] truncate">{user.name}</span>
                <span className="px-1.5 py-0.5 rounded bg-blue-500/20 text-blue-400 text-[10px] font-mono">
                  {user.creditsRemaining} cr
                </span>
              </button>

              <button
                type="button"
                onClick={handleOpenStudio}
                className="text-xs font-semibold py-2 px-4 rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white inline-flex items-center gap-1.5 shadow-[0_0_20px_rgba(37,99,235,0.4)] transition-all cursor-pointer"
              >
                <LayoutDashboard size={13} />
                <span>Open Studio</span>
                <ArrowRight size={13} strokeWidth={2} aria-hidden="true" />
              </button>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => openAuthModal('signin')}
                className="px-3 py-2 text-xs font-medium text-zinc-300 hover:text-white transition-colors duration-200 rounded-lg hover:bg-white/5 outline-none focus-visible:ring-2 focus-visible:ring-blue-500 cursor-pointer"
              >
                Sign In
              </button>

              <button
                type="button"
                onClick={() => openAuthModal('signup')}
                className="text-xs font-semibold py-2 px-4 rounded-xl bg-blue-600 hover:bg-blue-500 text-white inline-flex items-center gap-1.5 shadow-[0_0_20px_rgba(37,99,235,0.4)] transition-all cursor-pointer"
              >
                <Sparkles size={13} />
                <span>Claim 3 Free Shorts</span>
                <ArrowRight size={13} strokeWidth={2} aria-hidden="true" />
              </button>
            </div>
          )}
        </div>

        {/* Mobile menu toggle */}
        <div className="lg:hidden flex items-center gap-2">
          {isAuthenticated && user ? (
            <button
              type="button"
              onClick={handleOpenStudio}
              className="text-xs py-1.5 px-3 rounded-lg bg-blue-600 text-white font-semibold flex items-center gap-1"
            >
              Studio
              <ArrowRight size={11} aria-hidden="true" />
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={() => openAuthModal('signin')}
                className="text-xs py-1.5 px-2.5 rounded-lg bg-white/[0.08] hover:bg-white/[0.12] text-zinc-200 font-medium cursor-pointer"
              >
                Sign In
              </button>
              <button
                type="button"
                onClick={() => openAuthModal('signup')}
                className="text-xs py-1.5 px-3 rounded-lg bg-blue-600 text-white font-semibold flex items-center gap-1 cursor-pointer"
              >
                Free
                <ArrowRight size={11} aria-hidden="true" />
              </button>
            </>
          )}

          <button
            aria-label={mobileOpen ? 'Close menu' : 'Open menu'}
            aria-expanded={mobileOpen}
            aria-controls="mobile-menu"
            onClick={() => setMobileOpen(!mobileOpen)}
            className="p-3 min-h-[44px] min-w-[44px] flex items-center justify-center text-zinc-400 hover:text-white transition-colors outline-none focus-visible:ring-2 focus-visible:ring-blue-500 rounded-lg cursor-pointer"
          >
            {mobileOpen ? <X size={20} /> : <Menu size={20} />}
          </button>
        </div>
      </nav>

      {/* Mobile menu drawer */}
      {mobileOpen && (
        <motion.div
          id="mobile-menu"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
          initial={shouldReduce ? false : { opacity: 0, y: -8 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.25, ease: [0.23, 1, 0.32, 1] }}
          className="lg:hidden border-t border-white/[0.08] bg-black/95 backdrop-blur-xl px-6 py-5 flex flex-col gap-2 shadow-2xl"
        >
          {navLinks.map((link) => (
            <a
              key={link.href}
              href={link.href}
              onClick={() => setMobileOpen(false)}
              className="py-3 px-2 text-sm font-medium text-zinc-300 hover:text-white transition-colors border-b border-white/[0.05] last:border-0 focus-visible:ring-2 focus-visible:ring-blue-500 outline-none rounded"
            >
              {link.label}
            </a>
          ))}

          {isAuthenticated && user ? (
            <button
              type="button"
              onClick={() => {
                setMobileOpen(false)
                handleOpenStudio()
              }}
              className="mt-2 w-full py-3 rounded-xl bg-blue-600 text-white font-semibold text-xs text-center flex items-center justify-center gap-2 cursor-pointer"
            >
              <LayoutDashboard size={14} />
              <span>Enter Creation Studio</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                setMobileOpen(false)
                openAuthModal('signup')
              }}
              className="mt-2 w-full py-3 rounded-xl bg-blue-600 text-white font-semibold text-xs text-center flex items-center justify-center gap-2 cursor-pointer"
            >
              <Sparkles size={14} />
              <span>Claim 3 Free Shorts</span>
            </button>
          )}
        </motion.div>
      )}

      {/* Engine Settings Modal */}
      <EngineSettingsModal
        isOpen={isSettingsOpen}
        onClose={() => setIsSettingsOpen(false)}
      />
    </motion.header>
  )
}
