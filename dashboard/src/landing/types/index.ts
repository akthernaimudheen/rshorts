export type Palette = 'cobalt' | 'acid' | 'ember'

export interface PaletteConfig {
  id: Palette
  label: string
  bg: string
  accent: string
  soft: string
  hex: string
}

export const PALETTES: PaletteConfig[] = [
  {
    id: 'cobalt',
    label: 'Cobalt / Core',
    bg: '#08090B',
    accent: '#2457FF',
    soft: '#8EA6FF',
    hex: '#2457FF',
  },
  {
    id: 'acid',
    label: 'Acid / Signal',
    bg: '#0B0B0D',
    accent: '#D9FF3F',
    soft: '#EFFFA3',
    hex: '#D9FF3F',
  },
  {
    id: 'ember',
    label: 'Ember / Editorial',
    bg: '#11100F',
    accent: '#FF6A3D',
    soft: '#FFC0A9',
    hex: '#FF6A3D',
  },
]
