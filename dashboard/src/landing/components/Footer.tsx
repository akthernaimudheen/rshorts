export default function Footer() {
  const currentYear = new Date().getFullYear()

  const links = [
    { label: 'Studio Playground', href: '#studio' },
    { label: 'Pipeline', href: '#pipeline' },
    { label: 'Features', href: '#features' },
    { label: 'Showcase', href: '#showcase' },
    { label: 'Pricing', href: '#pricing' },
    { label: 'FAQ', href: '#faq' },
    { label: 'Create Now', href: '#waitlist' },
  ]

  return (
    <footer
      role="contentinfo"
      className="w-full border-t py-14 bg-black border-white/[0.08] flex flex-col items-center"
    >
      <div className="w-full max-w-[1280px] mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex flex-col md:flex-row items-start md:items-center justify-between gap-8 mb-10 pb-10 border-b border-white/[0.06]">
          {/* Brand */}
          <div className="flex flex-col gap-3 max-w-sm">
            <a
              href="/"
              className="flex items-center group outline-none"
              aria-label="PromptToShort home"
            >
              <img
                src="/pshots-logo.png"
                alt="PromptToShort — Prompt to Shots"
                className="h-8 w-auto object-contain transition-opacity duration-200 group-hover:opacity-90"
              />
            </a>
            <p className="text-xs text-zinc-400 leading-relaxed">
              The end-to-end generative AI engine turning single-sentence prompts into viral 9:16 vertical short-form videos.
            </p>
          </div>

          {/* Nav links */}
          <nav aria-label="Footer navigation">
            <ul className="flex flex-wrap gap-x-6 gap-y-3" role="list">
              {links.map((link) => (
                <li key={link.href}>
                  <a
                    href={link.href}
                    className="text-xs font-medium text-zinc-400 hover:text-white transition-colors duration-200 outline-none focus-visible:ring-2 focus-visible:ring-blue-500 rounded"
                  >
                    {link.label}
                  </a>
                </li>
              ))}
            </ul>
          </nav>
        </div>

        {/* Bottom bar */}
        <div className="flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-zinc-500 font-mono">
          <div className="flex items-center gap-2">
            <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
            <span>Private Beta Access</span>
          </div>

          <p className="text-[11px]">
            © {currentYear} PromptToShort · promptoshort.online · All rights reserved.
          </p>

          <div className="flex items-center gap-4 text-[11px]">
            <a href="/privacy" className="hover:text-zinc-300 transition-colors">Privacy Policy</a>
            <span>•</span>
            <a href="/terms" className="hover:text-zinc-300 transition-colors">Terms of Service</a>
          </div>
        </div>
      </div>
    </footer>
  )
}
