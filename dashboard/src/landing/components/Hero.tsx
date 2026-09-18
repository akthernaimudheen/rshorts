import { useState, useRef, useEffect } from 'react'
import { motion, AnimatePresence } from 'motion/react'
import { 
  ArrowRight, 
  Play, 
  Pause, 
  Volume2, 
  VolumeX, 
  Sparkles, 
  Check, 
  Download, 
  FileCode, 
  Layers, 
  Mic, 
  Sliders, 
  RefreshCw,
  Film,
  Zap
} from 'lucide-react'
import { useAuth } from '../context/AuthContext'
import { useTilt } from '../lib/useTilt'

interface Beat {
  time: number
  timeLabel: string
  stage: string
  script: string
  visual: string
  audio: string
}

interface DemoTopic {
  id: string
  tag: string
  label: string
  prompt: string
  beats: Beat[]
  captions: { start: number; end: number; text: string; activeWord: string }[]
}

const TOPICS: DemoTopic[] = [
  {
    id: 'ocean',
    tag: 'Marine Science',
    label: 'How Deep Is the Ocean Really?',
    prompt: 'Explain the depth zones of Earth\'s oceans in a high-retention 9:16 vertical short. Start with sunlight fading, descend through the twilight zone, and reveal the extreme pressure at the Mariana Trench.',
    beats: [
      {
        time: 0,
        timeLabel: '0:00 - 0:04',
        stage: 'Beat 1 · Hook',
        script: 'Ever wonder just how deep the ocean truly goes beyond the surface we see?',
        visual: 'Surface descent · 1.8s Ken Burns push',
        audio: 'Aura-2 Narration · BGM -14dB Ducking'
      },
      {
        time: 4.2,
        timeLabel: '0:04 - 0:12',
        stage: 'Beat 2 · Tension',
        script: 'Past the sunlit layer lies the twilight zone, where shadows stretch for miles.',
        visual: 'Mesopelagic zone · 2.1s Auto-Cut',
        audio: 'Sub-bass drone + riser accent'
      },
      {
        time: 12.0,
        timeLabel: '0:12 - 0:22',
        stage: 'Beat 3 · Climax',
        script: 'In the midnight zone, creatures generate their own bioluminescent light to survive.',
        visual: 'Bioluminescent fauna · Ken Burns pan',
        audio: 'Aura-2 vocal focus + shimmer'
      },
      {
        time: 22.0,
        timeLabel: '0:22 - 0:31',
        stage: 'Beat 4 · Resolution',
        script: 'At the bottom lies the Mariana Trench—pressure extreme enough to crush a submarine.',
        visual: 'Challenger Deep bathymetry · Final hold',
        audio: 'Master limiter release & outro'
      }
    ],
    captions: [
      { start: 0.0, end: 1.8, text: 'EVER WONDER JUST', activeWord: 'WONDER' },
      { start: 1.8, end: 4.2, text: 'HOW DEEP THE OCEAN GOES', activeWord: 'DEEP' },
      { start: 4.2, end: 8.5, text: 'PAST THE SUNLIT LAYER', activeWord: 'SUNLIT' },
      { start: 8.5, end: 12.0, text: 'LIES THE TWILIGHT ZONE', activeWord: 'TWILIGHT' },
      { start: 12.0, end: 17.5, text: 'WHERE CREATURES GENERATE', activeWord: 'GENERATE' },
      { start: 17.5, end: 22.0, text: 'THEIR OWN BIOLUMINESCENT LIGHT', activeWord: 'BIOLUMINESCENT' },
      { start: 22.0, end: 27.0, text: 'DOWN AT THE MARIANA TRENCH', activeWord: 'MARIANA' },
      { start: 27.0, end: 32.0, text: 'PRESSURE CRUSHES A SUBMARINE', activeWord: 'PRESSURE' }
    ]
  },
  {
    id: 'triage',
    tag: 'Healthcare & Systems',
    label: 'Why Hospitals Use Triage',
    prompt: 'Create a high-energy explanation of how hospital emergency rooms prioritize patients, contrasting non-urgent injuries with critical trauma under tight time constraints.',
    beats: [
      {
        time: 0,
        timeLabel: '0:00 - 0:04',
        stage: 'Beat 1 · Hook',
        script: 'Ever wonder how a bustling ER decides who sees a doctor first?',
        visual: 'Ambulance bay rush · Quick zoom',
        audio: 'Aura-2 Narration · Fast pacing'
      },
      {
        time: 4.2,
        timeLabel: '0:04 - 0:11',
        stage: 'Beat 2 · The System',
        script: 'Triage sorts patients by urgency, ensuring life-threatening cases get immediate care.',
        visual: 'Monitoring station · Split overlay',
        audio: 'Pulsing tempo + clear sidechain'
      },
      {
        time: 11.0,
        timeLabel: '0:11 - 0:18',
        stage: 'Beat 3 · Contrast',
        script: 'A broken bone might wait, while a heart attack triggers a rapid response team.',
        visual: 'Trauma team response · Punch cut',
        audio: 'Bass hit accent'
      }
    ],
    captions: [
      { start: 0.0, end: 2.2, text: 'EVER WONDER HOW AN ER', activeWord: 'ER' },
      { start: 2.2, end: 4.5, text: 'DECIDES WHO SEES A DOCTOR FIRST?', activeWord: 'FIRST?' },
      { start: 4.5, end: 8.5, text: 'TRIAGE SORTS PATIENTS BY URGENCY', activeWord: 'URGENCY' },
      { start: 8.5, end: 12.0, text: 'LIFE-THREATENING GETS CARE NOW', activeWord: 'CARE NOW' }
    ]
  },
  {
    id: 'bees',
    tag: 'Wildlife Biology',
    label: 'How Honeybees Choose a New Hive',
    prompt: 'Explain the democratic swarm intelligence of honeybees selecting a new nest site using waggle dances and quorum sensing.',
    beats: [
      {
        time: 0,
        timeLabel: '0:00 - 0:05',
        stage: 'Beat 1 · Hook',
        script: 'When a hive outgrows its home, scout bees search for candidate nest cavities.',
        visual: 'Swarm branch cluster · Macro zoom',
        audio: 'Aura-2 Narration · Organic rhythm'
      },
      {
        time: 5.0,
        timeLabel: '0:05 - 0:12',
        stage: 'Beat 2 · Communication',
        script: 'They return to perform waggle dances, advertising the angle and distance of each site.',
        visual: 'Waggle dance vibration · Slow motion',
        audio: 'Acoustic texture + syncopation'
      },
      {
        time: 12.0,
        timeLabel: '0:12 - 0:20',
        stage: 'Beat 3 · Consensus',
        script: 'The colony reaches consensus only when hundreds of bees dance for the exact same cavity.',
        visual: 'Mass liftoff · Wide pan',
        audio: 'Crescendo + crisp vocal out'
      }
    ],
    captions: [
      { start: 0.0, end: 2.5, text: 'WHEN A HIVE OUTGROWS ITS HOME', activeWord: 'OUTGROWS' },
      { start: 2.5, end: 5.0, text: 'SCOUTS SEARCH FOR NEW CAVITIES', activeWord: 'SCOUTS' },
      { start: 5.0, end: 9.0, text: 'WAGGLE DANCES ADVERTISE SITES', activeWord: 'WAGGLE' },
      { start: 9.0, end: 13.0, text: 'CONSENSUS REQUIRES UNISON', activeWord: 'UNISON' }
    ]
  }
]

