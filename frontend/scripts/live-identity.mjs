import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { join } from 'node:path'

const testPhone = '+70000000001'
const testBank = 'Тестовый банк'
const operator = 'pr10_operator'

export function cli(args, passwords, project = 'dormeow-pr10') {
  const script = 'import sys; from backend.app.auth import cli; cli.read_password = lambda _: input(); raise SystemExit(cli.main())'
  const result = spawnSync('docker', ['compose', '--env-file', '.env.example', '-p', project,
    'exec', '-T', 'backend', 'python', '-c', script, ...args], {
    cwd: new URL('../../', import.meta.url), encoding: 'utf8', input: passwords.join('\n') + '\n',
  })
  assert.equal(result.status, 0, 'CLI failed: ' + args[0])
  return result.stdout.trim()
}

export async function mutate(request, origin, path, method, data, status, extraHeaders = {}) {
  const csrf = await request.get('/api/v1/auth/csrf')
  assert.equal(csrf.status(), 200)
  const response = await request.fetch('/api/v1' + path, { method, data, headers: {
    Origin: origin, 'X-CSRF-Token': (await csrf.json()).csrf_token, ...extraHeaders,
  } })
  assert.equal(response.status(), status, method + ' ' + path)
  return status === 204 ? undefined : response.json()
}

