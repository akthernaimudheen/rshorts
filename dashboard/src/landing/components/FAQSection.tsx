import Reveal from './Reveal';
import { useState } from 'react'
import { ChevronDown, HelpCircle } from 'lucide-react'

interface FAQItem {
  question: string
  answer: string
}

const FAQS: FAQItem[] = [
  {
    question: 'Can I monetize videos made with Prompt to Short on YouTube and TikTok?',
    answer: 'You can use your videos commercially. Footage comes from Pexels and Pixabay under their licences, and the source of every clip is recorded with your export. Each platform makes its own monetization decisions, so we cannot promise approval — an original script and your own angle on the topic matter most.'
  },
  {
    question: 'How long does it take to make a Short?',
    answer: 'Typically 5 to 15 minutes from approving your story to a finished MP4. You can follow each stage while it renders and keep working in the meantime.'
  },
  {
    question: 'Can I edit the script or change scenes after generating?',
    answer: 'You read and edit the story before anything is rendered. After rendering, every scene is checked against its narration, and any scene we could not confirm is flagged so you decide whether to keep the video. Swapping the footage for a single scene is not available yet.'
  },
  {
    question: 'How does Prompt to Short help with retention?',
    answer: 'Stories open with a curiosity hook and move beat by beat, narration uses natural neural voices, and captions highlight word by word. We do not promise a specific retention lift — your topic and angle still do most of the work.'
  },
  {
    question: 'Can I clone my own voice or use custom brand assets?',
    answer: 'Not yet. You choose from a set of natural narration voices. Custom voices and brand kits are not available today.'
  },
  {
    question: 'Can I schedule videos directly to YouTube Shorts, TikTok, and Instagram?',
    answer: 'Not yet. You download a 1080×1920 MP4 and upload it yourself, which also lets you write titles and descriptions in your own voice.'
  }
]

export default function FAQSection() {
  const [openIndex, setOpenIndex] = useState<number | null>(0)

  const toggle = (idx: number) => {
    setOpenIndex(prev => prev === idx ? null : idx)
  }

  return (
    <section id="faq" className="w-full py-28 sm:py-36 px-4 sm:px-6 lg:px-8 bg-[#06080D] border-t border-white/[0.08] overflow-hidden flex flex-col items-center">
      <div className="w-full max-w-[840px] mx-auto relative z-10 flex flex-col items-center">
        <Reveal className="w-full">
        {/* Section Header */}
        <div className="text-center mb-16 flex flex-col items-center">
          <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 text-sky-400 text-xs font-mono uppercase tracking-wider mb-4">
            <HelpCircle size={14} />
            Frequently Asked Questions
          </div>
          <h2 className="text-3xl sm:text-4xl lg:text-5xl font-extrabold tracking-tight text-white mb-4 font-display leading-tight">
            Everything You Need to Know
          </h2>
          <p className="text-zinc-400 text-sm sm:text-base lg:text-lg">
            Got questions about monetization, AI models, or workflow automation? We have answers.
          </p>
        </div>

        {/* Accordion List */}
        <div className="w-full space-y-3.5">
          {FAQS.map((faq, idx) => {
            const isOpen = openIndex === idx
            return (
              <div
                key={idx}
                className={`rounded-2xl border transition-all duration-200 overflow-hidden ${
                  isOpen
                    ? 'border-blue-500/60 bg-zinc-900/80 shadow-[0_0_20px_rgba(37,99,235,0.15)]'
                    : 'border-white/[0.08] bg-zinc-950/60 hover:border-white/20'
                }`}
              >
                <button
                  onClick={() => toggle(idx)}
                  className="w-full p-5 sm:p-6 text-left flex items-center justify-between gap-4 cursor-pointer"
                  aria-expanded={isOpen}
                >
                  <span className="text-sm sm:text-base font-semibold text-white tracking-tight">
                    {faq.question}
                  </span>
                  <div className={`p-1.5 rounded-full bg-zinc-800 text-zinc-300 transition-transform duration-300 flex-shrink-0 ${isOpen ? 'rotate-180 bg-blue-500 text-white' : ''}`}>
                    <ChevronDown size={15} />
                  </div>
                </button>

                {isOpen && (
                  <div className="px-5 sm:px-6 pb-6 pt-1 text-xs sm:text-sm text-zinc-300 leading-relaxed border-t border-white/[0.04]">
                    {faq.answer}
                  </div>
                )}
              </div>
            )
          })}
        </div>

        {/* Support Help Banner */}
        <div className="w-full mt-10 p-5 sm:p-6 rounded-2xl bg-zinc-950 border border-white/10 text-center flex flex-col sm:flex-row items-center justify-between gap-4">
          <div className="text-left">
            <h4 className="text-sm font-bold text-white">Have a question not answered here?</h4>
            <p className="text-xs text-zinc-400 mt-0.5">Our creator support team is active 24/7 on Discord.</p>
          </div>
          <a
            href="mailto:support@promptoshort.online"
            className="px-4 py-2.5 rounded-xl bg-zinc-800 hover:bg-zinc-700 text-white text-xs font-semibold whitespace-nowrap transition-colors"
          >
            Contact Creator Support
          </a>
        </div>
              </Reveal>
      </div>
    </section>
  )
}
