import { useState, useEffect } from 'react'
import { motion } from 'motion/react'
import { X, Copy, Check, Terminal, Cpu, Zap, LogOut } from 'lucide-react'
import { useAuth } from '../../context/AuthContext'

interface EngineSettingsModalProps {
  isOpen: boolean
  onClose: () => void
}

export default function EngineSettingsModal({ isOpen, onClose }: EngineSettingsModalProps) {
  const { user, logout } = useAuth()
  const [copiedKey, setCopiedKey] = useState(false)
  const [copiedWebhook, setCopiedWebhook] = useState(false)

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isOpen) onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [isOpen, onClose])

  if (!isOpen || !user) return null

  const handleCopyKey = () => {
    if (user.apiKey) {
      navigator.clipboard.writeText(user.apiKey)
      setCopiedKey(true)
      setTimeout(() => setCopiedKey(false), 2000)
    }
  }

  const webhookUrl = `https://api.promptoshort.online/v1/render/webhook?uid=${user.id}`

  const handleCopyWebhook = () => {
    navigator.clipboard.writeText(webhookUrl)
    setCopiedWebhook(true)
    setTimeout(() => setCopiedWebhook(false), 2000)
  }

  return (
    <div
      className="fixed inset-0 z-[9999] flex items-center justify-center p-4 sm:p-6 overflow-y-auto"
      role="dialog"
      aria-modal="true"
      aria-labelledby="engine-modal-title"
    >
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        onClick={onClose}
        className="fixed inset-0 bg-black/80 backdrop-blur-md"
        aria-hidden="true"
      />

      <motion.div
        initial={{ opacity: 0, scale: 0.96, y: 12 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        exit={{ opacity: 0, scale: 0.96, y: 12 }}
        transition={{ duration: 0.25, ease: [0.22, 1, 0.36, 1] }}
        className="relative w-full max-w-lg overflow-hidden rounded-2xl bg-zinc-950/95 border border-white/10 p-6 sm:p-8 shadow-[0_0_60px_rgba(0,0,0,0.9),0_0_40px_rgba(36,87,255,0.18)] z-10"
      >
        <button
          type="button"
          onClick={onClose}
          className="absolute top-5 right-5 p-1.5 text-zinc-400 hover:text-white rounded-lg hover:bg-white/5 transition-colors"
          aria-label="Close modal"
        >
          <X size={18} />
        </button>

        {/* User Profile Header */}
        <div className="flex items-center gap-3.5 mb-6">
          <div className="w-12 h-12 rounded-xl bg-gradient-to-br from-blue-600 to-indigo-700 flex items-center justify-center text-white font-bold text-lg shadow-[0_0_20px_rgba(36,87,255,0.4)]">
            {user.name.charAt(0).toUpperCase()}
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 id="engine-modal-title" className="text-base sm:text-lg font-bold text-white">
                {user.name}
              </h2>
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-500/30 text-emerald-400 font-mono font-medium flex items-center gap-1">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                {user.tier}
              </span>
            </div>
            <p className="text-xs text-zinc-400 font-mono">{user.email}</p>
          </div>
        </div>

        {/* Credits Pill */}
        <div className="mb-6 p-3.5 rounded-xl bg-white/[0.03] border border-white/[0.08] flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <Zap size={16} className="text-yellow-400" />
            <div>
              <p className="text-xs font-semibold text-white">Render Balance</p>
              <p className="text-[11px] text-zinc-400">1080×1920 narrated shorts</p>
            </div>
          </div>
          <span className="text-sm font-bold text-white font-mono bg-blue-500/20 border border-blue-400/30 px-2.5 py-1 rounded-lg">
            {user.creditsRemaining} / {user.totalCredits} Shorts
          </span>
        </div>

        {/* Automation Engine Integration Section */}
        <div className="space-y-4">
          <div className="flex items-center gap-2">
            <Cpu size={16} className="text-blue-400" />
            <h3 className="text-xs sm:text-sm font-semibold text-white uppercase tracking-wider font-mono">
              Automation Engine Integration
            </h3>
          </div>

          {/* API Key */}
          <div>
            <label className="block text-[11px] font-medium text-zinc-400 mb-1 font-mono">
              SECRET API KEY (FOR PYTHON / NODE SCRIPTS)
            </label>
            <div className="flex items-center gap-2">
              <div className="flex-1 px-3 py-2 rounded-xl bg-black/60 border border-white/10 font-mono text-xs text-zinc-300 truncate">
                {user.apiKey}
              </div>
              <button
                type="button"
                onClick={handleCopyKey}
                className="p-2 rounded-xl bg-white/[0.06] hover:bg-white/[0.1] border border-white/10 text-zinc-300 hover:text-white transition-colors"
                title="Copy API key"
              >
                {copiedKey ? <Check size={16} className="text-emerald-400" /> : <Copy size={16} />}
              </button>
            </div>
          </div>

          {/* Webhook URL */}
          <div>
            <label className="block text-[11px] font-medium text-zinc-400 mb-1 font-mono">
              RENDER WEBHOOK ENDPOINT
            </label>
            <div className="flex items-center gap-2">
              <div className="flex-1 px-3 py-2 rounded-xl bg-black/60 border border-white/10 font-mono text-xs text-zinc-300 truncate">
                {webhookUrl}
              </div>
              <button
                type="button"
                onClick={handleCopyWebhook}
                className="p-2 rounded-xl bg-white/[0.06] hover:bg-white/[0.1] border border-white/10 text-zinc-300 hover:text-white transition-colors"
                title="Copy Webhook URL"
              >
                {copiedWebhook ? <Check size={16} className="text-emerald-400" /> : <Copy size={16} />}
              </button>
            </div>
          </div>

          {/* Integration Note */}
          <div className="p-3 rounded-xl bg-blue-950/30 border border-blue-500/20 flex items-start gap-2 text-xs text-blue-300">
            <Terminal size={15} className="flex-shrink-0 mt-0.5" />
            <p className="text-[11px] leading-relaxed">
              <strong>Engine Integration Ready:</strong> When connecting your automated rendering bot, send a POST request with your prompt payload and bearer token to this webhook.
            </p>
          </div>
        </div>

        {/* Footer with Sign Out */}
        <div className="mt-6 pt-5 border-t border-white/[0.08] flex items-center justify-between">
          <button
            type="button"
            onClick={() => {
              logout()
              onClose()
            }}
            className="flex items-center gap-1.5 text-xs text-red-400 hover:text-red-300 transition-colors"
          >
            <LogOut size={14} />
            <span>Sign Out</span>
          </button>

          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 rounded-xl bg-white/[0.08] hover:bg-white/[0.12] text-xs font-semibold text-white transition-colors"
          >
            Done
          </button>
        </div>
      </motion.div>
    </div>
  )
}
