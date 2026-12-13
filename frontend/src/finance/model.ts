import type { components } from '../shared/api/schema'
import type { FinanceInput } from '../shared/api/client'

export type Pair = components['schemas']['Pair']
export type Operation = components['schemas']['Operation']
export type Receipt = components['schemas']['MutationReceipt']
export type Intent = { key: string; input: FinanceInput; busy: boolean; uncertain: boolean }

export function debtAmount(value: string) {
  if (!/^\d{1,6}$/.test(value)) return undefined
  const amount = Number(value)
  return amount >= 1 && amount <= 100000 ? amount : undefined
}

export function rubles(value: string, locale: string, absolute = false) {
  const amount = BigInt(value)
  return new Intl.NumberFormat(locale, {
    style: 'currency', currency: 'RUB', maximumFractionDigits: 0, minimumFractionDigits: 0,
    signDisplay: absolute ? 'never' : 'exceptZero',
  }).format(absolute && amount < 0n ? -amount : amount)
}

export function direction(value: string) {
  const amount = BigInt(value)
  return amount > 0n ? 'owedToMe' : amount < 0n ? 'iOwe' : 'noBalance'
}

export const isUuid = (value: string) => /^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i.test(value)

export function updateMessage(raw: unknown) {
  if (typeof raw !== 'string') return null
  try {
    const value: unknown = JSON.parse(raw)
    if (!value || typeof value !== 'object' || !('type' in value) || value.type !== 'finance.updated' ||
      !('pair_id' in value) || typeof value.pair_id !== 'string' || !isUuid(value.pair_id) ||
      !('version' in value) || typeof value.version !== 'string' || !/^[1-9]\d{0,18}$/.test(value.version) ||
      BigInt(value.version) > 9223372036854775807n) return null
    return { pairId: value.pair_id.toLowerCase(), version: value.version }
  } catch {
    return null
  }
}

export class StaleSnapshot extends Error {}

export class Versions {
  private highest = new Map<string, bigint>()

  advance(id: string, version: string) {
    const number = BigInt(version)
    if (number <= (this.highest.get(id) ?? -1n)) return false
    this.highest.set(id, number)
    return true
  }

  accepts(pair: Pair) {
    return BigInt(pair.version) >= (this.highest.get(pair.id) ?? -1n)
  }

  read(pairs: Pair[], signal: AbortSignal) {
    signal.throwIfAborted()
    if (pairs.some(pair => !this.accepts(pair))) throw new StaleSnapshot()
    for (const pair of pairs) this.advance(pair.id, pair.version)
  }
}
