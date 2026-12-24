import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import App from './App'

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('Krikbuzz Live App', () => {
  it('renders loading state and brand header', () => {
    vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
    vi.stubGlobal(
      'WebSocket',
      class {
        onopen: (() => void) | null = null
        onclose: (() => void) | null = null
        onerror: (() => void) | null = null
        onmessage: ((event: MessageEvent<string>) => void) | null = null
        close() {}
      },
    )

    render(<App />)

    expect(screen.getByLabelText('Krikbuzz Live home')).toBeInTheDocument()
    expect(screen.getByText(/Loading live match centre/i)).toBeInTheDocument()
  })

  it('renders live scoreboard and tabs when match data loads', async () => {
    const matchPayload = {
      id: 'demo',
      title: 'India vs Australia · T20 Live Demo',
      team_a: 'India',
      team_b: 'Australia',
      team_a_short: 'IND',
      team_b_short: 'AUS',
      format: 'T20',
      max_overs: 5,
      status: 'live',
      current_innings: 1,
      current_over: 1,
      target_runs: null,
      winner: null,
      last_seq: 1,
      innings_scores: [
        {
          innings: 1,
          batting_team: 'India',
          bowling_team: 'Australia',
          runs: 6,
          wickets: 0,
          legal_balls: 1,
          overs: '0.1',
          run_rate: 36.0,
          extras: 0,
          completed: false,
          batters: [],
          bowlers: [],
        },
      ],
      innings_summaries: [],
    }

    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/leaderboard')) {
          return Promise.resolve({
            ok: true,
            json: () => Promise.resolve({ match_id: 'demo', leaderboard: [] }),
          })
        }
        if (url.includes('/chat')) {
          return Promise.resolve({ ok: true, json: () => Promise.resolve([]) })
        }
        return Promise.resolve({ ok: true, json: () => Promise.resolve(matchPayload) })
      }),
    )
    vi.stubGlobal(
      'WebSocket',
      class {
        onopen: (() => void) | null = null
        onclose: (() => void) | null = null
        onerror: (() => void) | null = null
        onmessage: ((event: MessageEvent<string>) => void) | null = null
        close() {}
      },
    )

    render(<App />)

    expect(await screen.findByText('India vs Australia · T20 Live Demo')).toBeInTheDocument()
    expect(screen.getByText('6/0')).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Live Feed' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Predict' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Ask Match' })).toBeInTheDocument()
  })
})
