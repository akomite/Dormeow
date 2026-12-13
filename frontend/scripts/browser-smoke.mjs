import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { chromium } from 'playwright-core'
import { liveIdentity } from './live-identity.mjs'
import { liveFinance } from './live-finance.mjs'

const origin = 'http://127.0.0.1:4173'
const server = spawn(process.execPath, ['node_modules/vite/bin/vite.js', 'preview', '--host', '127.0.0.1', '--port', '4173', '--strictPort'], { stdio: 'inherit' })
let browser
try {
  for (let attempt = 0; ; attempt++) {
    assert.equal(server.exitCode, null, 'Vite preview exited')
    if (await fetch(origin).then(response => response.ok).catch(() => false)) break
    assert.ok(attempt < 40, 'Vite preview did not start')
    await new Promise(resolve => setTimeout(resolve, 250))
  }
  browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH })
  const page = await browser.newPage({ reducedMotion: 'reduce', colorScheme: 'light' })
  const pageErrors = []
  page.on('pageerror', error => pageErrors.push(error.message))
  if (process.argv.includes('--live')) {
    await liveIdentity({ browser, origin })
  }
  if (process.argv.includes('--finance-live')) {
    await liveFinance({ browser, origin })
  }
  let session = {
    id: '12345678-1234-4123-8123-000000000000', login: 'smoke', status: 'ACTIVE',
    profile_completed: true, profile: null,
  }
  await page.routeWebSocket('**/ws/v1/finance', () => {})
  await page.route('**/api/v1/**', route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/auth/me')) {
      return session ? route.fulfill({ json: session }) : route.fulfill({
        status: 401, json: { error: { code: 'AUTH_REQUIRED', message: '', request_id: 'smoke', details: {} } },
      })
    }
    if (url.pathname.endsWith('/avatars') || url.pathname.endsWith('/users')) return route.fulfill({ json: [] })
    if (url.pathname.endsWith('/finance/pairs')) return route.fulfill({ json: { items: [], next_cursor: null } })
    throw new Error('Unexpected smoke request: ' + url.pathname)
  })
  for (const [width, height] of [[320, 700], [390, 844], [768, 900], [1024, 900], [1440, 900]]) {
    await page.setViewportSize({ width, height })
    await page.goto(origin)
    await page.getByRole('heading', { name: 'Главная', level: 1 }).waitFor()
    await page.evaluate(() => document.fonts.ready)
    const nav = page.getByRole('navigation')
    assert.equal(await nav.getByRole('link').count(), width < 928 ? 4 : 5)
    assert.equal(await page.getByRole('link', { name: 'Настройки' }).count(), 1)
    const first = await nav.getByRole('link').first().boundingBox()
    const last = await nav.getByRole('link').last().boundingBox()
    assert.ok(width < 928 ? first.x < last.x : first.y < last.y)
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width)
    console.log(`Layout ${width}×${height}: passed`)
  }

  const focused = name => page.getByRole('button', { name }).evaluate(node => node === document.activeElement)
  await page.keyboard.press('Tab')
  assert.equal(await page.locator(':focus').textContent(), 'К содержимому')
  await page.keyboard.press('Enter')
  assert.equal(await page.locator(':focus').getAttribute('id'), 'content')
  await page.getByRole('button', { name: 'Switch to English' }).focus()
  await page.keyboard.press('Enter')
  await page.getByRole('heading', { name: 'Home', level: 1 }).waitFor()
  await page.keyboard.press('Tab')
  assert.ok(await focused('Dark theme'))
  await page.keyboard.press('Space')
  assert.equal(await page.locator('html').getAttribute('data-theme'), 'dark')
  await page.keyboard.press('Shift+Tab')
  assert.ok(await focused('Переключить на русский'))
  await page.getByRole('link', { name: 'Settings' }).click()
  const reset = page.getByRole('button', { name: 'Reset preferences' })
  await reset.focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog', { name: 'Reset language and theme?' })
  await dialog.waitFor()
  assert.ok(await focused('Cancel'))
  await page.keyboard.press('Escape')
  await dialog.waitFor({ state: 'hidden' })
  assert.ok(await focused('Reset preferences'))
  await page.reload()
  assert.equal(await page.locator('html').getAttribute('lang'), 'en')
  assert.equal(await page.locator('html').getAttribute('data-theme'), 'dark')

  await page.setViewportSize({ width: 320, height: 700 })
  for (const path of ['/', '/settings', '/people', '/finance', '/finance/new', '/profile/setup', '/login', '/register']) {
    if (path === '/profile/setup') session = { ...session, profile_completed: false }
    if (path === '/login') session = null
    await page.goto(origin + path)
    await page.locator('h1').waitFor()
    await page.evaluate(() => { document.documentElement.style.fontSize = '200%' })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320)
  }
  assert.ok(await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches))
  assert.deepEqual(pageErrors, [])
  console.log('Keyboard, dialog focus, persisted preferences, 200% text, and reduced motion: passed')
} finally {
  await browser?.close()
  server.kill()
}
