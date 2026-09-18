import Reveal from './Reveal';
import { useState } from 'react'
import { motion, AnimatePresence } from 'motion/react'
import { Wand2, Film, Share2, Sparkles, ArrowRight, ShieldCheck, Zap, Radio } from 'lucide-react'

interface Step {
  number: string
  title: string
  subtitle: string
  description: string
  icon: typeof Wand2
  badge: string
  highlights: string[]
  codePreview: {
    label: string
    content: string
  }
}

const STEPS: Step[] = [
  {
    number: '01',
    title: 'Topic to Story',
    subtitle: 'From one sentence to a beat-by-beat narrated script',
    description: 'Describe a topic and Prompt to Short writes a short story with a hook up front and one clear beat per scene. You read it and change anything before a single frame is rendered.',
    icon: Wand2,
    badge: 'Step 1 • Story',
    highlights: [
      'A curiosity hook in the opening line',
      'One beat per scene, so every visual has a job',
      'Edit the story before rendering — nothing renders until you approve'
    ],
    codePreview: {
      label: 'STORY LOG',
      content: `[story] Topic: "Why the Roman vault was sealed"
[story] 6 beats written · hook in beat 1
[story] Waiting for your approval before rendering`
    }
  },
  {
    number: '02',
    title: 'Voice, Footage & Scene Checks',
    subtitle: 'Natural narration with footage matched to each line',
    description: 'Each beat is narrated with a natural neural voice and paired with licensed stock footage from Pexels and Pixabay. Every scene is checked against its narration, and anything we cannot confirm is flagged for you rather than shipped silently.',
    icon: Film,
    badge: 'Step 2 • Voice & Footage',
    highlights: [
      'Native 1080×1920 vertical output',
      'Licensed stock footage, with the source of every clip recorded',
      'Scenes checked against the narration — unconfirmed ones are flagged'
    ],
    codePreview: {
      label: 'RENDER LOG',
      content: `[voice] 6 beats narrated
[footage] Scene 3: 4 candidates, 1 matched its narration
[review] 1 scene flagged: footage could not be confirmed
[music] Background track ducked under the voice`
    }
  },
  {
    number: '03',
    title: 'Kinetic Captions & Export',
    subtitle: 'Word-by-word captions and a ready-to-post MP4',
    description: 'Karaoke-style captions light up in sync with the narration. Download the MP4 and upload it to YouTube Shorts, TikTok or Instagram Reels yourself.',
    icon: Share2,
    badge: 'Step 3 • Export',
    highlights: [
      'Word-level captions timed to the voice',
      'Direct 1080×1920 MP4 download',
      'You post it — no account connections required'
    ],
    codePreview: {
      label: 'EXPORT LOG',
      content: `[captions] Word timings aligned to the narration
[export] 1080x1920 H.264 MP4 ready to download`
    }
  }
]

