import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import { chromium } from 'playwright-core'
import { cli, mutate } from './live-identity.mjs'

const origin = 'http://127.0.0.1:8013'
const project = 'dormeow-test-pr13'
const operator = 'pr13_operator'
const admin = process.env.DORMEOW_PR13_TEST_ADMIN_PASSWORD
assert.ok(admin, 'Set the dedicated test operator password')
cli(['list-pending', '--admin', operator], [admin], project)
const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH })

try {
  const guests = []
  for (const index of [1, 2]) {
    const context = await browser.newContext({ baseURL: origin })
    const page = await context.newPage()
    const login = 'release_' + randomBytes(5).toString('hex')
    const password = randomBytes(12).toString('hex')
    await page.goto('/register')
    await page.getByLabel('Логин', { exact: true }).fill(login)
    await page.getByLabel('Пароль', { exact: true }).fill(password)
    await page.getByLabel('Подтверждение пароля').fill(password)
    const registered = page.waitForResponse(response => response.url().endsWith('/auth/register') && response.status() === 201)
    await page.getByRole('button', { name: 'Зарегистрироваться' }).click()
    const { id } = await (await registered).json()
    await page.getByText('Аккаунт создан — войдите').waitFor()
    await page.getByLabel('Логин', { exact: true }).fill(login)
    await page.getByLabel('Пароль', { exact: true }).fill(password)
    await page.getByRole('button', { name: 'Войти' }).click()
    await page.getByRole('heading', { name: 'Ожидание одобрения' }).waitFor()
    cli(['approve', '--admin', operator, id], [admin], project)
    await page.getByRole('button', { name: 'Проверить статус' }).click()
    const name = 'Проверка релиза ' + index
    await page.getByLabel('Имя', { exact: true }).fill(name)
    await page.getByLabel('Телефон').fill('+70000000001')
    await page.getByLabel('Банк').fill('Синтетический банк')
    await page.getByRole('button', { name: 'Сохранить' }).click()
    await page.getByRole('heading', { name: 'Главная' }).waitFor()
    guests.push({ id, context, page, name })
  }

  const [first, second] = guests
  await first.page.goto('/people')
  await first.page.getByText(second.name).waitFor()
  await first.page.goto('/quotes')
  await first.page.getByRole('heading', { name: 'Цитаты' }).waitFor()
  await second.page.goto('/finance')
  await second.page.getByText('Обновления подключены').waitFor()
  const debt = await mutate(first.context.request, origin, '/finance/debts', 'POST',
    { counterparty_id: second.id, direction: 'OWED_TO_ME', amount: 1 }, 201,
    { 'Idempotency-Key': randomUUID() })
  const pair = second.page.getByRole('link', { name: new RegExp(first.name) })
  await pair.waitFor()
  assert.equal(await pair.getAttribute('href'), '/finance/' + debt.pair_id)
  assert.equal((await first.context.request.get('/metrics')).status(), 404)
  assert.deepEqual(await (await first.context.request.get('/health')).json(), { status: 'ok' })
  console.log('Nginx same-origin SPA, registration, sign-in, profiles, /people, /quotes, /finance and live WebSocket update passed')
} finally {
  await browser.close()
}
