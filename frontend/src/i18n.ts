import { createInstance } from 'i18next'
import { initReactI18next } from 'react-i18next'

const ru = {
  home: 'Главная', people: 'Люди', finance: 'Долги', quotes: 'Цитаты',
  settings: 'Настройки', login: 'Вход', register: 'Регистрация',
  pending: 'Ожидание одобрения', setup: 'Настройка профиля', person: 'Профиль пользователя',
  pair: 'Расчёты по паре', newDebt: 'Создать долг', newQuote: 'Добавить цитату',
  navigation: 'Основная навигация', skip: 'К содержимому',
  language: 'Switch to English', theme: 'Тёмная тема',
  daily: 'Цитата дня', balances: 'Мои долги', openQuotes: 'Открыть цитатник',
  openFinance: 'Перейти к долгам', unavailable: 'Экран в разработке',
  quickActions: 'Быстрые действия',
  notFound: 'Страница не найдена', close: 'Закрыть', cancel: 'Отмена',
  reset: 'Сбросить настройки', confirmReset: 'Сбросить язык и тему?',
  resetSuccess: 'Настройки сброшены', loading: 'Загрузка',
}

const en: Record<keyof typeof ru, string> = {
  home: 'Home', people: 'People', finance: 'Debts', quotes: 'Quotes',
  settings: 'Settings', login: 'Sign in', register: 'Register',
  pending: 'Awaiting approval', setup: 'Profile setup', person: 'User profile',
  pair: 'Pair balance', newDebt: 'Create debt', newQuote: 'Add quote',
  navigation: 'Main navigation', skip: 'Skip to content',
  language: 'Переключить на русский', theme: 'Dark theme',
  daily: 'Quote of the day', balances: 'My debts', openQuotes: 'Open quotes',
  openFinance: 'Open debts', unavailable: 'This screen is under development',
  quickActions: 'Quick actions',
  notFound: 'Page not found', close: 'Close', cancel: 'Cancel',
  reset: 'Reset preferences', confirmReset: 'Reset language and theme?',
  resetSuccess: 'Preferences reset', loading: 'Loading',
}

export type Message = keyof typeof ru

export function readPreference(key: string) {
  try { return localStorage.getItem('dormeow.' + key) } catch { return null }
}

export function savePreference(key: string, value: string) {
  try { localStorage.setItem('dormeow.' + key, value) } catch { /* Preferences remain usable in memory. */ }
}

export function createI18n(language = readPreference('language') === 'en' ? 'en' : 'ru') {
  const instance = createInstance()
  void instance.use(initReactI18next).init({
    lng: language, fallbackLng: 'ru', supportedLngs: ['ru', 'en'],
    resources: { ru: { translation: ru }, en: { translation: en } },
    interpolation: { escapeValue: false }, initAsync: false,
  })
  return instance
}
