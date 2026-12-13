import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import { join } from 'node:path'
import { cli, mutate } from './live-identity.mjs'

const project = 'dormeow-pr11'
const operator = 'pr11_operator'
const testPhone = '+70000000001'

export async function liveFinance({ browser, origin }) {
  assert.equal(process.env.DORMEOW_FRONTEND_BACKEND, 'http://127.0.0.1:8011')
  const adminPassword = process.env.DORMEOW_PR11_TEST_ADMIN_PASSWORD
  assert.ok(adminPassword, 'Set the password for the isolated PR-11 test operator')
  cli(['list-pending', '--admin', operator], [adminPassword], project)
  const batch = randomBytes(4).toString('hex')
  const secret = randomBytes(12).toString('hex')
  const contexts = []
  const screenshotDir = process.env.DORMEOW_PR11_SCREENSHOTS

  async function account(index) {
    const context = await browser.newContext({ baseURL: origin, viewport: { width: 390, height: 844 } })
    contexts.push(context)
    const login = 'pr11_' + batch + '_' + index
    const { id } = await mutate(context.request, origin, '/auth/register', 'POST', {
      login, password: secret, password_confirmation: secret,
    }, 201)
    cli(['approve', '--admin', operator, id], [adminPassword], project)
    await mutate(context.request, origin, '/auth/login', 'POST', { login, password: secret }, 200)
    const displayName = 'Тестовый ' + index + ' ' + batch
    await mutate(context.request, origin, '/profiles/me', 'PUT', {
      display_name: displayName, phone: testPhone, bank_name: 'Тестовый банк',
    }, 200)
    return { id, displayName, context }
  }

  async function screenshot(page, name) {
    if (screenshotDir) await page.screenshot({ path: join(screenshotDir, name + '.png'), fullPage: true })
  }

  try {
    const me = await account(0)
    const first = await account(1)
    const page = await me.context.newPage()
    const peer = await first.context.newPage()
    const faults = []
    page.on('pageerror', error => faults.push(error.message))
    peer.on('pageerror', error => faults.push(error.message))

    await page.goto('/finance')
    await peer.goto('/finance')
    await page.getByText('Обновления подключены').waitFor()
    await peer.getByText('Обновления подключены').waitFor()
    await page.getByText('Задолженностей пока нет').waitFor()
    await peer.getByText('Задолженностей пока нет').waitFor()
    await screenshot(page, 'finance-empty-390')

    await page.goto('/finance/new?counterpartyId=' + first.id)
    await page.getByLabel('Сумма, ₽').fill('100000')
    await page.getByLabel('Причина (необязательно)').fill('Синтетический долг')
    const sent = []
    await page.route('**/api/v1/finance/debts', async route => {
      const request = route.request()
      sent.push([request.headers()['idempotency-key'], request.postData()])
      if (sent.length !== 1) return route.continue()
      const committed = await route.fetch()
      assert.equal(committed.status(), 201)
      await peer.getByRole('link', { name: new RegExp(me.displayName) }).waitFor()
      await route.abort('timedout')
    })
    await page.getByRole('button', { name: 'Создать долг' }).click()
    await page.getByText(/Результат операции неизвестен/).waitFor()
    await page.getByRole('button', { name: 'Повторить исходную операцию' }).click()
    await page.getByText('Долг создан').waitFor()
    assert.equal(sent.length, 2)
    assert.deepEqual(sent[0], sent[1])
    const pairId = new URL(page.url()).pathname.split('/').at(-1)
    const peerLink = peer.getByRole('link', { name: new RegExp(me.displayName) })
    assert.equal(await peerLink.getAttribute('href'), '/finance/' + pairId)
    await peerLink.click()
    await peer.getByText('Синтетический долг').waitFor()
    assert.equal(await peer.getByRole('button', { name: 'Отменить операцию' }).count(), 0)

    const snapshot = await (await me.context.request.get('/api/v1/finance/pairs/' + pairId)).json()
    assert.equal(snapshot.balance, '-100000')
    const createMore = (userId, direction, amount) => mutate(me.context.request, origin, '/finance/debts', 'POST',
      { counterparty_id: userId, direction, amount }, 201, { 'Idempotency-Key': randomUUID() })

    await page.getByRole('link', { name: 'Погасить полностью' }).click()
    await page.getByRole('button', { name: 'Подтвердить погашение' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.waitFor()
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(await page.locator(':focus').textContent(), 'Подтвердить погашение')
    await page.getByRole('button', { name: 'Подтвердить погашение' }).click()
    await dialog.waitFor()
    await screenshot(page, 'finance-settlement-390')
    await dialog.getByRole('button', { name: 'Погасить полностью' }).click()
    await page.getByText('Долг погашен').waitFor()
    await peer.getByText('Нет задолженности').waitFor()
    await peer.getByRole('button', { name: 'Отменить операцию' }).click()
    await peer.getByRole('dialog').getByRole('button', { name: 'Отменить операцию' }).click()
    await peer.getByText('Операция отменена').waitFor()
    await page.getByText('Погашение', { exact: true }).waitFor({ state: 'hidden' })

    await page.getByRole('button', { name: 'Отменить операцию' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Отменить операцию' }).click()
    await page.getByText('Операций пока нет').waitFor()
    await peer.getByText('Операций пока нет').waitFor()
    assert.equal(await page.getByRole('button', { name: 'Погасить полностью' }).isDisabled(), true)

    const ids = [pairId]
    for (let index = 2; index <= 4; index++) {
      const other = await account(index)
      const receipt = await createMore(other.id, index === 3 ? 'I_OWE' : 'OWED_TO_ME', index === 2 ? 1 : 100000)
      ids.push(receipt.pair_id)
    }
    assert.equal(new Set(ids).size, 4)
    await page.goto('/finance')
    await page.getByText('Мне должны').first().waitFor()
    for (const id of ids) await page.locator(`a[href="/finance/${id}"]`).waitFor()
    for (const width of [320, 390, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 900 })
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width)
      if (width === 390 || width === 1440) await screenshot(page, 'finance-list-' + width)
    }
    await page.getByRole('button', { name: 'Switch to English' }).click()
    await page.getByRole('button', { name: 'Dark theme' }).click()
    await page.getByRole('heading', { name: 'Debts' }).waitFor()
    assert.equal(await page.locator('html').getAttribute('data-theme'), 'dark')
    await screenshot(page, 'finance-dark-1440')

    const revoked = peer.waitForURL('**/login')
    await mutate(first.context.request, origin, '/auth/change-password', 'POST', {
      old_password: secret, new_password: randomBytes(12).toString('hex'), password_confirmation: '',
    }, 422)
    const changed = randomBytes(12).toString('hex')
    await mutate(first.context.request, origin, '/auth/change-password', 'POST', {
      old_password: secret, new_password: changed, password_confirmation: changed,
    }, 204)
    await revoked
    await peer.getByRole('heading', { name: 'Вход' }).waitFor()
    assert.deepEqual(faults, [])
    console.log('Compose finance: 4 real pairs, two tabs, WS before HTTP, idempotent replay, settlement, cancellation, session revocation and responsive themes passed')
  } finally {
    await Promise.all(contexts.map(context => context.close()))
  }
}