export default function HowItWorks() {
  const [activeTab, setActiveTab] = useState<number>(0)
  const currentStep = STEPS[activeTab]

  return (
    <section id="pipeline" className="w-full py-28 sm:py-36 px-4 sm:px-6 lg:px-8 bg-[#06080D] border-t border-white/[0.08] overflow-hidden flex flex-col items-center">
      {/* Clean Background */}

      <div className="w-full max-w-[1280px] mx-auto relative z-10 flex flex-col items-center">
        <Reveal className="w-full">
        {/* Section Header */}
        <div className="text-center max-w-2xl mx-auto mb-16 flex flex-col items-center">
          <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 text-sky-400 text-xs font-mono uppercase tracking-wider mb-4">
            <Radio size={14} className="text-sky-400 animate-pulse" />
            Zero Video Editing Required
          </div>
          <h2 className="text-3xl sm:text-4xl lg:text-5xl font-extrabold tracking-tight text-white mb-4 font-display leading-tight">
            How PromptToShort Works
          </h2>
          <p className="text-zinc-400 text-sm sm:text-base lg:text-lg">
            A production studio in a single click. Go from an unformed prompt to a finished vertical video, typically in 5 to 15 minutes.
          </p>
        </div>

        {/* Step Navigation Tabs */}
        <div className="w-full grid grid-cols-1 md:grid-cols-3 gap-4 mb-8">
          {STEPS.map((step, idx) => {
            const isSelected = activeTab === idx
            const Icon = step.icon
            return (
              <button
                key={step.number}
                onClick={() => setActiveTab(idx)}
                className={`text-left p-6 sm:p-7 rounded-2xl border transition-all duration-300 cursor-pointer flex flex-col justify-between ${
                  isSelected
                    ? 'border-blue-500/80 bg-blue-950/30 shadow-[0_0_30px_rgba(37,99,235,0.2)]'
                    : 'border-white/[0.08] bg-zinc-950/60 hover:border-white/20 hover:bg-zinc-900/40'
                }`}
              >
                <div className="flex items-center justify-between w-full mb-4">
                  <span className="font-mono text-xl font-extrabold text-blue-400">
                    {step.number}
                  </span>
                  <div className={`p-2 rounded-xl ${isSelected ? 'bg-blue-500 text-white' : 'bg-zinc-800 text-zinc-400'}`}>
                    <Icon size={18} />
                  </div>
                </div>
                <div>
                  <h3 className={`text-base font-bold mb-1 ${isSelected ? 'text-white' : 'text-zinc-300'}`}>
                    {step.title}
                  </h3>
                  <p className="text-xs text-zinc-400 line-clamp-2">
                    {step.subtitle}
                  </p>
                </div>
              </button>
            )
          })}
        </div>

        {/* Active Step Deep-Dive Card */}
        <div className="w-full p-6 sm:p-10 lg:p-12 rounded-3xl border border-white/[0.08] bg-gradient-to-br from-zinc-950 via-[#0B0F19] to-black backdrop-blur-2xl shadow-2xl overflow-hidden">
          <AnimatePresence mode="wait">
            <motion.div
              key={activeTab}
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -12 }}
              transition={{ duration: 0.25 }}
              className="grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center"
            >
              {/* Left: Descriptions */}
              <div className="lg:col-span-6 flex flex-col gap-5 min-w-0">
                <div className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-blue-500/10 border border-blue-500/20 text-blue-400 text-xs font-mono w-fit">
                  <Sparkles size={12} />
                  {currentStep.badge}
                </div>

                <h3 className="text-2xl sm:text-3xl font-extrabold text-white tracking-tight font-display">
                  {currentStep.title}
                </h3>

                <p className="text-zinc-300 text-sm sm:text-base leading-relaxed">
                  {currentStep.description}
                </p>

                <div className="space-y-2.5 pt-1">
                  {currentStep.highlights.map((point, i) => (
                    <div key={i} className="flex items-start gap-3">
                      <div className="mt-1 p-0.5 rounded-full bg-blue-500/20 text-blue-400 flex-shrink-0">
                        <Zap size={13} />
                      </div>
                      <span className="text-xs sm:text-sm text-zinc-300 font-medium">
                        {point}
                      </span>
                    </div>
                  ))}
                </div>

                <div className="pt-3 flex flex-wrap items-center gap-4">
                  <a
                    href="#waitlist"
                    className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold tracking-wide transition-all shadow-lg shadow-blue-600/30"
                  >
                    <span>Test This Pipeline</span>
                    <ArrowRight size={14} />
                  </a>
                  <div className="flex items-center gap-1.5 text-xs text-zinc-400">
                    <ShieldCheck size={14} className="text-emerald-400" />
                    <span>Commercial copyright clearance</span>
                  </div>
                </div>
              </div>

              {/* Right: Terminal Simulator */}
              <div className="lg:col-span-6 min-w-0">
                <div className="rounded-2xl border border-white/10 bg-black/80 overflow-hidden shadow-2xl">
                  {/* Header */}
                  <div className="px-4 py-3 bg-zinc-900/90 border-b border-white/[0.08] flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <div className="w-2.5 h-2.5 rounded-full bg-red-500/80" />
                      <div className="w-2.5 h-2.5 rounded-full bg-amber-500/80" />
                      <div className="w-2.5 h-2.5 rounded-full bg-emerald-500/80" />
                    </div>
                    <span className="text-[10px] font-mono text-zinc-400 font-semibold tracking-wider truncate">
                      {currentStep.codePreview.label}
                    </span>
                    <span className="text-[10px] font-mono text-blue-400 bg-blue-500/10 px-2 py-0.5 rounded">
                      ACTIVE
                    </span>
                  </div>

                  {/* Editorial Visual Strip */}
                  <div className="w-full h-24 border-b border-white/[0.08] relative overflow-hidden bg-black">
                    <img src="/assets/brand/timeline_composition.jpg" alt="Pipeline Visualization" className="w-full h-full object-cover opacity-70 mix-blend-screen" />
                    <div className="absolute inset-0 bg-gradient-to-t from-black to-transparent" />
                  </div>

                  {/* Body */}
                  <div className="p-4 sm:p-5 font-mono text-xs text-zinc-300 space-y-2 leading-relaxed break-words overflow-x-auto">
                    {currentStep.codePreview.content.split('\n').map((line, idx) => (
                      <div key={idx} className="flex items-start gap-2">
                        <span className="text-zinc-600 select-none">{idx + 1}</span>
                        <span className={line.includes('[RENDER]') || line.includes('[EXPORT]') ? 'text-cyan-400 font-bold' : line.includes('Hook structure') ? 'text-amber-300 font-bold' : 'text-zinc-300'}>
                          {line}
                        </span>
                      </div>
                    ))}
                  </div>

                  {/* Footer */}
                  <div className="px-4 py-2.5 bg-zinc-950 border-t border-white/[0.06] flex items-center justify-between text-[11px] text-zinc-400 font-mono">
                    <span>Engine latency: <strong>840ms</strong></span>
                    <span className="text-emerald-400">● Live Pipeline Ready</span>
                  </div>
                </div>
              </div>
            </motion.div>
          </AnimatePresence>
        </div>
              </Reveal>
      </div>
    </section>
  )
}
