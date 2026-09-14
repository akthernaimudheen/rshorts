import { useState, useRef, type FormEvent } from 'react'
import { motion, AnimatePresence, useReducedMotion } from 'motion/react'
import { ArrowRight, CheckCircle, Loader, Sparkles, ShieldCheck } from 'lucide-react'
import { useAuth } from '../context/AuthContext'
import { fadeUpItem, staggerContainer, viewportOptions } from '../lib/animations'

type FormState = 'idle' | 'loading' | 'success' | 'error'

export default function EarlyAccess() {
  const { openAuthModal } = useAuth()
  const shouldReduce = useReducedMotion()
  const [email, setEmail] = useState('')
  const [formState, setFormState] = useState<FormState>('idle')
  const [errorMsg, setErrorMsg] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)

  const isValidEmail = (value: string) =>
    /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim())

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    setErrorMsg('')

    if (!isValidEmail(email)) {
      setErrorMsg('Please enter a valid email address.')
      inputRef.current?.focus()
      return
    }

    setFormState('loading')
    await new Promise((res) => setTimeout(res, 800))
    setFormState('success')
    setTimeout(() => openAuthModal('signup'), 600)
  }

  return (
    <section
      id="waitlist"
      aria-label="Early access waitlist section"
      className="w-full py-28 sm:py-36 relative overflow-hidden bg-gradient-to-b from-[#06080D] to-black border-t border-white/[0.08] flex flex-col items-center"
    >
      {/* Background accent glow */}
      <div
        className="absolute inset-0 pointer-events-none"
        style={{
          background:
            'radial-gradient(ellipse 80% 50% at 50% 100%, rgba(37,99,235,0.2) 0%, transparent 70%)',
        }}
        aria-hidden="true"
      />

      <div className="relative z-10 w-full max-w-[720px] mx-auto px-4 sm:px-6 lg:px-8 text-center flex flex-col items-center">
        <motion.div
          variants={shouldReduce ? undefined : staggerContainer}
          initial={shouldReduce ? false : 'hidden'}
          whileInView="visible"
          viewport={viewportOptions}
          className="w-full flex flex-col items-center gap-5"
        >
          {/* Eyebrow */}
          <motion.div
            variants={shouldReduce ? undefined : fadeUpItem}
            className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border border-blue-500/30 bg-blue-500/10 text-blue-400 text-xs font-mono uppercase tracking-wider"
          >
            <Sparkles size={13} />
            Instant Creator Access
          </motion.div>

          {/* Headline */}
          <motion.h2
            variants={shouldReduce ? undefined : fadeUpItem}
            className="font-display font-extrabold text-3xl sm:text-5xl lg:text-6xl tracking-tight text-white leading-tight"
          >
            Turn Your Prompts into{' '}
            <span className="bg-gradient-to-r from-blue-400 via-sky-300 to-indigo-300 bg-clip-text text-transparent">
              Viral Shorts Today.
            </span>
          </motion.h2>

          {/* Body */}
          <motion.p
            variants={shouldReduce ? undefined : fadeUpItem}
            className="text-sm sm:text-base lg:text-lg leading-relaxed text-zinc-300 max-w-[560px] mx-auto"
          >
            Get 3 free high-resolution 60-second shorts on us. No watermark, full commercial rights, and instant download.
          </motion.p>

          {/* Form */}
          <motion.div
            variants={shouldReduce ? undefined : fadeUpItem}
            className="w-full max-w-[520px] mt-2"
          >
            <AnimatePresence mode="wait">
              {formState === 'success' ? (
                /* ── Success state ─────────────────────────────── */
                <motion.div
                  key="success"
                  initial={shouldReduce ? false : { opacity: 0, scale: 0.96, y: 10 }}
                  animate={{ opacity: 1, scale: 1, y: 0 }}
                  exit={{ opacity: 0, scale: 0.96, y: -10 }}
                  transition={{ duration: 0.35 }}
                  className="flex flex-col items-center gap-3 p-6 sm:p-8 rounded-2xl bg-zinc-900/90 border border-emerald-500/40 shadow-2xl"
                  role="status"
                  aria-live="polite"
                >
                  <CheckCircle size={32} className="text-emerald-400" />
                  <p className="font-display font-bold text-lg sm:text-xl text-white">
                    3 Free Credits Reserved!
                  </p>
                  <p className="text-xs sm:text-sm text-zinc-300">
                    We've unlocked access for <strong className="text-white">{email}</strong>. Opening your ShortSmith creator studio...
                  </p>
                </motion.div>
              ) : (
                /* ── Form state ────────────────────────────────── */
                <motion.form
                  key="form"
                  onSubmit={handleSubmit}
                  noValidate
                  initial={shouldReduce ? false : { opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  transition={{ duration: 0.2 }}
                  className="w-full flex flex-col gap-3"
                >
                  <label htmlFor="waitlist-email" className="sr-only">
                    Your email address
                  </label>

                  <div className="flex flex-col sm:flex-row gap-2.5">
                    <input
                      ref={inputRef}
                      id="waitlist-email"
                      type="email"
                      name="email"
                      autoComplete="email"
                      required
                      value={email}
                      onChange={(e) => {
                        setEmail(e.target.value)
                        if (errorMsg) setErrorMsg('')
                      }}
                      placeholder="creator@channel.com"
                      disabled={formState === 'loading'}
                      aria-describedby={errorMsg ? 'email-error' : 'email-hint'}
                      aria-invalid={!!errorMsg}
                      className={`flex-1 px-4 py-3.5 rounded-xl text-sm text-white bg-zinc-900/90 border outline-none placeholder:text-zinc-500 transition-all font-mono min-w-0 ${
                        errorMsg
                          ? 'border-rose-500/80 focus:ring-2 focus:ring-rose-500/20'
                          : 'border-white/15 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20'
                      }`}
                    />

                    <button
                      type="submit"
                      disabled={formState === 'loading' || !email}
                      className="px-6 py-3.5 rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white font-semibold text-xs sm:text-sm shadow-[0_0_30px_rgba(37,99,235,0.4)] transition-all flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap"
                    >
                      {formState === 'loading' ? (
                        <>
                          <Loader size={15} className="animate-spin" />
                          <span>Reserving…</span>
                        </>
                      ) : (
                        <>
                          <span>Claim 3 Free Shorts</span>
                          <ArrowRight size={15} />
                        </>
                      )}
                    </button>
                  </div>

                  {errorMsg && (
                    <p id="email-error" role="alert" className="text-xs text-rose-400 text-left">
                      {errorMsg}
                    </p>
                  )}

                  <div className="flex items-center justify-center gap-3 mt-2 text-[11px] text-zinc-500 font-mono">
                    <span className="flex items-center gap-1">
                      <ShieldCheck size={12} className="text-emerald-400" />
                      No credit card
                    </span>
                    <span>•</span>
                    <span>Cancel anytime</span>
                    <span>•</span>
                    <span>Renders in minutes</span>
                  </div>
                </motion.form>
              )}
            </AnimatePresence>
          </motion.div>
        </motion.div>
      </div>
    </section>
  )
}
