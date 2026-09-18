import Nav from './components/Nav'
import ScrollProgress from './components/ScrollProgress'
import Hero from './components/Hero'
import PositioningStrip from './components/PositioningStrip'
import PromptStudio from './components/PromptStudio'
import { lazy, Suspense } from 'react'
const HowItWorks = lazy(() => import('./components/HowItWorks'))
const FeatureBento = lazy(() => import('./components/FeatureBento'))
const ShowcaseGallery = lazy(() => import('./components/ShowcaseGallery'))
const PricingPlans = lazy(() => import('./components/PricingPlans'))
const FAQSection = lazy(() => import('./components/FAQSection'))
const EarlyAccess = lazy(() => import('./components/EarlyAccess'))
const Footer = lazy(() => import('./components/Footer'))
import { AuthProvider } from './context/AuthContext'
import AuthModal from './components/auth/AuthModal'
import './landing.css'

interface LandingPageProps {
  user?: any
  config?: any
  onSignedIn?: () => void | Promise<void>
  onOpenStudio?: () => void
}

export default function LandingPage({
  user = null,
  config = null,
  onSignedIn = null,
  onOpenStudio = null,
}: LandingPageProps) {
  return (
    <AuthProvider
      initialUser={user}
      config={config}
      onSignedIn={onSignedIn}
      onOpenStudio={onOpenStudio}
    >
      <div className="landing-root relative min-h-screen w-full flex flex-col items-center bg-black text-white selection:bg-blue-600 selection:text-white overflow-x-clip">
        <a
          href="#studio"
          className="sr-only focus:not-sr-only focus:fixed focus:top-4 focus:left-4 focus:z-[9999] focus:px-4 focus:py-2 focus:rounded-lg focus:text-sm focus:font-medium bg-blue-600 text-white font-mono"
        >
          Skip to main content
        </a>

        <ScrollProgress />
        <Nav />

        <main id="main" tabIndex={-1} className="w-full flex-1 flex flex-col items-center outline-none">
          {/* Hero Section */}
          <Hero />

          {/* Key Metrics & Value Positioning */}
          <PositioningStrip />

          {/* Interactive Prompt-to-Short Studio Playground */}
          <PromptStudio />

          {/* 3-Step Production Pipeline Deep Dive */}
          <Suspense fallback={<div className="min-h-[600px]" />
}><HowItWorks /></Suspense>

          {/* Retention-Driven Bento Features */}
          <Suspense fallback={<div className="min-h-[800px]" />
}><FeatureBento /></Suspense>

          {/* High-Retention 9:16 Showcase Gallery */}
          <Suspense fallback={<div className="min-h-[600px]" />
}><ShowcaseGallery /></Suspense>

          {/* Creator & Agency Pricing Calculator */}
          <Suspense fallback={<div className="min-h-[800px]" />
}><PricingPlans /></Suspense>

          {/* Creator FAQs */}
          <Suspense fallback={<div className="min-h-[400px]" />
}><FAQSection /></Suspense>

          {/* Final Early Access / Free Credits CTA */}
          <Suspense fallback={<div className="min-h-[400px]" />
}><EarlyAccess /></Suspense>
        </main>

        <Suspense fallback={<div className="min-h-[200px]" />
}><Footer /></Suspense>

        <AuthModal />
      </div>
    </AuthProvider>
  )
}
