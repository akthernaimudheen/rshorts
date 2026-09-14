"use client";

import {
  useEffect,
  type AnchorHTMLAttributes,
  type CSSProperties,
  type ReactNode,
} from "react";
import { cn } from "../../lib/utils";

/* --- Background Artwork --- */
export const GHIBLI_DEFAULT_BACKGROUND = "/ghibli-robot-hero.jpg";

/* --- Fonts --- */
const FONT_HREFS = [
  "https://fonts.googleapis.com/css2?family=Averia+Serif+Libre:wght@300;400;700&display=swap",
  "https://api.fontshare.com/v2/css?f[]=general-sans@300,400,500,600&display=swap",
];

const SERIF = "'Averia Serif Libre', ui-serif, Georgia, Cambria, serif";
const SANS =
  "'General Sans', ui-sans-serif, system-ui, -apple-system, 'Segoe UI', sans-serif";

/** Adds each font stylesheet to the head once, however many heroes are mounted. */
function useWebFonts(enabled: boolean) {
  useEffect(() => {
    if (!enabled || typeof document === "undefined") return;
    for (const href of FONT_HREFS) {
      if (document.querySelector(`link[href="${href}"]`)) continue;
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = href;
      document.head.appendChild(link);
    }
  }, [enabled]);
}

/* --- Motion --- */
const HERO_STYLES = `
@keyframes ghibli-robot-hero-rise {
  from { opacity: 0; transform: translateY(16px); }
  to   { opacity: 1; transform: none; }
}
@media (prefers-reduced-motion: reduce) {
  .ghibli-robot-hero-rise { animation: none !important; opacity: 1 !important; transform: none !important; }
}
`;

const BUTTON_STYLES = `
@keyframes ghibli-robot-hero-sheen {
  from { transform: translateX(-140%) skewX(-16deg); }
  to   { transform: translateX(320%)  skewX(-16deg); }
}
.ghibli-robot-hero-sheen { transform: translateX(-140%) skewX(-16deg); }
.ghibli-robot-hero-btn:hover .ghibli-robot-hero-sheen {
  animation: ghibli-robot-hero-sheen 0.85s cubic-bezier(0.32, 0, 0.24, 1);
}
.ghibli-robot-hero-btn::after {
  content: "";
  position: absolute;
  inset: 1px;
  z-index: 1;
  border-radius: inherit;
  opacity: 0;
  mix-blend-mode: overlay;
  background: radial-gradient(101.79% 101.79% at 65.61% 81.79%, rgba(255,255,255,0.6) 0%, rgba(255,255,255,0) 100%);
  transition: opacity 0.3s ease-in-out;
}
.ghibli-robot-hero-btn:hover::after { opacity: 1; }
@media (prefers-reduced-motion: reduce) {
  .ghibli-robot-hero-btn:hover .ghibli-robot-hero-sheen { animation: none; }
}
`;

function rise(step: number): CSSProperties {
  return {
    animation: `ghibli-robot-hero-rise 0.7s cubic-bezier(0.22, 1, 0.36, 1) ${step * 0.09}s both`,
  };
}

/* --- Button --- */
export interface GhibliRobotHeroButtonProps
  extends AnchorHTMLAttributes<HTMLAnchorElement> {
  icon?: ReactNode;
  children?: ReactNode;
}

export function GhibliRobotHeroButton({
  icon,
  children,
  className,
  style,
  ...rest
}: GhibliRobotHeroButtonProps) {
  return (
    <a
      {...rest}
      className={cn(
        "ghibli-robot-hero-btn relative inline-flex w-fit items-center gap-[6px] overflow-hidden rounded-[10px]",
        "px-5 py-[10px] text-[16px] font-medium tracking-[-0.13px] text-white",
        "transition-transform duration-150 ease-out active:scale-[0.97]",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/70 focus-visible:ring-offset-2 focus-visible:ring-offset-transparent",
        className,
      )}
      style={{
        fontFamily: SANS,
        backgroundImage:
          "radial-gradient(101.79% 101.79% at 65.61% 81.79%, rgba(255,255,255,0.6) 0%, rgba(255,255,255,0) 100%), radial-gradient(114.65% 114.65% at 9.73% 17.27%, #1e82e0 0%, #1c38ea 100%)",
        backgroundBlendMode: "overlay, normal",
        boxShadow:
          "20px 20px 24px rgba(148,172,243,0.4), inset -3px -3px 4px rgba(191,229,251,0.4), inset 4px 4px 4px rgba(19,26,228,0.1)",
        ...style,
      }}
    >
      <style>{BUTTON_STYLES}</style>

      {/* The lit edge. Blurred by a hair so it reads as glass, not as a stroke. */}
      <span
        aria-hidden
        className="pointer-events-none absolute inset-0 z-20 blur-[1px]"
      >
        <span
          className="absolute -left-px -top-px z-20 h-full w-full"
          style={{
            opacity: 0.45,
            padding: 3,
            borderRadius: 10,
            background:
              "linear-gradient(176.87deg, rgba(255,255,255,0.5) 8.56%, rgba(255,255,255,0) 85.04%)",
            WebkitMask:
              "linear-gradient(#fff, #fff) content-box, linear-gradient(#fff, #fff)",
            WebkitMaskComposite: "xor",
            mask: "linear-gradient(#fff, #fff) content-box, linear-gradient(#fff, #fff)",
            maskComposite: "exclude",
          }}
        />
      </span>

      {/* The sweep. It waits off the left edge and crosses once per hover. */}
      <span
        aria-hidden
        className="ghibli-robot-hero-sheen pointer-events-none absolute inset-y-0 left-0 z-10 w-1/3 blur-[5px]"
        style={{
          background:
            "linear-gradient(90deg, rgba(255,255,255,0) 0%, rgba(255,255,255,0.55) 50%, rgba(255,255,255,0) 100%)",
        }}
      />

      {icon ? <span className="relative z-30 -mb-px">{icon}</span> : null}
      <span className="relative z-30">{children}</span>
    </a>
  );
}

