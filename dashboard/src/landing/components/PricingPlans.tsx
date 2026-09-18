import Reveal from './Reveal';
import { useState } from 'react'
import { Check, Sparkles, ArrowRight, ShieldCheck, Cpu, KeyRound, Bot, Zap, HardDrive } from 'lucide-react'
import { useAuth } from '../context/AuthContext'

export default function PricingPlans() {
  const [annual, setAnnual] = useState(true)
  const { openAuthModal } = useAuth()

  const plans = []

  return (
    <section id="pricing" className="w-full py-28 sm:py-36 px-4 sm:px-6 lg:px-8 bg-black border-t border-white/[0.08] overflow-hidden flex flex-col items-center">
      {/* Background glow */}
      <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[800px] max-w-full h-[600px] bg-blue-600/10 blur-[180px] rounded-full pointer-events-none" />

      <div className="w-full max-w-[1280px] mx-auto relative z-10 flex flex-col items-center">
        <Reveal className="w-full">
        {/* Section Header */}
        <div className="text-center max-w-2xl mx-auto mb-16 flex flex-col items-center">
          <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border border-blue-500/30 bg-blue-500/10 text-blue-400 text-xs font-mono uppercase tracking-wider mb-4">
            <Sparkles size={14} />
            Early Access Program
          </div>
          <h2 className="text-3xl sm:text-4xl lg:text-5xl font-extrabold tracking-tight text-white mb-4 font-display leading-tight">
            Join the Next Evolution of <br className="hidden sm:inline" />
            <span className="bg-gradient-to-r from-blue-400 to-sky-300 bg-clip-text text-transparent">
              AI Video Production
            </span>
          </h2>
          <p className="text-zinc-400 text-sm sm:text-base lg:text-lg">
            Apply for early access to the most advanced AI short video generator.
          </p>
        </div>

        {/* Private Beta Access Block */}
        <div className="w-full max-w-3xl mx-auto p-8 sm:p-12 mt-12 rounded-3xl border border-blue-500/30 bg-gradient-to-br from-zinc-950 via-blue-950/10 to-black shadow-[0_0_40px_rgba(37,99,235,0.15)] text-center">
          <h3 className="text-2xl font-bold text-white mb-4">PromptToShort is Currently in Beta</h3>
          <p className="text-zinc-400 mb-8 leading-relaxed">
            We are currently onboarding creators and agencies in limited cohorts to ensure the highest quality generation and reliability. 
            Sign in with Google to start. New accounts get free daily credits while we launch.
          </p>
          <button
            type="button"
            onClick={() => openAuthModal('signup')}
            className="px-8 py-4 rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white font-semibold transition-all flex items-center justify-center gap-2 mx-auto shadow-lg"
          >
            <span>Request Beta Access</span>
            <ArrowRight size={18} />
          </button>
        </div>

        {/* Included in Every Plan Guarantee Strip */}
        <div className="w-full mt-14 p-6 sm:p-8 rounded-3xl bg-zinc-950/80 border border-white/[0.08] backdrop-blur-xl">
          <div className="flex items-center gap-2 mb-4">
            <span className="px-2.5 py-1 rounded-md bg-blue-500/20 text-blue-400 text-xs font-mono font-medium flex items-center gap-1.5">
              <Check size={14} />
              Included in Every Plan
            </span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-6 text-xs text-zinc-300">
            <div className="flex items-start gap-3">
              <div className="p-2 rounded-xl bg-blue-500/10 text-blue-400 shrink-0">
                <Cpu size={16} />
              </div>
              <div>
                <strong className="text-white block text-sm mb-1">Rendered on Our Servers</strong>
                <p className="text-zinc-400 leading-relaxed">
                  Your video renders server-side, so you can close the tab and come back to the finished MP4.
                </p>
              </div>
            </div>

            <div className="flex items-start gap-3">
              <div className="p-2 rounded-xl bg-blue-500/10 text-blue-400 shrink-0">
                <KeyRound size={16} />
              </div>
              <div>
                <strong className="text-white block text-sm mb-1">Built-in Gemini AI</strong>
                <p className="text-zinc-400 leading-relaxed">
                  Google Gemini flash reasoning is included directly with zero API setup or per-request token fees.
                </p>
              </div>
            </div>

            <div className="flex items-start gap-3">
              <div className="p-2 rounded-xl bg-blue-500/10 text-blue-400 shrink-0">
                <Bot size={16} />
              </div>
              <div>
                <strong className="text-white block text-sm mb-1">Scene Checks</strong>
                <p className="text-zinc-400 leading-relaxed">
                  Footage is checked against the narration, and scenes we cannot confirm are flagged before you download.
                </p>
              </div>
            </div>
          </div>
        </div>

        <p className="text-center text-zinc-500 text-xs mt-8 font-mono">
          Acceptance into the beta includes commercial rights to all generated assets.
        </p>
              </Reveal>
      </div>
    </section>
  )
}
