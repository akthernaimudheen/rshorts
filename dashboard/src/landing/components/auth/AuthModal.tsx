import { useState, useEffect, useRef } from 'react'
import { motion } from 'motion/react'
import { X, Eye, EyeOff, Sparkles, CheckCircle2, AlertCircle, Loader2, ArrowRight } from 'lucide-react'
import { useAuth } from '../../context/AuthContext'

export default function AuthModal() {
  const {
    isAuthModalOpen,
    closeAuthModal,
    authTab,
    setAuthTab,
    login,
    signup,
    loginWithOAuth,
    isLoading,
  } = useAuth()

  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [rememberMe, setRememberMe] = useState(true)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [resetSent, setResetSent] = useState(false)

  const modalRef = useRef<HTMLDivElement>(null)
  const emailInputRef = useRef<HTMLInputElement>(null)

  // Focus input when opened
  useEffect(() => {
    if (isAuthModalOpen) {
      const timer = setTimeout(() => emailInputRef.current?.focus(), 150)
      return () => clearTimeout(timer)
    }
  }, [isAuthModalOpen, authTab])

  // Close on Escape
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isAuthModalOpen) {
        closeAuthModal()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [isAuthModalOpen, closeAuthModal])

  if (!isAuthModalOpen) return null

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrorMessage(null)

    if (authTab === 'forgot') {
      if (!email || !email.includes('@')) {
        setErrorMessage('Please enter a valid email address.')
        return
      }
      setResetSent(true)
      return
    }

    if (authTab === 'signup') {
      if (!name.trim()) {
        setErrorMessage('Please enter your full name.')
        return
      }
      if (!email.includes('@')) {
        setErrorMessage('Please enter a valid email address.')
        return
      }
      if (password.length < 6) {
        setErrorMessage('Password must be at least 6 characters.')
        return
      }

      const res = await signup(name, email, password)
      if (!res.success) {
        setErrorMessage(res.error || 'Failed to create account.')
      }
    } else {
      // Sign In
      if (!email.includes('@')) {
        setErrorMessage('Please enter a valid email address.')
        return
      }
      if (!password) {
        setErrorMessage('Please enter your password.')
        return
      }

      const res = await login(email, password)
      if (!res.success) {
        setErrorMessage(res.error || 'Invalid email or password.')
      }
    }
  }

  const handleOAuth = async (provider: 'google' | 'github') => {
    setErrorMessage(null)
    const res = await loginWithOAuth(provider)
    if (!res.success) {
      setErrorMessage(res.error || `Failed to sign in with ${provider}.`)
    }
  }

  return (
    <div
      className="fixed inset-0 z-[9999] flex items-center justify-center p-4 sm:p-6 overflow-y-auto"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-title"
    >
      {/* Backdrop */}
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        transition={{ duration: 0.2 }}
        onClick={closeAuthModal}
        className="fixed inset-0 bg-black/80 backdrop-blur-md"
        aria-hidden="true"
      />

      {/* Modal Dialog Card */}
      <motion.div
        ref={modalRef}
        initial={{ opacity: 0, scale: 0.96, y: 12 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        exit={{ opacity: 0, scale: 0.96, y: 12 }}
        transition={{ duration: 0.25, ease: [0.22, 1, 0.36, 1] }}
        className="relative w-full max-w-md overflow-hidden rounded-2xl bg-zinc-950/95 border border-white/10 p-6 sm:p-8 shadow-[0_0_60px_rgba(0,0,0,0.9),0_0_40px_rgba(36,87,255,0.18)] z-10"
      >
        {/* Glow ambient highlight */}
        <div
          className="absolute -top-24 left-1/2 -translate-x-1/2 w-64 h-32 rounded-full bg-blue-600/20 blur-[60px] pointer-events-none"
          aria-hidden="true"
        />

        {/* Close Button */}
        <button
          type="button"
          onClick={closeAuthModal}
          className="absolute top-5 right-5 p-1.5 text-zinc-400 hover:text-white rounded-lg hover:bg-white/5 transition-colors"
          aria-label="Close modal"
        >
          <X size={18} />
        </button>

        {/* Header Branding */}
        <div className="flex flex-col items-center text-center mb-6">
          <div className="flex items-center gap-2 mb-3">
            <img
              src="/pshots-logo.png"
              alt="Prompt to Short"
              className="h-6 w-auto object-contain"
              onError={(e) => {
                // Fallback text if image load error
                e.currentTarget.style.display = 'none'
              }}
            />
            <span className="font-display font-extrabold text-lg text-white tracking-tight">
              Prompt to Short
            </span>
            <span className="text-[10px] px-1.5 py-0.5 rounded bg-blue-500/20 border border-blue-400/30 text-blue-400 font-mono font-medium">
              AI Engine
            </span>
          </div>

          <h2 id="auth-modal-title" className="text-xl sm:text-2xl font-bold tracking-tight text-white">
            {authTab === 'signin' && 'Welcome back to Prompt to Short'}
            {authTab === 'signup' && 'Create your Prompt to Short account'}
            {authTab === 'forgot' && 'Reset your password'}
          </h2>
          <p className="mt-1 text-xs sm:text-sm text-zinc-400 max-w-xs">
            {authTab === 'signin' && 'Sign in to access your video automation queue and API keys.'}
            {authTab === 'signup' && 'Start free — daily credits let you make a narrated short most days.'}
            {authTab === 'forgot' && 'Enter your registered email to receive recovery instructions.'}
          </p>
        </div>

        {/* Tab Selector (Sign In vs Sign Up) */}
        {authTab !== 'forgot' && (
          <div className="flex rounded-xl bg-white/[0.04] p-1 border border-white/[0.06] mb-6">
            <button
              type="button"
              onClick={() => {
                setAuthTab('signin')
                setErrorMessage(null)
              }}
              className={`flex-1 py-1.5 text-xs font-semibold rounded-lg transition-all duration-150 ${
                authTab === 'signin'
                  ? 'bg-blue-600 text-white shadow-md'
                  : 'text-zinc-400 hover:text-white'
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => {
                setAuthTab('signup')
                setErrorMessage(null)
              }}
              className={`flex-1 py-1.5 text-xs font-semibold rounded-lg transition-all duration-150 ${
                authTab === 'signup'
                  ? 'bg-blue-600 text-white shadow-md'
                  : 'text-zinc-400 hover:text-white'
              }`}
            >
              Create Account
            </button>
          </div>
        )}

        {/* OAuth Buttons (Google & GitHub) */}
        {authTab !== 'forgot' && (
          <div className="space-y-2.5 mb-5">
            <button
              type="button"
              onClick={() => handleOAuth('google')}
              disabled={isLoading}
              className="w-full flex items-center justify-center gap-3 py-2.5 px-4 rounded-xl bg-white/[0.05] hover:bg-white/[0.08] border border-white/10 text-xs sm:text-sm font-medium text-white transition-all hover:border-white/20 active:scale-[0.99] disabled:opacity-50"
            >
              <svg className="w-4 h-4" viewBox="0 0 24 24">
                <path
                  fill="#4285F4"
                  d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17z"
                />
                <path
                  fill="#34A853"
                  d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.1-6.72-4.93H1.25v3.15C3.26 21.36 7.36 24 12 24z"
                />
                <path
                  fill="#FBBC05"
                  d="M5.28 14.27c-.25-.72-.38-1.49-.38-2.27s.13-1.55.38-2.27V6.58H1.25C.45 8.18 0 9.99 0 12s.45 3.82 1.25 5.42l4.03-3.15z"
                />
                <path
                  fill="#EA4335"
                  d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.36 0 3.26 2.64 1.25 6.58l4.03 3.15c.95-2.83 3.6-4.98 6.72-4.98z"
                />
              </svg>
              <span>Continue with Google</span>
            </button>
          </div>
        )}

        {authTab !== 'forgot' && (
          <div className="relative flex items-center justify-center mb-5">
            <div className="w-full border-t border-white/[0.08]" />
            <span className="absolute bg-zinc-950 px-3 text-[11px] uppercase tracking-wider text-zinc-500 font-mono">
              or email
            </span>
          </div>
        )}

        {/* Error Notification */}
        {errorMessage && (
          <div className="mb-4 flex items-center gap-2 p-3 rounded-xl bg-red-500/10 border border-red-500/20 text-xs text-red-400">
            <AlertCircle size={15} className="flex-shrink-0" />
            <span>{errorMessage}</span>
          </div>
        )}

        {/* Reset Confirmation */}
        {resetSent && (
          <div className="mb-4 flex flex-col items-center gap-2 p-4 rounded-xl bg-blue-500/10 border border-blue-500/20 text-center">
            <CheckCircle2 size={24} className="text-blue-400" />
            <p className="text-xs text-zinc-200">
              Recovery link dispatched to <strong className="text-white">{email}</strong>. Check your inbox and spam folder.
            </p>
            <button
              type="button"
              onClick={() => {
                setAuthTab('signin')
                setResetSent(false)
              }}
              className="mt-2 text-xs font-semibold text-blue-400 hover:text-blue-300 underline"
            >
              Return to Sign In
            </button>
          </div>
        )}

        {/* Email & Password Form */}
        {!resetSent && (
          <form onSubmit={handleSubmit} className="space-y-4">
            {authTab === 'signup' && (
              <div>
                <label className="block text-xs font-medium text-zinc-300 mb-1.5">
                  Full Name
                </label>
                <input
                  type="text"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Alex Rivera"
                  className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-white/10 text-white placeholder:text-zinc-600 text-sm focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500 transition-colors"
                />
              </div>
            )}

            <div>
              <label className="block text-xs font-medium text-zinc-300 mb-1.5">
                Work Email Address
              </label>
              <input
                ref={emailInputRef}
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="creator@studio.com"
                className="w-full px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-white/10 text-white placeholder:text-zinc-600 text-sm focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500 transition-colors"
              />
            </div>

            {authTab !== 'forgot' && (
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="text-xs font-medium text-zinc-300">
                    Password
                  </label>
                  {authTab === 'signin' && (
                    <button
                      type="button"
                      onClick={() => {
                        setAuthTab('forgot')
                        setErrorMessage(null)
                      }}
                      className="text-[11px] text-blue-400 hover:text-blue-300 transition-colors"
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <div className="relative">
                  <input
                    type={showPassword ? 'text' : 'password'}
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••"
                    className="w-full px-3.5 py-2.5 pr-10 rounded-xl bg-white/[0.04] border border-white/10 text-white placeholder:text-zinc-600 text-sm focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500 transition-colors"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-zinc-500 hover:text-zinc-300 transition-colors"
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                  >
                    {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                </div>
              </div>
            )}

            {authTab === 'signin' && (
              <div className="flex items-center gap-2">
                <input
                  type="checkbox"
                  id="remember-me"
                  checked={rememberMe}
                  onChange={(e) => setRememberMe(e.target.checked)}
                  className="rounded border-white/20 bg-white/5 text-blue-600 focus:ring-blue-500 h-3.5 w-3.5"
                />
                <label htmlFor="remember-me" className="text-xs text-zinc-400 cursor-pointer select-none">
                  Remember this device for 30 days
                </label>
              </div>
            )}

            <button
              type="submit"
              disabled={isLoading}
              className="w-full mt-2 py-3 px-4 rounded-xl bg-blue-600 hover:bg-blue-500 text-white font-semibold text-xs sm:text-sm flex items-center justify-center gap-2 shadow-[0_0_24px_rgba(37,99,235,0.4)] transition-all active:scale-[0.99] disabled:opacity-60"
            >
              {isLoading ? (
                <>
                  <Loader2 size={16} className="animate-spin" />
                  <span>Signing you in...</span>
                </>
              ) : authTab === 'signin' ? (
                <>
                  <span>Sign In to Studio</span>
                  <ArrowRight size={14} />
                </>
              ) : authTab === 'signup' ? (
                <>
                  <Sparkles size={14} />
                  <span>Create Free Account</span>
                </>
              ) : (
                <span>Send Reset Link</span>
              )}
            </button>
          </form>
        )}

        {/* Bottom Toggle switch */}
        {authTab === 'forgot' ? (
          <div className="mt-5 text-center">
            <button
              type="button"
              onClick={() => {
                setAuthTab('signin')
                setErrorMessage(null)
              }}
              className="text-xs text-zinc-400 hover:text-white transition-colors"
            >
              ← Back to Sign In
            </button>
          </div>
        ) : (
          <div className="mt-5 text-center text-xs text-zinc-500">
            {authTab === 'signin' ? (
              <p>
                Don&apos;t have an account?{' '}
                <button
                  type="button"
                  onClick={() => {
                    setAuthTab('signup')
                    setErrorMessage(null)
                  }}
                  className="font-medium text-blue-400 hover:text-blue-300 transition-colors underline"
                >
                  Create one here
                </button>
              </p>
            ) : (
              <p>
                Already registered?{' '}
                <button
                  type="button"
                  onClick={() => {
                    setAuthTab('signin')
                    setErrorMessage(null)
                  }}
                  className="font-medium text-blue-400 hover:text-blue-300 transition-colors underline"
                >
                  Sign in here
                </button>
              </p>
            )}
          </div>
        )}

        {/* Engine Ready Footnote */}
        <div className="mt-6 pt-4 border-t border-white/[0.06] flex items-center justify-between text-[11px] text-zinc-500 font-mono">
          <span className="flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
            Engine v2.4 Online
          </span>
          <span>9:16 Video Ready</span>
        </div>
      </motion.div>
    </div>
  )
}
