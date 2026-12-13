import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'
import { resetCsrfToken } from '../shared/api/client'

afterEach(() => {
  cleanup()
  resetCsrfToken()
})

// jsdom does not implement the modal API. Browser smoke covers native focus and Escape.
if (!HTMLDialogElement.prototype.showModal) {
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
}
