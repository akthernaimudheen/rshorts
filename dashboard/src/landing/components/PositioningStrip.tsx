import { motion, useReducedMotion } from 'motion/react'
import { viewportOptions } from '../lib/animations'
import { Flame, Clock, Radio, Award } from 'lucide-react'

const STATEMENTS = [
  {
    number: '01',
    icon: Flame,
    headline: 'Hooks That Earn the Next Second',
    sub: 'Stories open with a curiosity hook and move beat by beat, so viewers have a reason to keep watching.',
  },
  {
    number: '02',
    icon: Clock,
    headline: 'Topic to MP4 in Minutes',
    sub: 'No timelines to wrangle. Narration, matched stock footage, captions and music are assembled for you.',
  },
  {
    number: '03',
    icon: Radio,
    headline: 'Every Scene Checked',
    sub: 'Footage is checked against what the narration says, and scenes we cannot confirm are flagged before you download.',
  },
]

export default function PositioningStrip() {
  const shouldReduce = useReducedMotion()

  return (
    <section
      id="why"
      aria-label="Key positioning statements"
      className="w-full border-t border-b bg-[#04060A] relative z-20 py-16 sm:py-20 flex flex-col items-center justify-center"
      style={{ borderColor: 'rgba(255,255,255,0.08)' }}
    >
      <div className="w-full max-w-[1280px] mx-auto px-4 sm:px-6 lg:px-8 flex flex-col gap-10">

        {/* 3 Pillars Grid */}
        <div className="w-full grid grid-cols-1 md:grid-cols-3 gap-6">
          {STATEMENTS.map((item, i) => {
            const Icon = item.icon
            return (
              <motion.div
                key={item.number}
                initial={shouldReduce ? false : { opacity: 0, y: 16 }}
                whileInView={{ opacity: 1, y: 0 }}
                transition={{
                  duration: 0.55,
                  delay: i * 0.1,
                  ease: [0.23, 1, 0.32, 1],
                }}
                viewport={viewportOptions}
                className="p-8 rounded-2xl bg-zinc-950/60 border border-white/[0.08] hover:border-blue-500/30 transition-all duration-300 flex flex-col justify-between shadow-lg"
              >
                <div>
                  <div className="flex items-center justify-between mb-4">
                    <span className="font-mono text-xs tracking-[0.2em] uppercase font-bold text-blue-400">
                      {item.number}
                    </span>
                    <div className="p-2 rounded-xl bg-blue-500/10 text-blue-400 border border-blue-500/20">
                      <Icon size={16} />
                    </div>
                  </div>

                  <h3
                    className="font-display font-bold text-lg sm:text-xl text-white mb-2 leading-snug"
                    style={{ fontFamily: "'Space Grotesk', sans-serif" }}
                  >
                    {item.headline}
                  </h3>

                  <p className="text-sm text-zinc-400 leading-relaxed">
                    {item.sub}
                  </p>
                </div>
              </motion.div>
            )
          })}
        </div>
      </div>
    </section>
  )
}