export async function liveIdentity({ browser, origin }) {
  assert.equal(process.env.DORMEOW_FRONTEND_BACKEND, 'http://127.0.0.1:8010',
    'Live test target must be the dedicated local Compose stack on 8010')
  const suffix = randomBytes(4).toString('hex')
  const password = randomBytes(12).toString('hex')
  const newPassword = randomBytes(12).toString('hex')
  const adminPassword = process.env.DORMEOW_PR10_TEST_ADMIN_PASSWORD
  assert.ok(adminPassword, 'Set a test administrator password in DORMEOW_PR10_TEST_ADMIN_PASSWORD')
  const pending = cli(['list-pending', '--admin', operator], [adminPassword])
  assert.equal(typeof pending, 'string')
  const context = await browser.newContext({ baseURL: origin, viewport: { width: 390, height: 844 } })
  const page = await context.newPage()
  const username = 'pr10_' + suffix
  const displayName = 'Участник ' + suffix
  const screenshotDir = process.env.DORMEOW_PR10_SCREENSHOTS

  async function screenshot(name) {
    if (screenshotDir) await page.screenshot({ path: join(screenshotDir, name + '.png'), fullPage: true })
  }

  async function registerFromBrowser() {
    await page.goto('/register')
    await page.getByLabel('Логин', { exact: true }).fill(username)
    await page.getByLabel('Пароль', { exact: true }).fill(password)
    await page.getByLabel('Подтверждение пароля').fill(password)
    await page.getByRole('button', { name: 'Зарегистрироваться' }).click()
    await page.getByText('Аккаунт создан — войдите').waitFor()
    assert.equal((await context.request.get('/api/v1/auth/me')).status(), 401)
  }

  async function loginFromBrowser(secret) {
    await page.getByLabel('Логин', { exact: true }).fill(username)
    await page.getByLabel('Пароль', { exact: true }).fill(secret)
    await page.getByLabel('Пароль', { exact: true }).press('Enter')
  }

  try {
    await registerFromBrowser()
    await screenshot('login-390')
    await loginFromBrowser('InvalidFixturePassword')
    await page.getByRole('alert').getByText('Неверный логин или пароль').waitFor()
    await loginFromBrowser(password)
    await page.getByRole('heading', { name: 'Ожидание одобрения' }).waitFor()
    await screenshot('pending-390')
    const me = await (await context.request.get('/api/v1/auth/me')).json()
    assert.equal(me.status, 'PENDING')
    assert.equal((await context.request.get('/api/v1/users')).status(), 403)
    assert.equal((await context.request.get('/api/v1/finance/pairs')).status(), 403)
    assert.equal(cli(['approve', '--admin', operator, me.id], [adminPassword]), 'Account approved.')
    await page.getByRole('button', { name: 'Проверить статус' }).click()
    await page.getByRole('heading', { name: 'Настройка профиля' }).waitFor()
    await screenshot('profile-setup-390')
    await page.getByLabel('Имя', { exact: true }).fill(displayName)
    await page.getByLabel('Телефон').fill(testPhone)
    await page.getByLabel('Банк').fill(testBank)
    await page.getByLabel('Корпус').fill('0512')
    await page.getByLabel('Квартира').fill('2А')
    await page.getByRole('radio', { name: 'Аватар 2' }).check()
    await page.getByRole('button', { name: 'Сохранить' }).click()
    await page.getByRole('heading', { name: 'Главная' }).waitFor()
    const saved = (await (await context.request.get('/api/v1/auth/me')).json()).profile
    assert.deepEqual([saved.building, saved.apartment, saved.avatar_key], ['0512', '2А', 'cat_02'])

    const neighbors = []
    for (let number = 1; number <= 4; number++) {
      const neighborContext = await browser.newContext({ baseURL: origin })
      const login = username + '_' + number
      try {
        const { id } = await mutate(neighborContext.request, origin, '/auth/register', 'POST', {
          login, password, password_confirmation: password,
        }, 201)
        cli(['approve', '--admin', operator, id], [adminPassword])
        await mutate(neighborContext.request, origin, '/auth/login', 'POST', { login, password }, 200)
        const display_name = displayName + ' ' + number
        const profile = await mutate(neighborContext.request, origin, '/profiles/me', 'PUT', {
          display_name, phone: testPhone, bank_name: testBank,
        }, 200)
        assert.equal(profile.phone, saved.phone)
        neighbors.push({ id, display_name })
      } finally {
        await neighborContext.close()
      }
    }
    const quote = 'Тестовая цитата ' + suffix
    await mutate(context.request, origin, '/quotes', 'POST', { author_id: neighbors[0].id, text: quote }, 201)
    for (const [index, user] of [{ id: me.id, display_name: displayName }, ...neighbors].entries()) {
      await page.goto('/people')
      await page.getByRole('searchbox').fill(displayName)
      const link = page.getByRole('link', { name: user.display_name, exact: true })
      await link.waitFor()
      assert.equal(await link.getAttribute('href'), '/people/' + user.id)
      if (index === 0) await screenshot('people-390')
      await link.click()
      await page.getByRole('heading', { name: user.display_name, exact: true }).waitFor()
      if (index === 1) {
        await page.getByText(quote).waitFor()
      } else {
        await page.getByText('Цитат пока нет').waitFor()
      }
    }
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/people/' + neighbors[0].id)
    await page.getByText(quote).waitFor()
    await screenshot('person-1440')
    await page.goto('/settings/profile')
    await page.getByLabel('Корпус').clear()
    await page.getByRole('button', { name: 'Сохранить' }).click()
    await page.getByText('Профиль сохранён').waitFor()
    const edited = (await (await context.request.get('/api/v1/auth/me')).json()).profile
    assert.deepEqual([edited.building, edited.apartment, edited.avatar_key], [null, '2А', 'cat_02'])

    const secondDevice = await browser.newContext({ baseURL: origin })
    try {
      await mutate(secondDevice.request, origin, '/auth/login', 'POST', { login: username, password }, 200)
      await page.goto('/settings/password')
      await page.getByLabel('Текущий пароль').fill(password)
      await page.getByLabel('Новый пароль').fill(newPassword)
      await page.getByLabel('Подтверждение пароля').fill(newPassword)
      await page.getByRole('button', { name: 'Сохранить' }).click()
      await page.getByText('Пароль изменён — войдите').waitFor()
      assert.equal((await secondDevice.request.get('/api/v1/auth/me')).status(), 401)
      assert.equal((await context.request.get('/api/v1/users/' + neighbors[0].id)).status(), 401)
    } finally {
      await secondDevice.close()
    }

    await loginFromBrowser(newPassword)
    await page.getByRole('heading', { name: 'Главная' }).waitFor()
    await page.goto('/settings')
    await page.getByRole('button', { name: 'Выйти' }).click()
    await page.getByRole('heading', { name: 'Вход' }).waitFor()
    assert.equal((await context.request.get('/api/v1/auth/me')).status(), 401)
    console.log('Compose identity: registration, CLI approval, five UUIDs, shared test phone, profile replacement, quote filtering, session revocation and logout passed')
  } finally {
    await context.close()
  }
}
