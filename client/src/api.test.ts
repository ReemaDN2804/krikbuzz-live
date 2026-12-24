import { afterEach, describe, expect, it, vi } from 'vitest'

import { api, getWebSocketUrl } from './api'

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

describe('backend URL configuration', () => {
  it('uses the configured backend origin for API requests', async () => {
    vi.stubEnv('VITE_API_BASE_URL', 'https://api.example.com/')
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ matches: [] }),
      })),
    )

    await api.listMatches()

    expect(fetch).toHaveBeenCalledWith(
      'https://api.example.com/api/matches',
      expect.objectContaining({ headers: expect.any(Headers) }),
    )
  })

  it('uses the configured backend origin and secure protocol for WebSockets', () => {
    vi.stubEnv('VITE_API_BASE_URL', 'https://api.example.com/')

    expect(getWebSocketUrl('demo match', 12)).toBe(
      'wss://api.example.com/ws?matchId=demo+match&since=12',
    )
  })
})
