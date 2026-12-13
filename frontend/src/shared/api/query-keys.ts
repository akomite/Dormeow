export const queryKeys = {
  me: ['auth', 'me'],
  users: ['users', 'list'],
  user: (userId: string) => ['users', 'detail', userId] as const,
  pairs: (cursor: string | null = null) => ['finance', 'pairs', cursor] as const,
  pair: (pairId: string) => ['finance', 'pair', pairId] as const,
  operations: (pairId: string, version: string, cursor: string | null = null) =>
    ['finance', 'operations', pairId, version, cursor] as const,
  counterparty: (userId: string) => ['finance', 'counterparty', userId] as const,
  quotes: (authorId?: string | null, cursor: string | null = null) => ['quotes', 'list', authorId ?? null, cursor] as const,
  quote: (quoteId: string) => ['quotes', 'detail', quoteId] as const,
  daily: ['quotes', 'daily'],
  avatars: ['avatars'],
} as const
