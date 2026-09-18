import Reveal from './Reveal';
import { useState } from 'react'
import { motion, AnimatePresence } from 'motion/react'
import { Play, Sparkles, Filter } from 'lucide-react'

interface ShowcaseItem {
  id: string
  title: string
  category: string
  prompt: string
  badge: string
  image: string
}

const ITEMS: ShowcaseItem[] = [
  {
    id: 'ghibli',
    title: 'The Sky Island That Froze in Time',
    category: 'Anime Story',
    prompt: 'Studio Ghibli style ancient floating sky castle with giant sacred tree, watercolor clouds, emotional soundtrack',
    badge: 'Example concept',
    image: '/assets/product/shorts/ghibli.jpg'
  },
  {
    id: 'scifi',
    title: 'The Forbidden Quantum Archive',
    category: 'Sci-Fi Lore',
    prompt: 'Hacker decoding holographic memory in rainy cyberpunk metropolis, cinematic sound design and low-pitch monologue',
    badge: 'Example concept',
    image: '/assets/product/shorts/scifi.jpg'
  },
  {
    id: 'history',
    title: 'The Lost Roman Vault Under the Forum',
    category: 'Mystery Doc',
    prompt: 'Archaeologist exploring candlelight secret chamber with gold masks, suspenseful narration and slow heartbeat audio',
    
    image: '/assets/product/shorts/history.jpg'
  },
  {
    id: 'product',
    title: 'Obsidian Perfume 3-Second Hook',
    category: 'E-Commerce UGC',
    prompt: 'Luxury matte obsidian perfume bottle, neon cyan water splashes in slow-motion, ASMR sound, viral aesthetic',
    badge: 'Example concept',
    image: '/assets/product/shorts/product.jpg'
  },
  {
    id: 'cyberpunk',
    title: 'Neon Tokyo: The Last Analog City',
    category: 'Cyberpunk',
    prompt: 'Lone hooded figure above a neon megacity, holographic billboards, rain-slick reflections, synthwave score',
    badge: 'Example concept',
    image: '/assets/product/cyberpunk-city.webp'
  },
  {
    id: 'abyss',
    title: 'The Sunken Cathedral of the Deep',
    category: 'Ocean Mystery',
    prompt: 'Scuba diver descending into drowned ruins, cathedral light shafts through blue water, distant shark silhouette',
    badge: 'Example concept',
    image: '/assets/product/underwater-ruins.webp'
  }
]

const CATEGORIES = ['All Stories', 'Anime Story', 'Sci-Fi Lore', 'Mystery Doc', 'E-Commerce UGC', 'Cyberpunk', 'Ocean Mystery']