/* --- Types --- */
export interface GhibliRobotHeroProps {
  image?: string;
  sources?: Array<{ src: string; width: number }>;
  sizes?: string;
  imageAlt?: string;
  focus?: string;
  eyebrow?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  ctaLabel?: string;
  ctaHref?: string;
  ctaIcon?: ReactNode;
  note?: ReactNode;
  scrim?: number;
  lead?: number;
  minHeight?: string;
  loadFonts?: boolean;
  children?: ReactNode;
  className?: string;
}

/* --- Component --- */
export function GhibliRobotHero({
  image = GHIBLI_DEFAULT_BACKGROUND,
  sources,
  sizes = "max(100vw, 180svh)",
  imageAlt = "",
  focus = "50% 62%",
  eyebrow,
  title,
  subtitle,
  ctaLabel,
  ctaHref = "#",
  ctaIcon,
  note,
  scrim = 0.85,
  lead = 0.34,
  minHeight = "100svh",
  loadFonts = true,
  children,
  className,
}: GhibliRobotHeroProps) {
  useWebFonts(loadFonts);

  const veil = Math.max(0, Math.min(1, scrim));

  return (
    <section
      className={cn(
        "relative isolate w-full overflow-hidden bg-[#0d2440]",
        className,
      )}
      style={{ minHeight, fontFamily: SANS }}
    >
      <style>{HERO_STYLES}</style>

      {/* Picture, then the two veils, then the copy */}
      <img
        src={image}
        srcSet={
          sources?.length
            ? sources.map((s) => `${s.src} ${s.width}w`).join(", ")
            : undefined
        }
        sizes={sources?.length ? sizes : undefined}
        alt={imageAlt}
        aria-hidden={imageAlt ? undefined : true}
        decoding="async"
        className="absolute inset-0 z-0 h-full w-full object-cover"
        style={{ objectPosition: focus }}
      />

      {veil > 0 ? (
        <>
          {/* Top subtle shade gradient */}
          <div
            aria-hidden
            className="absolute inset-0 z-0"
            style={{
              background: `linear-gradient(to bottom,
                rgba(5,18,40,${0.14 * veil}) 0%,
                rgba(5,18,40,${0.3 * veil}) 30%,
                rgba(5,18,40,${0.12 * veil}) 58%,
                rgba(5,18,40,0) 74%)`,
            }}
          />

          {/* Center pool of shade supporting text contrast */}
          <div
            aria-hidden
            className="absolute inset-0 z-0"
            style={{
              background: `radial-gradient(56% 54% at 50% ${lead * 100 + 12}%,
                rgba(3,14,32,${0.46 * veil}) 0%,
                rgba(3,14,32,${0.26 * veil}) 48%,
                rgba(3,14,32,0) 78%)`,
            }}
          />
        </>
      ) : null}

      <div
        className="relative z-10 flex h-full w-full flex-col items-center px-6 text-center sm:px-10"
        style={{
          minHeight,
          paddingTop: `calc(${lead} * ${minHeight} - 4rem)`,
          paddingBottom: "4rem",
        }}
      >
        {eyebrow ? (
          <p
            className="ghibli-robot-hero-rise mb-5 text-[13px] font-medium uppercase tracking-[0.18em] text-white/80"
            style={rise(0)}
          >
            {eyebrow}
          </p>
        ) : null}

        <h1
          className="ghibli-robot-hero-rise max-w-[20ch] text-balance text-[clamp(2.5rem,7.4vw,5rem)] font-normal leading-[1.02] tracking-[-0.02em] text-white"
          style={{
            ...rise(1),
            fontFamily: SERIF,
            textShadow: "0 2px 30px rgba(3,16,38,0.5)",
          }}
        >
          {title}
        </h1>

        {subtitle ? (
          <p
            className="ghibli-robot-hero-rise mt-6 max-w-[86ch] text-pretty text-[clamp(1rem,1.5vw,1.175rem)] font-normal leading-relaxed text-white/90"
            style={{
              ...rise(2),
              textShadow: "0 1px 18px rgba(3,16,38,0.5)",
            }}
          >
            {subtitle}
          </p>
        ) : null}

        <div
          className="ghibli-robot-hero-rise mt-9 flex flex-col items-center gap-3"
          style={rise(3)}
        >
          {children ??
            (ctaLabel ? (
              <GhibliRobotHeroButton href={ctaHref} icon={ctaIcon}>
                {ctaLabel}
              </GhibliRobotHeroButton>
            ) : null)}

          {note ? (
            <p
              className="text-[13px] text-white/75"
              style={{ textShadow: "0 1px 10px rgba(3,16,38,0.9)" }}
            >
              {note}
            </p>
          ) : null}
        </div>
      </div>
    </section>
  );
}

export default GhibliRobotHero;
