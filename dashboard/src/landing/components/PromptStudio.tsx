import Reveal from './Reveal';
import { useState, useEffect } from 'react'
import { motion, AnimatePresence } from 'motion/react'
import { Sparkles, Play, Pause, RefreshCw, Volume2, Flame, Layers, Download, CheckCircle2 } from 'lucide-react'

interface Preset {
  id: string
  title: string
  category: string
  prompt: string
  image: string
  voice: string
  subtitles: string[]
  hookScore: number
  audioBpm: number
}

const PRESETS: Preset[] = [
  {
    id: 'ghibli',
    title: 'Ghibli Sky Island',
    category: 'Anime Story',
    prompt: 'Floating sky island with an ancient glowing tree, Studio Ghibli watercolor anime style, nostalgic soundtrack, emotional storytelling',
    image: '/assets/product/shorts/ghibli.jpg',
    voice: 'Lily (Dreamy Storyteller)',
    subtitles: [
      'They told us the floating island was just a legend...',
      'Until the clouds parted at dawn...',
      'And the sacred tree began to glow again.'
    ],
    hookScore: 99,
    audioBpm: 96
  },
  {
    id: 'scifi',
    title: 'Cyberpunk Lore',
    category: 'Sci-Fi Lore',
    prompt: 'Rogue hacker decoding quantum encrypted mainframe over neon rainy megacity, cinematic sci-fi thriller tone, ominous bass drop',
    image: '/assets/product/shorts/scifi.jpg',
    voice: 'Marcus (Deep Cinema Grit)',
    subtitles: [
      'They encrypted the human memory archive in 2084.',
      'One key was never found...',
      'Until tonight.'
    ],
    hookScore: 97,
    audioBpm: 128
  },
  {
    id: 'history',
    title: 'Ancient Vault Secrets',
    category: 'Faceless Mystery',
    prompt: 'Archaeologist discovers untouched golden relics inside subterranean Roman temple chamber, flickering candlelight, mysterious pacing',
    image: '/assets/product/shorts/history.jpg',
    voice: 'Arthur (British Historian)',
    subtitles: [
      'For two thousand years, Rome sealed this door.',
      'What they buried was not gold...',
      'It was a warning.'
    ],
    hookScore: 98,
    audioBpm: 84
  },
  {
    id: 'product',
    title: 'Obsidian Perfume UGC',
    category: 'Viral E-Commerce',
    prompt: 'Ultra-luxurious matte obsidian perfume bottle with electric cyan neon reflections, water splash slow-motion, aesthetic ASMR vibe',
    image: '/assets/product/shorts/product.jpg',
    voice: 'Elena (Warm ASMR Tone)',
    subtitles: [
      'Why does every billionaire wear this scent?',
      'Cold obsidian. Midnight bergamot.',
      'One spray changes the entire room.'
    ],
    hookScore: 96,
    audioBpm: 110
  }
]