export default function ShowcaseGallery() {
  const [selectedCategory, setSelectedCategory] = useState<string>('All Stories')
  const [activeModalItem, setActiveModalItem] = useState<ShowcaseItem | null>(null)

  const filteredItems = selectedCategory === 'All Stories'
    ? ITEMS
    : ITEMS.filter(item => item.category === selectedCategory)

  return (
    <section id="showcase" className="w-full py-28 sm:py-36 px-4 sm:px-6 lg:px-8 bg-[#04060A] border-t border-white/[0.08] overflow-hidden flex flex-col items-center">
      {/* Ambient background glow */}
      <div className="absolute top-1/3 left-1/2 -translate-x-1/2 w-[700px] max-w-full h-[500px] bg-blue-600/10 blur-[170px] rounded-full pointer-events-none" />

      <div className="w-full max-w-[1280px] mx-auto relative z-10 flex flex-col items-center">
        <Reveal className="w-full">
        {/* Section Header */}
        <div className="text-center max-w-2xl mx-auto mb-14 flex flex-col items-center">
          <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 text-sky-400 text-xs font-mono uppercase tracking-wider mb-4">
            <Sparkles size={14} />
            Output Showcase
          </div>
          <h2 className="text-3xl sm:text-4xl lg:text-5xl font-extrabold tracking-tight text-white mb-4 font-display leading-tight">
            Generated with PromptToShort
          </h2>
          <p className="text-zinc-400 text-sm sm:text-base lg:text-lg">
            Example concepts to show the range of stories you can make. Illustrative only — these are not customer channels or real view counts.
          </p>
        </div>

        {/* Filter Pills */}
        <div className="flex items-center justify-center gap-2 mb-10 flex-wrap">
          <span className="hidden sm:flex items-center gap-1.5 text-xs text-zinc-500 font-mono mr-2">
            <Filter size={13} />
            Category:
          </span>
          {CATEGORIES.map(category => (
            <button
              key={category}
              onClick={() => setSelectedCategory(category)}
              className={`px-4 py-2 rounded-full text-xs font-semibold transition-all cursor-pointer ${
                selectedCategory === category
                  ? 'bg-blue-600 text-white shadow-[0_0_20px_rgba(37,99,235,0.4)]'
                  : 'bg-zinc-900/80 text-zinc-400 border border-white/[0.06] hover:bg-zinc-800 hover:text-white'
              }`}
            >
              {category}
            </button>
          ))}
        </div>

        {/* 9:16 Video Showcase Grid */}
        <div className="w-full grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6">
          <AnimatePresence>
            {filteredItems.map(item => (
              <motion.div
                key={item.id}
                layout
                initial={{ opacity: 0, scale: 0.95 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.95 }}
                transition={{ duration: 0.3 }}
                className="group relative rounded-3xl overflow-hidden border border-white/[0.08] bg-zinc-950 aspect-[9/16] flex flex-col justify-between p-4 shadow-xl hover:border-blue-500/50 transition-all duration-300 cursor-pointer"
                onClick={() => setActiveModalItem(item)}
              >
                {/* Background Image */}
                <img
                  src={item.image}
                  alt={item.title}
                  loading="lazy"
                  decoding="async"
                  className="absolute inset-0 w-full h-full object-cover transition-transform duration-700 group-hover:scale-105"
                />

                {/* Dark Gradient Overlay */}
                <div className="absolute inset-0 bg-gradient-to-t from-black via-black/30 to-black/60 group-hover:via-black/20 transition-all duration-300" />

                {/* Top Header Badge */}
                <div className="relative z-10 flex items-center justify-between">
                  <span className="px-2.5 py-1 rounded-full bg-blue-500/30 backdrop-blur-md border border-blue-400/30 text-[10px] font-mono text-blue-200 font-semibold">
                    {item.badge}
                  </span>

                </div>

                {/* Center Hover Play Icon */}
                <div className="relative z-10 my-auto flex justify-center opacity-0 group-hover:opacity-100 transition-opacity duration-300">
                  <div className="w-14 h-14 rounded-full bg-blue-600/90 text-white flex items-center justify-center shadow-[0_0_30px_rgba(37,99,235,0.6)] backdrop-blur-md transform group-hover:scale-110 transition-transform">
                    <Play size={22} className="ml-1" fill="white" />
                  </div>
                </div>

                {/* Bottom Details */}
                <div className="relative z-10 flex flex-col gap-2">
                  <span className="text-[11px] font-mono text-blue-400 uppercase tracking-wider">{item.category}</span>
                  <h3 className="text-sm font-bold text-white line-clamp-2 leading-snug">
                    {item.title}
                  </h3>
                </div>
              </motion.div>
            ))}
          </AnimatePresence>
        </div>

        {/* Modal Inspector */}
        {activeModalItem && (
          <div
            className="fixed inset-0 z-50 bg-black/85 backdrop-blur-xl flex items-center justify-center p-4"
            onClick={() => setActiveModalItem(null)}
          >
            <div
              className="relative w-full max-w-2xl max-h-[90vh] overflow-y-auto bg-zinc-950 border border-white/15 rounded-3xl p-6 sm:p-8 flex flex-col md:flex-row gap-6 shadow-2xl"
              onClick={e => e.stopPropagation()}
            >
              {/* Left: 9:16 Card */}
              <div className="w-full md:w-56 aspect-[9/16] rounded-2xl overflow-hidden relative flex-shrink-0 border border-white/10">
                <img
                  src={activeModalItem.image}
                  alt={activeModalItem.title}
                  loading="lazy"
                  decoding="async"
                  className="w-full h-full object-cover"
                />
                <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-transparent flex items-end p-3">
                  <div className="text-white text-xs font-bold">{activeModalItem.badge}</div>
                </div>
              </div>

              {/* Right: Synthesis Info */}
              <div className="flex-1 flex flex-col justify-between min-w-0">
                <div>
                  <div className="flex items-center justify-between mb-3">
                    <span className="text-xs font-mono text-blue-400 uppercase">{activeModalItem.category}</span>
                    <button
                      onClick={() => setActiveModalItem(null)}
                      className="text-zinc-500 hover:text-white text-xs font-mono cursor-pointer p-1 rounded hover:bg-white/10"
                    >
                      [CLOSE ✕]
                    </button>
                  </div>

                  <h3 className="text-xl font-bold text-white mb-2 font-display">
                    {activeModalItem.title}
                  </h3>

                  <div className="mt-4 p-4 rounded-xl bg-zinc-900/90 border border-white/10">
                    <span className="text-[10px] font-mono text-zinc-400 uppercase tracking-wider block mb-1">
                      Raw AI Generation Prompt
                    </span>
                    <p className="text-xs text-zinc-200 font-mono leading-relaxed">
                      "{activeModalItem.prompt}"
                    </p>
                  </div>

                </div>

                <div className="mt-6 pt-4 border-t border-white/10 flex items-center justify-between">
                  <span className="text-xs text-zinc-400">Want to generate this style?</span>
                  <a
                    href="#waitlist"
                    onClick={() => setActiveModalItem(null)}
                    className="px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold shadow-md shadow-blue-600/30"
                  >
                    Use Template Now
                  </a>
                </div>
              </div>
            </div>
          </div>
        )}
              </Reveal>
      </div>
    </section>
  )
}
