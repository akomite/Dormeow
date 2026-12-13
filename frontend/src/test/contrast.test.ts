import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect, it } from 'vitest'

const css = readFileSync(resolve('src/tokens.css'), 'utf8')
const palettes = css.split('}').filter(block => block.includes('--background:')).map(block =>
  Object.fromEntries([...block.matchAll(/--([\w-]+):\s*(#[\da-f]{6});/gi)].map(([, key, hex]) => [key, hex])),
)

function luminance(hex: string) {
  const [red, green, blue] = hex.slice(1).match(/../g)!.map(channel => {
    const value = parseInt(channel, 16) / 255
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  })
  return red * 0.2126 + green * 0.7152 + blue * 0.0722
}

it('keeps text and interactive indicators at WCAG AA contrast in both themes', () => {
  expect(palettes).toHaveLength(2)
  for (const palette of palettes) {
    const combinations: [string, string, number][] = [
      ['text', 'background', 4.5], ['text', 'surface', 4.5], ['text', 'tint', 4.5],
      ['secondary', 'background', 4.5], ['secondary', 'surface', 4.5],
      ['link', 'background', 4.5], ['link', 'surface', 4.5], ['link', 'tint', 4.5],
      ['on-accent', 'accent', 4.5], ['on-accent', 'accent-hover', 4.5], ['danger', 'surface', 4.5],
      ['receivable', 'surface', 4.5], ['receivable', 'tint', 4.5], ['danger', 'tint', 4.5],
      ['focus', 'background', 3], ['focus', 'surface', 3], ['focus', 'tint', 3],
      ['indicator', 'tint', 3], ['control', 'background', 3], ['control', 'surface', 3],
    ]
    for (const [foreground, background, minimum] of combinations) {
      const levels = [luminance(palette[foreground]), luminance(palette[background])]
      const ratio = (Math.max(...levels) + 0.05) / (Math.min(...levels) + 0.05)
      expect(ratio, `${foreground}/${background} on ${palette.background}`).toBeGreaterThanOrEqual(minimum)
    }
  }
})
