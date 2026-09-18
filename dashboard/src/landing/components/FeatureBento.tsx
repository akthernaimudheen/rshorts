import Reveal from './Reveal';
import { 
  Flame, 
  Type, 
  Mic, 
  Music, 
  TrendingUp, 
  Repeat, 
  Zap, 
  Check 
} from 'lucide-react'

export default function FeatureBento() {
  return (
    <section id="features" className="w-full py-28 sm:py-36 px-4 sm:px-6 lg:px-8 bg-black border-t border-white/[0.08] overflow-hidden flex flex-col items-center">
      {/* Clean Background */}

      <div className="w-full max-w-[1280px] mx-auto relative z-10 flex flex-col items-center">
        <Reveal className="w-full">
        {/* Section Header */}
        <div className="text-center max-w-2xl mx-auto mb-16 flex flex-col items-center">
          <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border border-indigo-500/30 bg-indigo-500/10 text-indigo-400 text-xs font-mono uppercase tracking-wider mb-4">
            <Zap size={14} />
            Built for Viral Velocity
          </div>
          <h2 className="text-3xl sm:text-4xl lg:text-5xl font-extrabold tracking-tight text-white mb-4 font-display leading-tight">
            Engineered for <span className="bg-gradient-to-r from-blue-400 to-indigo-400 bg-clip-text text-transparent">Maximum Watch Time</span>
          </h2>
          <p className="text-zinc-400 text-sm sm:text-base lg:text-lg">
            Shorts algorithms reward one primary metric: completion rate. Every feature in PromptToShort is optimized to stop the scroll and keep viewers through the final frame.
          </p>
        </div>

        {/* Bento Grid Layout */}
        <div className="w-full grid grid-cols-1 md:grid-cols-12 gap-6">
          {/* Card 1: AI Hook Engine (Spans 8 cols) */}
          <div className="md:col-span-8 p-6 sm:p-8 rounded-3xl border border-white/[0.08] bg-gradient-to-br from-zinc-950 via-[#0B0F1C] to-black relative overflow-hidden group hover:border-blue-500/40 transition-all duration-300 flex flex-col justify-between shadow-xl">
            <div className="relative z-10 flex flex-col justify-between h-full">
              <div className="max-w-lg">
                <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-amber-500/10 border border-amber-500/20 text-amber-400 text-xs font-mono mb-4">
                  <Flame size={13} />
                  Algorithmic Hook Scorer
                </div>
                <h3 className="text-xl sm:text-2xl font-bold text-white mb-2 font-display">
                  Algorithmic Hook Scorer
                </h3>
                <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed">
                  The AI detects curiosity cliffhangers and optimizes visual pacing for short-form video before rendering.
                </p>
              </div>
            </div>
          </div>

          {/* Card 2: Kinetic Subtitles (Spans 4 cols) */}
          <div className="md:col-span-4 p-6 sm:p-8 rounded-3xl border border-white/[0.08] bg-gradient-to-br from-zinc-950 via-[#0E0F14] to-black flex flex-col justify-between hover:border-blue-500/40 transition-all duration-300 shadow-xl">
            <div>
              <div className="w-10 h-10 rounded-2xl bg-sky-500/10 border border-sky-500/20 text-sky-400 flex items-center justify-center mb-5">
                <Type size={20} />
              </div>
              <h3 className="text-xl font-bold text-white mb-2 font-display">
                Kinetic Subtitle Styles
              </h3>
              <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed">
                Word-by-word karaoke highlighting, custom fonts, and sound-effect pops.
              </p>
            </div>

            <div className="mt-6 space-y-2.5">
              <div className="p-3 rounded-xl bg-zinc-900/80 border border-white/[0.06] text-center">
                <span className="text-xs font-black tracking-wide text-white uppercase">
                  DON'T <span className="text-yellow-400 bg-yellow-400/10 px-1.5 py-0.5 rounded">SKIP</span> THIS PART ⚡
                </span>
              </div>
              <div className="p-3 rounded-xl bg-zinc-900/80 border border-white/[0.06] text-center">
                <span className="text-xs font-bold tracking-wider text-cyan-300">
                  Secret Revealed in <span className="underline decoration-cyan-400 decoration-2">3 Seconds</span> 🔒
                </span>
              </div>
            </div>
          </div>

          {/* Card 3: Neural Voice Clones (Spans 4 cols) */}
          <div className="md:col-span-4 p-6 sm:p-8 rounded-3xl border border-white/[0.08] bg-gradient-to-br from-zinc-950 via-[#0F0F1A] to-black flex flex-col justify-between hover:border-blue-500/40 transition-all duration-300 shadow-xl">
            <div>
              <div className="w-10 h-10 rounded-2xl bg-blue-500/10 border border-blue-500/20 text-blue-400 flex items-center justify-center mb-5">
                <Mic size={20} />
              </div>
              <h3 className="text-xl font-bold text-white mb-2 font-display">
                Natural Narration Voices
              </h3>
              <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed">
                Deepgram Aura-2 voices with natural pacing and micro-pauses. English narration today.
              </p>
            </div>

            <div className="mt-6 rounded-xl overflow-hidden border border-white/[0.06] relative aspect-video">
              <img src="/assets/brand/cinematic_light.jpg" alt="Cinematic Studio Lighting" loading="lazy" decoding="async" className="w-full h-full object-cover" />
              <div className="absolute inset-0 bg-gradient-to-t from-black/80 to-transparent flex flex-col justify-end p-4">
                <span className="text-[10px] font-mono text-blue-400 font-semibold mb-1">STUDIO HQ</span>
                <span className="text-zinc-300 font-medium text-xs">Deep Noir Voiceover Demo</span>
              </div>
            </div>
          </div>

          {/* Card 4: Beat-Matched Audio (Spans 4 cols) */}
          <div className="md:col-span-4 p-6 sm:p-8 rounded-3xl border border-white/[0.08] bg-gradient-to-br from-zinc-950 via-[#0B0F1C] to-black flex flex-col justify-between hover:border-blue-500/40 transition-all duration-300 shadow-xl">
            <div>
              <div className="w-10 h-10 rounded-2xl bg-indigo-500/10 border border-indigo-500/20 text-indigo-400 flex items-center justify-center mb-5">
                <Music size={20} />
              </div>
              <h3 className="text-xl font-bold text-white mb-2 font-display">
                Auto-Ducking & Sound FX
              </h3>
              <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed">
                Background soundtrack automatically dips during speech, with riser whooshes and bass drops placed on cuts.
              </p>
            </div>

            <div className="mt-6 rounded-xl overflow-hidden border border-white/[0.06] relative aspect-video">
              <img src="/assets/brand/audio_waveform.jpg" alt="Beat-Matched Audio Waveform" loading="lazy" decoding="async" className="w-full h-full object-cover" />
              <div className="absolute inset-0 bg-black/40 flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity">
                <span className="px-3 py-1.5 rounded-full bg-indigo-500/80 text-white text-[10px] font-mono backdrop-blur-md">Auto-Ducking Active</span>
              </div>
            </div>
          </div>

          {/* Card 5: Faceless Batch Automation (Spans 4 cols) */}
          <div className="md:col-span-4 p-6 sm:p-8 rounded-3xl border border-white/[0.08] bg-gradient-to-br from-zinc-950 via-[#120D1A] to-black flex flex-col justify-between hover:border-blue-500/40 transition-all duration-300 shadow-xl">
            <div>
              <div className="w-10 h-10 rounded-2xl bg-purple-500/10 border border-purple-500/20 text-purple-400 flex items-center justify-center mb-5">
                <Repeat size={20} />
              </div>
              <h3 className="text-xl font-bold text-white mb-2 font-display">
                Built for Faceless Channels
              </h3>
              <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed">
                Make a short from a topic, review every scene, and download the MP4 to post on your own schedule.
              </p>
            </div>

            <div className="mt-6 flex items-center gap-4">
              <div className="flex flex-col gap-2 text-xs flex-1 min-w-0">
                <div className="flex items-center gap-2 text-zinc-300">
                  <Check size={14} className="text-emerald-400 flex-shrink-0" />
                  <span>Reviewed scene by scene</span>
                </div>
                <div className="flex items-center gap-2 text-zinc-300">
                  <Check size={14} className="text-emerald-400 flex-shrink-0" />
                  <span>Download the MP4 and post it yourself</span>
                </div>
              </div>
              <img
                src="/assets/product/phone-mockup.webp"
                alt="PromptToShort player on a phone"
                loading="lazy"
                decoding="async"
                className="w-20 h-auto flex-shrink-0 rounded-lg -rotate-6 drop-shadow-[0_8px_20px_rgba(37,99,235,0.35)]"
              />
            </div>
          </div>
        </div>
              </Reveal>
      </div>
    </section>
  )
}
