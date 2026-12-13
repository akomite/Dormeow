import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { join } from 'node:path'
import { cli, mutate } from './live-identity.mjs'

export async function liveQuotes({ browser, origin }) {
  assert.equal(process.env.DORMEOW_FRONTEND_BACKEND, 'http://127.0.0.1:8012')
  const admin = process.env.DORMEOW_PR12_TEST_ADMIN_PASSWORD
  assert.ok(admin, 'Set the test operator password for the dedicated PR-12 stack')
  const project = 'dormeow-pr12'
  const operator = 'pr12_operator'
  const surname = randomBytes(4).toString('hex')
  const password = randomBytes(12).toString('hex')
  const contexts = []
  const shots = process.env.DORMEOW_PR12_SCREENSHOTS
  const screenshot = (page, file) => shots ? page.screenshot({ path: join(shots, file + '.png'), fullPage: true }) : undefined

  async function account(index) {
    const context = await browser.newContext({ baseURL: origin, viewport: { width: 390, height: 844 } })
    contexts.push(context)
    const login = index === 3 ? operator : 'pr12_' + surname + '_' + index
    const displayName = 'Тестовый автор ' + index
    if (index !== 3) {
      const { id } = await mutate(context.request, origin, '/auth/register', 'POST', {
        login, password, password_confirmation: password,
      }, 201)
      cli(['approve', '--admin', operator, id], [admin], project)
    }
    await mutate(context.request, origin, '/auth/login', 'POST', { login, password: index === 3 ? admin : password }, 200)
    const { id } = await mutate(context.request, origin, '/profiles/me', 'PUT', {
      display_name: displayName, bank_name: 'Тестовый банк', phone: '+70000000001',
    }, 200)
    return { context, id, displayName, page: await context.newPage() }
  }

  async function readDaily(actor) {
    return (await (await actor.context.request.get('/api/v1/quotes/daily')).json()).quote
  }

  async function create(actor, author, text) {
    await actor.page.goto('/quotes/new')
    const field = actor.page.getByRole('textbox', { name: 'Текст цитаты' })
    assert.equal(await field.getAttribute('placeholder'), null)
    assert.equal(await field.inputValue(), '')
    await actor.page.getByRole('combobox', { name: 'Автор' }).selectOption(author.id)
    await field.fill(text)
    await actor.page.getByRole('button', { name: 'Добавить цитату' }).click()
    await actor.page.getByText('Цитата добавлена').waitFor()
    return readDaily(actor)
  }

  const card = (actor, text) => actor.page.getByRole('listitem').filter({ hasText: text })
  const faults = []
  try {
    const creator = await account(1)
    const author = await account(2)
    const stranger = await account(3)
    for (const actor of [creator, author, stranger]) actor.page.on('pageerror', error => faults.push(error.message))
    const ownText = 'Исходная синтетическая цитата ' + surname
    const sharedText = 'Синтетическая цитата другого автора ' + surname
    const own = await create(creator, creator, ownText)
    assert.equal(own.text, ownText)
    assert.equal(own.author_id, creator.id)
    assert.deepEqual([own.can_edit, own.can_delete], [true, true])
    const shared = await create(creator, author, sharedText)
    assert.equal(shared.text, sharedText)
    assert.equal(shared.author_id, author.id)
    assert.equal(shared.creator_id, creator.id)
    assert.deepEqual([shared.can_edit, shared.can_delete], [true, true])

    await creator.page.goto('/')
    await creator.page.getByText(sharedText).waitFor()
    await screenshot(creator.page, 'daily-390')
    await creator.page.goto('/quotes')
    await card(creator, sharedText).getByRole('link', { name: 'Редактировать цитату' }).click()
    const editedText = sharedText + ' (версия 2)'
    await creator.page.getByRole('textbox', { name: 'Текст цитаты' }).fill(editedText)
    assert.equal(await creator.page.getByRole('combobox').count(), 0)
    await creator.page.getByRole('button', { name: 'Сохранить' }).click()
    await creator.page.getByText('Цитата сохранена').waitFor()
    const edited = await readDaily(creator)
    assert.deepEqual([edited.id, edited.author_id, edited.created_at], [shared.id, shared.author_id, shared.created_at])
    assert.equal(edited.text, editedText)
    assert.ok(edited.updated_at)

    await stranger.page.goto('/quotes')
    await card(stranger, editedText).waitFor()
    assert.equal(await card(stranger, editedText).getByRole('button').count(), 0)
    assert.equal(await card(stranger, editedText).getByRole('link').count(), 0)
    await stranger.page.goto('/quotes/' + shared.id + '/edit')
    await stranger.page.getByText('Доступ ограничен').waitFor()

    await creator.page.goto('/people/' + author.id)
    await creator.page.getByText(editedText).waitFor()
    assert.equal(await creator.page.getByText(ownText).count(), 0)

    await author.page.goto('/quotes')
    const trigger = card(author, editedText).getByRole('button', { name: 'Удалить цитату' })
    await trigger.waitFor()
    assert.equal(await card(author, editedText).getByRole('link').count(), 0)
    await screenshot(author.page, 'archive-390')
    await trigger.focus()
    await author.page.keyboard.press('Enter')
    const dialog = author.page.getByRole('dialog', { name: 'Удалить эту цитату?' })
    await dialog.waitFor()
    await screenshot(author.page, 'delete-confirmation-390')
    assert.equal(await dialog.getByRole('button', { name: 'Отмена' }).evaluate(node => node === document.activeElement), true)
    await author.page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(await trigger.evaluate(node => node === document.activeElement), true)
    assert.equal((await readDaily(author)).id, shared.id)
    await trigger.click()
    await dialog.getByRole('button', { name: 'Удалить цитату' }).click()
    await author.page.getByText('Цитата удалена').waitFor()
    assert.equal((await readDaily(author)).id, own.id)
    assert.equal((await author.context.request.get('/api/v1/quotes/' + shared.id)).status(), 404)
    assert.equal(await author.page.getByText(editedText).count(), 0)

    await creator.page.goto('/quotes')
    await card(creator, ownText).getByRole('button', { name: 'Удалить цитату' }).click()
    await creator.page.getByRole('dialog').getByRole('button', { name: 'Удалить цитату' }).click()
    await creator.page.getByText('Цитат пока нет').waitFor()
    assert.equal(await readDaily(creator), null)
    assert.deepEqual(faults, [])
    console.log('Compose quotes: three users, archive/daily, create, edit, author filter, role permissions, Escape/focus and two deletes passed')
  } finally {
    await Promise.all(contexts.map(context => context.close()))
  }
}