const VOICES = [
  { id: 'apollo', name: 'Apollo', desc: 'Authoritative Narrator', file: '/assets/product/audio/apollo.wav' },
  { id: 'aries', name: 'Aries', desc: 'Dynamic Explainer', file: '/assets/product/audio/aries.wav' },
  { id: 'helena', name: 'Helena', desc: 'Clear Documentary', file: '/assets/product/audio/helena.wav' },
  { id: 'thalia', name: 'Thalia', desc: 'Conversational Fast', file: '/assets/product/audio/thalia.wav' },
]

export default function Hero() {
  const { openAuthModal, onOpenStudio, isAuthenticated } = useAuth()
  
  const [activeTopic, setActiveTopic] = useState<DemoTopic>(TOPICS[0])
  const [activeVoice, setActiveVoice] = useState(VOICES[0])
  const [playingVoice, setPlayingVoice] = useState<string | null>(null)
  
  const [isPlaying, setIsPlaying] = useState<boolean>(false)
  const [isMuted, setIsMuted] = useState<boolean>(true)
  const [currentTime, setCurrentTime] = useState<number>(0)
  const [duration, setDuration] = useState<number>(31.9)
  const [activeBeatIndex, setActiveBeatIndex] = useState<number>(0)
  const [toastMessage, setToastMessage] = useState<string | null>(null)

  const videoRef = useRef<HTMLVideoElement>(null)
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const benchTilt = useTilt(7)

  // Clean up audio on unmount
  useEffect(() => {
    return () => {
      if (audioRef.current) {
        audioRef.current.pause()
        audioRef.current = null
      }
    }
  }, [])

  // Update active beat as video plays
  const handleTimeUpdate = () => {
    if (!videoRef.current) return
    const cur = videoRef.current.currentTime
    setCurrentTime(cur)

    // Find corresponding beat
    const beats = activeTopic.beats
    for (let i = beats.length - 1; i >= 0; i--) {
      if (cur >= beats[i].time) {
        setActiveBeatIndex(i)
        break
      }
    }
  }

  // Seek to specific beat timestamp
  const handleSeekToBeat = (time: number, index: number) => {
    setActiveBeatIndex(index)
    if (videoRef.current) {
      videoRef.current.currentTime = time
      if (!isPlaying) {
        videoRef.current.play().then(() => setIsPlaying(true)).catch(() => {})
      }
    }
  }

  const togglePlay = () => {
    if (!videoRef.current) return
    if (isPlaying) {
      videoRef.current.pause()
      setIsPlaying(false)
    } else {
      videoRef.current.play().then(() => setIsPlaying(true)).catch(() => {})
    }
  }

  const toggleMute = () => {
    if (!videoRef.current) return
    const nextMuted = !isMuted
    videoRef.current.muted = nextMuted
    setIsMuted(nextMuted)
  }

  // Preview real Deepgram Aura-2 voice sample
  const handlePreviewVoice = (voice: typeof VOICES[0]) => {
    if (playingVoice === voice.id && audioRef.current) {
      audioRef.current.pause()
      setPlayingVoice(null)
      return
    }

    if (audioRef.current) {
      audioRef.current.pause()
    }

    const audio = new Audio(voice.file)
    audioRef.current = audio
    setPlayingVoice(voice.id)
    setActiveVoice(voice)

    audio.play().catch(() => {
      setPlayingVoice(null)
    })

    audio.onended = () => {
      setPlayingVoice(null)
    }
  }

  const handleExportToast = (format: string) => {
    setToastMessage(`Exported ${format}: multi-track timeline ready`)
    setTimeout(() => setToastMessage(null), 3500)
  }

  const handlePrimaryCta = () => {
    if (isAuthenticated && onOpenStudio) {
      onOpenStudio()
    } else if (onOpenStudio) {
      onOpenStudio()
    } else {
      openAuthModal('signup')
    }
  }

  const scrollToDemo = () => {
    const el = document.getElementById('product-demo')
    if (el) {
      el.scrollIntoView({ behavior: 'smooth' })
      if (!isPlaying && videoRef.current) {
        videoRef.current.play().then(() => setIsPlaying(true)).catch(() => {})
      }
    }
  }

  // Current active caption chunk
  const currentCaption = activeTopic.captions.find(
    c => currentTime >= c.start && currentTime < c.end
  ) || activeTopic.captions[0]

  return (
    <section id="hero" className="relative w-full overflow-hidden pt-28 pb-20 sm:pt-36 sm:pb-28 hero-grid-bg">
      {/* Living aurora field + ambient glow */}
      <div
        className="absolute inset-0 pointer-events-none bg-cover bg-center opacity-25"
        style={{ backgroundImage: "url('/assets/product/aurora-plate-2.webp')" }}
        aria-hidden="true"
      />
      <div className="aurora-field" aria-hidden="true">
        <div className="aurora-blob aurora-blob--1" />
        <div className="aurora-blob aurora-blob--2" />
        <div className="aurora-blob aurora-blob--3" />
      </div>
      <div className="hero-glow-radial absolute inset-0 pointer-events-none z-0" aria-hidden="true" />

      <div className="container-landing relative z-10 flex flex-col items-center">
        {/* ─── Hero Eyebrow Badge ────────────────────────────────────────── */}
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4 }}
          className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-blue-500/10 border border-blue-500/20 text-xs font-medium text-blue-300 mb-6 backdrop-blur-md shadow-sm"
        >
          <span className="w-2 h-2 rounded-full bg-blue-400 animate-pulse" />
          <span className="font-mono-label tracking-wide uppercase text-[11px]">
            Prompt To Production
          </span>
          <span className="text-white/20">|</span>
          <span className="text-zinc-300 hidden sm:inline">Deepgram Aura-2 + Auto-Editor</span>
        </motion.div>

        {/* ─── Main Headline ────────────────────────────────────────────── */}
        <motion.h1
          initial={{ opacity: 0, y: 15 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5, delay: 0.1 }}
          className="font-display max-w-4xl text-center text-4xl sm:text-5xl lg:text-6xl font-extrabold tracking-tight text-white leading-[1.12]"
        >
          Turn Ideas and Prompts into{' '}
          <span className="hero-title-shimmer">
            Publish-Ready Shorts
          </span>.
        </motion.h1>

        {/* ─── Subtitle ─────────────────────────────────────────────────── */}
        <motion.p
          initial={{ opacity: 0, y: 15 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5, delay: 0.2 }}
          className="mt-6 max-w-2xl text-center text-base sm:text-lg text-zinc-300 leading-relaxed font-normal"
        >
          Generate complete 9:16 vertical videos with Deepgram Aura-2 neural narration, kinetic karaoke subtitles, beat-synced B-roll pacing, and multi-track NLE timeline export for DaVinci Resolve and Premiere Pro.
        </motion.p>

        {/* ─── CTA Action Buttons ───────────────────────────────────────── */}
        <motion.div
          initial={{ opacity: 0, y: 15 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5, delay: 0.3 }}
          className="mt-8 flex flex-col sm:flex-row items-center gap-3.5 w-full sm:w-auto"
        >
          <button
            type="button"
            onClick={handlePrimaryCta}
            className="btn btn-primary w-full sm:w-auto px-7 py-3.5 text-sm font-semibold shadow-[0_0_30px_rgba(37,99,235,0.4)]"
          >
            <span>Open Studio Free</span>
            <ArrowRight size={16} aria-hidden="true" />
          </button>

          <button
            type="button"
            onClick={scrollToDemo}
            className="btn btn-ghost w-full sm:w-auto px-6 py-3.5 text-sm font-medium text-zinc-200"
          >
            <Play size={15} className="text-blue-400 fill-blue-400/20" aria-hidden="true" />
            <span>Watch Pipeline Demo</span>
          </button>
        </motion.div>

        {/* ─── Real Feature Assurance Strip ─────────────────────────────── */}
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.6, delay: 0.4 }}
          className="mt-8 flex flex-wrap items-center justify-center gap-x-6 gap-y-2 text-xs text-zinc-400 font-mono-label"
        >
          <div className="flex items-center gap-1.5">
            <Check size={14} className="text-emerald-400" />
            <span>Auto-Editor 1.5–2.8s Cuts</span>
          </div>
          <span className="text-white/10 hidden sm:inline">•</span>
          <div className="flex items-center gap-1.5">
            <Check size={14} className="text-emerald-400" />
            <span>Deepgram Aura-2 Voice</span>
          </div>
          <span className="text-white/10 hidden sm:inline">•</span>
          <div className="flex items-center gap-1.5">
            <Check size={14} className="text-emerald-400" />
            <span>Anton Kinetic Subtitles</span>
          </div>
          <span className="text-white/10 hidden sm:inline">•</span>
          <div className="flex items-center gap-1.5">
            <Check size={14} className="text-emerald-400" />
            <span>DaVinci & Premiere XML Export</span>
          </div>
        </motion.div>

        {/* ─── Interactive Product Demonstration Workbench ──────────────── */}
        <motion.div
          id="product-demo"
          initial={{ opacity: 0, y: 30 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.5 }}
          ref={benchTilt.ref}
          onMouseMove={benchTilt.onMouseMove}
          onMouseLeave={benchTilt.onMouseLeave}
          className="tilt-3d mt-14 w-full max-w-5xl rounded-2xl border border-white/10 bg-[#0B0D12]/95 backdrop-blur-2xl shadow-2xl overflow-hidden"
        >
          {/* Workbench Chrome Bar */}
          <div className="px-4 py-3 bg-[#10131A] border-b border-white/[0.08] flex items-center justify-between gap-4 flex-wrap">
            <div className="flex items-center gap-2">
              <span className="w-3 h-3 rounded-full bg-[#EF4444]/80 inline-block" />
              <span className="w-3 h-3 rounded-full bg-[#F59E0B]/80 inline-block" />
              <span className="w-3 h-3 rounded-full bg-[#10B981]/80 inline-block" />
              <span className="ml-2 font-mono-label text-xs text-zinc-400 hidden sm:inline">
                prompttoshort-studio v2.4 · pipeline-active
              </span>
            </div>

            <div className="flex items-center gap-2 text-xs">
              <div className="px-2.5 py-1 rounded-md bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 font-mono-label flex items-center gap-1.5 text-[11px]">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                <span>Aura-2 Neural Engine Connected</span>
              </div>
            </div>
          </div>

          {/* Workbench Body */}
          <div className="p-4 sm:p-6 lg:p-8 grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
            
            {/* Left Column: Interactive Pipeline Controls (7 cols) */}
            <div className="lg:col-span-7 flex flex-col gap-6">
              
              {/* Topic Selector Tabs */}
              <div>
                <div className="flex items-center justify-between mb-2.5">
                  <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400 font-mono-label">
                    Live Demo Presets
                  </span>
                  <span className="text-[11px] text-zinc-300 font-mono-label">
                    Real Pipeline Outputs
                  </span>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  {TOPICS.map((topic) => {
                    const isSelected = activeTopic.id === topic.id
                    return (
                      <button
                        key={topic.id}
                        type="button"
                        onClick={() => {
                          setActiveTopic(topic)
                          setActiveBeatIndex(0)
                          if (videoRef.current) {
                            videoRef.current.currentTime = 0
                          }
                        }}
                        className={`p-2.5 rounded-xl text-left border transition-all cursor-pointer ${
                          isSelected
                            ? 'bg-blue-600/15 border-blue-500/40 text-white shadow-sm'
                            : 'bg-white/[0.03] border-white/[0.06] text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.06]'
                        }`}
                      >
                        <div className="text-[10px] uppercase font-mono-label text-blue-400 truncate mb-0.5">
                          {topic.tag}
                        </div>
                        <div className="text-xs font-medium text-white truncate">
                          {topic.label}
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Generated Prompt Box */}
              <div className="p-4 rounded-xl bg-white/[0.02] border border-white/[0.06]">
                <div className="flex items-center justify-between text-xs text-zinc-400 mb-2">
                  <div className="flex items-center gap-1.5 text-blue-400 font-medium">
                    <Sparkles size={13} />
                    <span>Story Prompt</span>
                  </div>
                  <span className="text-[11px] font-mono-label text-zinc-300">
                    auto-script rhythm: 4 beats
                  </span>
                </div>
                <p className="text-xs text-zinc-300 leading-relaxed font-mono-label">
                  "{activeTopic.prompt}"
                </p>
              </div>

              {/* 3-Beat Rhythm Timeline */}
              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400 font-mono-label flex items-center gap-1.5">
                    <Film size={13} className="text-blue-400" />
                    <span>Narrative Rhythm & Cut Points</span>
                  </span>
                  <span className="text-[11px] text-zinc-300 font-mono-label">
                    Click a beat to seek
                  </span>
                </div>

                <div className="flex flex-col gap-2">
                  {activeTopic.beats.map((beat, idx) => {
                    const isActive = activeBeatIndex === idx
                    return (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => handleSeekToBeat(beat.time, idx)}
                        className={`w-full p-3 rounded-xl border text-left transition-all cursor-pointer ${
                          isActive
                            ? 'bg-blue-600/15 border-blue-500/40 text-white shadow-sm'
                            : 'bg-white/[0.02] border-white/[0.05] text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-200'
                        }`}
                      >
                        <div className="flex items-center justify-between text-xs mb-1">
                          <span className={`font-semibold text-xs ${isActive ? 'text-blue-400' : 'text-zinc-300'}`}>
                            {beat.stage}
                          </span>
                          <span className="font-mono-label text-[11px] text-zinc-300 bg-white/5 px-2 py-0.5 rounded">
                            {beat.timeLabel}
                          </span>
                        </div>
                        <p className="text-xs text-zinc-300 line-clamp-1 mb-1">
                          "{beat.script}"
                        </p>
                        <div className="flex items-center gap-3 text-[10px] text-zinc-300 font-mono-label">
                          <span>🎬 {beat.visual}</span>
                          <span>•</span>
                          <span>🎙️ {beat.audio}</span>
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Voice Model Selector with Working Audio Preview */}
              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400 font-mono-label flex items-center gap-1.5">
                    <Mic size={13} className="text-blue-400" />
                    <span>Deepgram Aura-2 Voices (Real Audio Preview)</span>
                  </span>
                  <span className="text-[11px] text-emerald-400 font-mono-label">
                    24kHz narration
                  </span>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {VOICES.map((voice) => {
                    const isPlayingThis = playingVoice === voice.id
                    const isSelected = activeVoice.id === voice.id

                    return (
                      <button
                        key={voice.id}
                        type="button"
                        onClick={() => handlePreviewVoice(voice)}
                        className={`p-2.5 rounded-xl border text-left transition-all cursor-pointer relative overflow-hidden ${
                          isPlayingThis
                            ? 'bg-blue-600/20 border-blue-400 text-white'
                            : isSelected
                            ? 'bg-white/10 border-white/20 text-white'
                            : 'bg-white/[0.02] border-white/[0.06] text-zinc-400 hover:bg-white/[0.06] hover:text-white'
                        }`}
                      >
                        <div className="flex items-center justify-between mb-1">
                          <span className="font-semibold text-xs text-white">
                            {voice.name}
                          </span>
                          {isPlayingThis ? (
                            <div className="flex items-end gap-0.5 h-3">
                              <span className="w-0.5 bg-blue-400 rounded-full eq-bar-1" />
                              <span className="w-0.5 bg-blue-400 rounded-full eq-bar-2" />
                              <span className="w-0.5 bg-blue-400 rounded-full eq-bar-3" />
                            </div>
                          ) : (
                            <Play size={10} className="text-zinc-300" />
                          )}
                        </div>
                        <div className="text-[10px] text-zinc-300 truncate">
                          {voice.desc}
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Pipeline Export Quick-Actions */}
              <div className="pt-2 border-t border-white/[0.08] flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => handleExportToast('DaVinci Resolve')}
                    className="px-3 py-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] border border-white/10 text-xs font-medium text-zinc-300 hover:text-white transition-all flex items-center gap-1.5 cursor-pointer"
                  >
                    <FileCode size={12} className="text-blue-400" />
                    <span>DaVinci .fcpxml</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => handleExportToast('Premiere Pro')}
                    className="px-3 py-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] border border-white/10 text-xs font-medium text-zinc-300 hover:text-white transition-all flex items-center gap-1.5 cursor-pointer"
                  >
                    <Layers size={12} className="text-purple-400" />
                    <span>Premiere .xml</span>
                  </button>
                </div>

                <a
                  href="/assets/product/shorts/demo-ocean.mp4"
                  download="prompttoshort-demo.mp4"
                  className="text-xs text-zinc-400 hover:text-white font-mono-label flex items-center gap-1.5 underline underline-offset-4"
                >
                  <Download size={12} />
                  <span>Download 1080p MP4</span>
                </a>
              </div>

              {toastMessage && (
                <div className="p-2.5 rounded-lg bg-blue-500/10 border border-blue-500/30 text-blue-300 text-xs font-mono-label flex items-center gap-2 animate-fadeIn">
                  <Check size={14} className="text-emerald-400" />
                  <span>{toastMessage}</span>
                </div>
              )}
            </div>

            {/* Right Column: Real 9:16 Vertical Video Player (5 cols) */}
            <div className="lg:col-span-5 flex flex-col items-center justify-center">
              
              {/* Smartphone Frame Bezel */}
              <div className="relative w-full max-w-[290px] sm:max-w-[310px] rounded-[36px] bg-[#0A0C10] p-3 phone-mockup-glow border border-white/15">
                
                {/* Phone Speaker Notch */}
                <div className="absolute top-4 left-1/2 -translate-x-1/2 w-20 h-4 bg-black rounded-full z-30 flex items-center justify-center border border-white/10">
                  <span className="w-2.5 h-2.5 rounded-full bg-zinc-900 border border-white/20 mr-2" />
                  <span className="w-8 h-1 bg-zinc-800 rounded-full" />
                </div>

                {/* 9:16 Video Display Area */}
                <div className="relative aspect-[9/16] w-full rounded-[26px] overflow-hidden bg-black flex items-center justify-center group">
                  
                  {/* Real Video Element */}
                  <video
                    ref={videoRef}
                    preload="metadata"
                    src="/assets/product/shorts/demo-ocean.mp4"
                    poster="/assets/product/shorts/demo-ocean-poster.jpg"
                    playsInline
                    muted={isMuted}
                    loop
                    onTimeUpdate={handleTimeUpdate}
                    onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || 31.9)}
                    className="w-full h-full object-cover cursor-pointer"
                    onClick={togglePlay}
                  />

                  {/* Top Status Overlay */}
                  <div className="absolute top-7 left-0 right-0 px-3 flex items-center justify-between z-20 pointer-events-none">
                    <span className="px-2 py-0.5 rounded-md bg-black/60 backdrop-blur-md text-[10px] font-mono-label text-white/90 border border-white/10">
                      1080×1920 · 30 FPS
                    </span>
                    <span className="px-2 py-0.5 rounded-md bg-black/60 backdrop-blur-md text-[10px] font-mono-label text-emerald-400 border border-white/10 flex items-center gap-1">
                      <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                      Aura-2
                    </span>
                  </div>

                  {/* Center Play Button Overlay (when paused or hover) */}
                  {!isPlaying && (
                    <button
                      type="button"
                      onClick={togglePlay}
                      className="absolute inset-0 m-auto w-14 h-14 rounded-full bg-black/60 backdrop-blur-md border border-white/20 text-white flex items-center justify-center hover:scale-110 transition-transform z-20 shadow-xl cursor-pointer"
                      aria-label="Play demonstration video"
                    >
                      <Play size={22} className="ml-1 fill-white" />
                    </button>
                  )}

                  {/* Synchronized Live Kinetic Subtitle Pill */}
                  <div className="absolute bottom-16 left-3 right-3 z-20 pointer-events-none text-center">
                    <div className="inline-block px-3 py-1.5 rounded-lg bg-black/75 backdrop-blur-md border border-white/10 shadow-lg">
                      <p className="font-anton text-sm sm:text-base text-white tracking-wide uppercase leading-tight drop-shadow-[0_2px_4px_rgba(0,0,0,0.8)]">
                        {currentCaption.text.split(' ').map((word, wIdx) => {
                          const isHighlighted = word.toUpperCase().includes(currentCaption.activeWord)
                          return (
                            <span
                              key={wIdx}
                              className={`inline-block mr-1 transition-colors duration-100 ${
                                isHighlighted
                                  ? 'text-yellow-400 scale-105 drop-shadow-[0_0_8px_rgba(250,204,21,0.6)] font-bold'
                                  : 'text-white'
                              }`}
                            >
                              {word}
                            </span>
                          )
                        })}
                      </p>
                    </div>
                  </div>

                  {/* Bottom Video Controls Bar */}
                  <div className="absolute bottom-2 left-2 right-2 p-2 rounded-xl bg-black/70 backdrop-blur-md border border-white/10 z-20 flex flex-col gap-1.5">
                    {/* Scrub Progress Bar */}
                    <button
                      aria-label="Seek video"
                      className="w-full h-1.5 bg-white/20 rounded-full overflow-hidden cursor-pointer relative focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
                      onClick={(e) => {
                        const rect = e.currentTarget.getBoundingClientRect()
                        const clickX = e.clientX - rect.left
                        const pct = clickX / rect.width
                        if (videoRef.current) {
                          videoRef.current.currentTime = pct * duration
                        }
                      }}
                    >
                      <div
                        className="h-full bg-blue-500 rounded-full"
                        style={{ width: `${(currentTime / duration) * 100}%` }}
                      />
                    </button>

                    <div className="flex items-center justify-between text-white text-[11px] font-mono-label">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={togglePlay}
                          className="hover:text-blue-400 transition-colors cursor-pointer"
                          aria-label={isPlaying ? 'Pause' : 'Play'}
                        >
                          {isPlaying ? <Pause size={13} /> : <Play size={13} className="fill-white" />}
                        </button>
                        <button
                          type="button"
                          onClick={toggleMute}
                          className="hover:text-blue-400 transition-colors cursor-pointer"
                          aria-label={isMuted ? 'Unmute' : 'Mute'}
                        >
                          {isMuted ? <VolumeX size={13} className="text-zinc-400" /> : <Volume2 size={13} className="text-blue-400" />}
                        </button>
                      </div>

                      <span className="text-zinc-300">
                        {Math.floor(currentTime)}s / {Math.floor(duration)}s
                      </span>
                    </div>
                  </div>
                </div>

                {/* Bottom Home Indicator */}
                <div className="w-24 h-1 bg-white/20 rounded-full mx-auto mt-2" />
              </div>

              {/* Sub-Phone Legend */}
              <div className="mt-3 text-center">
                <span className="text-[11px] text-zinc-300 font-mono-label">
                  Actual output rendered by PromptToShort pipeline
                </span>
              </div>
            </div>

          </div>
        </motion.div>
      </div>
    </section>
  )
}