export default function PromptStudio() {
  const [selectedId, setSelectedId] = useState<string>('ghibli')
  const [customPrompt, setCustomPrompt] = useState<string>(PRESETS[0].prompt)
  const [isPlaying, setIsPlaying] = useState<boolean>(true)
  const [subtitleIndex, setSubtitleIndex] = useState<number>(0)
  const [isGenerating, setIsGenerating] = useState<boolean>(false)
  const [generationProgress, setGenerationProgress] = useState<number>(100)

  const activePreset = PRESETS.find(p => p.id === selectedId) || PRESETS[0]

  // Subtitle cycle animation
  useEffect(() => {
    if (!isPlaying) return
    const interval = setInterval(() => {
      setSubtitleIndex(prev => (prev + 1) % activePreset.subtitles.length)
    }, 2400)
    return () => clearInterval(interval)
  }, [isPlaying, activePreset])

  const handleSelectPreset = (preset: Preset) => {
    setSelectedId(preset.id)
    setCustomPrompt(preset.prompt)
    setSubtitleIndex(0)
    setIsPlaying(true)
  }

  const handleGenerate = () => {
    setIsGenerating(true)
    setGenerationProgress(0)
    const timer = setInterval(() => {
      setGenerationProgress(prev => {
        if (prev >= 100) {
          clearInterval(timer)
          setIsGenerating(false)
          return 100
        }
        return prev + 15
      })
    }, 180)
  }

  return (
    <section id="studio" className="w-full py-28 sm:py-36 px-4 sm:px-6 lg:px-8 overflow-hidden bg-black border-t border-white/[0.08] flex flex-col items-center">
      {/* Background ambient lighting */}
      <div className="absolute top-1/3 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[800px] max-w-full h-[500px] bg-blue-600/10 blur-[150px] rounded-full pointer-events-none" />

      <div className="w-full max-w-[1280px] mx-auto relative z-10 flex flex-col items-center">
        <Reveal className="w-full">
        {/* Section Header */}
        <div className="text-center max-w-3xl mx-auto mb-16 flex flex-col items-center">
          <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border border-blue-500/30 bg-blue-500/10 text-blue-400 text-xs font-mono uppercase tracking-wider mb-5">
            <Sparkles size={14} className="animate-spin-slow" />
            Interactive Demo
          </div>
          <h2 className="text-3xl sm:text-4xl lg:text-5xl font-extrabold tracking-tight text-white mb-5 font-display leading-tight">
            Type one sentence. <br />
            <span className="bg-gradient-to-r from-blue-400 via-sky-300 to-indigo-300 bg-clip-text text-transparent">
              Export 9:16 Shorts.
            </span>
          </h2>
          <p className="text-zinc-400 text-sm sm:text-base lg:text-lg leading-relaxed max-w-2xl mx-auto">
            PromptToShort orchestrates narrative pacing, licensed stock footage matched to each scene, natural voiceovers, and retention-engineered karaoke subtitles automatically.
          </p>
        </div>

        {/* Studio Canvas Grid */}
        <div className="w-full grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center">
          {/* Controls & Prompt Console (Left 7 Cols) */}
          <div className="lg:col-span-7 flex flex-col gap-6 w-full min-w-0">
            {/* Preset Selector Chips */}
            <div className="p-6 sm:p-7 rounded-2xl border border-white/[0.08] bg-zinc-950/80 backdrop-blur-xl shadow-xl">
              <div className="flex items-center justify-between mb-4">
                <span className="text-xs font-mono uppercase tracking-wider text-zinc-400 flex items-center gap-2">
                  <Layers size={14} className="text-blue-400" />
                  Select Story Preset
                </span>
                <span className="text-[11px] text-zinc-500 font-mono">Instant preview</span>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                {PRESETS.map((preset) => {
                  const isActive = preset.id === selectedId
                  return (
                    <button
                      key={preset.id}
                      onClick={() => handleSelectPreset(preset)}
                      className={`p-3 rounded-xl text-left border transition-all duration-200 cursor-pointer min-w-0 ${
                        isActive
                          ? 'border-blue-500 bg-blue-600/20 shadow-[0_0_20px_rgba(37,99,235,0.25)]'
                          : 'border-white/[0.06] bg-zinc-900/50 hover:bg-zinc-800/60 hover:border-white/20'
                      }`}
                    >
                      <div className="text-[10px] font-mono text-zinc-400 uppercase truncate">{preset.category}</div>
                      <div className={`text-xs font-semibold mt-1 truncate ${isActive ? 'text-white' : 'text-zinc-300'}`}>
                        {preset.title}
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>

            {/* Prompt Input Box */}
            <div className="p-6 sm:p-7 rounded-2xl border border-white/[0.08] bg-zinc-950/80 backdrop-blur-xl shadow-xl flex flex-col gap-4">
              <div className="flex items-center justify-between">
                <label htmlFor="prompt-input" className="text-xs font-mono uppercase tracking-wider text-zinc-400">
                  Video Concept Prompt
                </label>
                <span className="text-xs font-mono text-emerald-400 flex items-center gap-1.5">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-ping" />
                  AI Engine Ready
                </span>
              </div>

              <div className="relative">
                <textarea
                  id="prompt-input"
                  rows={3}
                  value={customPrompt}
                  onChange={(e) => setCustomPrompt(e.target.value)}
                  className="w-full bg-black/60 border border-white/10 rounded-xl p-4 text-sm text-zinc-200 placeholder-zinc-500 focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500/50 transition-all resize-none leading-relaxed font-sans"
                  placeholder="Describe your short video idea..."
                />
              </div>

              {/* Parameters bar */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
                <div className="bg-zinc-900/60 border border-white/[0.06] rounded-xl p-3 min-w-0">
                  <span className="text-[10px] text-zinc-500 font-mono block">VOICE PROFILE</span>
                  <div className="flex items-center gap-2 mt-1 text-xs font-medium text-zinc-200 truncate">
                    <Volume2 size={13} className="text-blue-400 flex-shrink-0" />
                    <span className="truncate">{activePreset.voice}</span>
                  </div>
                </div>

                <div className="bg-zinc-900/60 border border-white/[0.06] rounded-xl p-3 min-w-0">
                  <span className="text-[10px] text-zinc-500 font-mono block">ASPECT RATIO</span>
                  <div className="flex items-center gap-2 mt-1 text-xs font-medium text-zinc-200">
                    <span className="px-1.5 py-0.5 rounded bg-blue-500/20 text-blue-400 text-[10px] font-mono font-bold">9:16</span>
                    <span className="truncate">1080 × 1920 HD</span>
                  </div>
                </div>

                <div className="bg-zinc-900/60 border border-white/[0.06] rounded-xl p-3 min-w-0">
                  <span className="text-[10px] text-zinc-500 font-mono block">RETENTION SCORE</span>
                  <div className="flex items-center gap-2 mt-1 text-xs font-bold text-amber-400">
                    <Flame size={14} className="text-amber-400 flex-shrink-0" />
                    <span>{activePreset.hookScore}% Predicted</span>
                  </div>
                </div>
              </div>

              {/* Action Buttons */}
              <div className="pt-2 flex flex-col sm:flex-row items-center gap-3">
                <button
                  onClick={handleGenerate}
                  disabled={isGenerating}
                  className="w-full sm:w-auto flex-1 py-3.5 px-6 rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white text-sm font-semibold shadow-[0_0_30px_rgba(37,99,235,0.4)] transition-all flex items-center justify-center gap-2.5 cursor-pointer disabled:opacity-70"
                >
                  {isGenerating ? (
                    <>
                      <RefreshCw size={16} className="animate-spin" />
                      <span>Synthesizing ({generationProgress}%)...</span>
                    </>
                  ) : (
                    <>
                      <Sparkles size={16} />
                      <span>Generate 9:16 Short with AI</span>
                    </>
                  )}
                </button>

                <button
                  onClick={() => setIsPlaying(!isPlaying)}
                  className="w-full sm:w-auto px-4 py-3.5 rounded-xl border border-white/10 bg-zinc-900/70 hover:bg-zinc-800 text-zinc-300 text-xs font-mono flex items-center justify-center gap-2 transition-all cursor-pointer"
                >
                  {isPlaying ? <Pause size={14} /> : <Play size={14} />}
                  <span>{isPlaying ? 'Pause' : 'Resume'}</span>
                </button>
              </div>

              {/* Live Feature Checkmarks */}
              <div className="pt-3 border-t border-white/[0.06] flex flex-wrap items-center gap-4 text-xs text-zinc-400">
                <div className="flex items-center gap-1.5">
                  <CheckCircle2 size={13} className="text-blue-400" />
                  <span>Sub-second Scene Alignment</span>
                </div>
                <div className="flex items-center gap-1.5">
                  <CheckCircle2 size={13} className="text-blue-400" />
                  <span>Word-by-Word Karaoke</span>
                </div>
                <div className="flex items-center gap-1.5">
                  <CheckCircle2 size={13} className="text-blue-400" />
                  <span>Commercial Royalty-Free</span>
                </div>
              </div>
            </div>
          </div>

          {/* 9:16 Vertical Video Phone Frame (Right 5 Cols) */}
          <div className="lg:col-span-5 flex justify-center w-full">
            <div className="relative w-full max-w-[320px] sm:max-w-[340px] h-[550px] sm:h-[580px] rounded-[38px] p-3 bg-gradient-to-b from-zinc-800 via-zinc-900 to-black border-2 border-white/20 shadow-[0_25px_60px_-15px_rgba(0,0,0,0.95),0_0_40px_rgba(37,99,235,0.2)] flex flex-col justify-between overflow-hidden">
              {/* Dynamic Island / Notch */}
              <div className="absolute top-3.5 left-1/2 -translate-x-1/2 w-24 h-4 bg-black rounded-full z-30 border border-white/10 flex items-center justify-between px-3">
                <div className="w-1.5 h-1.5 rounded-full bg-zinc-800" />
                <div className="w-1.5 h-1.5 rounded-full bg-blue-500/80" />
              </div>

              {/* Screen Content Wrapper */}
              <div className="relative w-full h-full rounded-[28px] overflow-hidden bg-zinc-950 flex flex-col justify-between">
                <motion.img
                  key={activePreset.id}
                  src={activePreset.image}
                  alt={activePreset.title}
                  initial={{ opacity: 0, scale: 1.05 }}
                  animate={{ opacity: 1, scale: isPlaying ? 1.02 : 1 }}
                  transition={{ duration: 0.6 }}
                  className="absolute inset-0 w-full h-full object-cover"
                />

                {/* Dark Vignette Overlay */}
                <div className="absolute inset-0 bg-gradient-to-b from-black/60 via-transparent to-black/85 pointer-events-none" />

                {/* Top Channel Header */}
                <div className="relative z-20 pt-7 px-3.5 flex items-center justify-between">
                  <div className="flex items-center gap-1.5 bg-black/50 backdrop-blur-md px-2.5 py-1 rounded-full border border-white/10">
                    <span className="w-2 h-2 rounded-full bg-red-500 animate-pulse" />
                    <span className="text-[10px] font-semibold text-white tracking-wide">LIVE SHORT</span>
                  </div>
                  <div className="bg-blue-500/20 backdrop-blur-md border border-blue-400/30 px-2 py-0.5 rounded text-[10px] font-mono text-blue-300">
                    {activePreset.audioBpm} BPM
                  </div>
                </div>

                {/* Middle: Subtitles Area */}
                <div className="relative z-20 px-3 my-auto text-center min-h-[80px] flex items-center justify-center">
                  <AnimatePresence mode="wait">
                    <motion.div
                      key={`${activePreset.id}-${subtitleIndex}`}
                      initial={{ opacity: 0, y: 8, scale: 0.96 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={{ opacity: 0, y: -8, scale: 1.04 }}
                      transition={{ duration: 0.3 }}
                      className="inline-block max-w-[280px]"
                    >
                      <span className="font-extrabold text-base sm:text-lg tracking-tight text-white drop-shadow-[0_4px_12px_rgba(0,0,0,0.9)] bg-black/75 px-3 py-1.5 rounded-xl border border-white/15 block leading-snug">
                        {activePreset.subtitles[subtitleIndex].split(' ').map((word, i) => (
                          <span
                            key={i}
                            className={i === 2 || i === 4 ? 'text-amber-300 drop-shadow-[0_0_10px_rgba(251,191,36,0.6)]' : 'text-white'}
                          >
                            {word}{' '}
                          </span>
                        ))}
                      </span>
                    </motion.div>
                  </AnimatePresence>
                </div>

                {/* Bottom Overlay */}
                <div className="relative z-20 pb-3 px-3 flex flex-col gap-2.5">
                  {/* Waveform Bar */}
                  <div className="flex items-center justify-between gap-1 h-6 px-2.5 bg-black/50 backdrop-blur-md rounded-lg border border-white/10">
                    <Volume2 size={11} className="text-blue-400 flex-shrink-0" />
                    <div className="flex items-end gap-[2px] h-3 flex-1 mx-1.5">
                      {[30, 80, 45, 95, 60, 100, 75, 40, 90, 65, 85, 50, 95, 70, 40, 85, 60].map((h, idx) => (
                        <div
                          key={idx}
                          className="w-1 bg-blue-400 rounded-full transition-all duration-300"
                          style={{
                            height: isPlaying ? `${Math.max(20, (h + (idx % 3) * 15) % 100)}%` : '20%',
                            opacity: isPlaying ? 0.9 : 0.3
                          }}
                        />
                      ))}
                    </div>
                    <span className="text-[9px] font-mono text-zinc-300">0:45</span>
                  </div>

                  {/* Channel Tag & Download */}
                  <div className="flex items-center justify-between text-xs text-white">
                    <div className="flex items-center gap-2">
                      <div className="w-6 h-6 rounded-full bg-gradient-to-tr from-blue-600 to-sky-400 flex items-center justify-center font-bold text-[10px]">
                        PS
                      </div>
                      <div className="flex flex-col">
                        <span className="font-semibold text-[11px] leading-none">@prompttoshort</span>
                        <span className="text-[9px] text-zinc-400 mt-0.5">Original Sound • AI Voice</span>
                      </div>
                    </div>

                    <button
                      onClick={handleGenerate}
                      className="p-1.5 rounded-full bg-white text-black hover:bg-blue-400 hover:text-white transition-colors cursor-pointer"
                      title="Quick Render"
                    >
                      <Download size={12} />
                    </button>
                  </div>

                  {/* Progress Bar */}
                  <div className="w-full h-1 bg-white/20 rounded-full overflow-hidden">
                    <div
                      className="h-full bg-blue-500 rounded-full transition-all duration-300"
                      style={{ width: `${((subtitleIndex + 1) / activePreset.subtitles.length) * 100}%` }}
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
              </Reveal>
      </div>
    </section>
  )
}
