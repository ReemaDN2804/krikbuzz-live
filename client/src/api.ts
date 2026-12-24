import type {
  BallRecord,
  Bucket,
  ChatMessageRecord,
  LeaderboardEntry,
  MatchSummary,
  PredictionRecord,
  UserPublic,
} from './types'

export function getApiBaseUrl(): string {
  return (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')
}

export function getWebSocketUrl(matchId: string, since: number): string {
  const url = new URL(getApiBaseUrl() || window.location.origin)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.pathname = '/ws'
  url.search = new URLSearchParams({ matchId, since: String(since) }).toString()
  return url.toString()
}

async function request<T>(path: string, options: RequestInit = {}, token?: string | null): Promise<T> {
  const headers = new Headers(options.headers)
  if (!headers.has('Content-Type') && options.body) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const response = await fetch(`${getApiBaseUrl()}${path}`, { ...options, headers })
  if (!response.ok) {
    let detail = `Request failed (${response.status})`
    try {
      const data = (await response.json()) as { detail?: string }
      if (data.detail) detail = data.detail
    } catch {
      // keep default detail
    }
    const err = new Error(detail) as Error & { status?: number }
    err.status = response.status
    throw err
  }
  return (await response.json()) as T
}

export const api = {
  signup: (email: string, password: string, name: string) =>
    request<{ token: string; user: UserPublic }>('/api/auth/signup', {
      method: 'POST',
      body: JSON.stringify({ email, password, name }),
    }),
  login: (email: string, password: string) =>
    request<{ token: string; user: UserPublic }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  me: (token: string) => request<UserPublic>('/api/auth/me', {}, token),
  listMatches: () => request<{ matches: MatchSummary[] }>('/api/matches'),
  getMatch: (matchId: string) => request<MatchSummary>(`/api/matches/${matchId}`),
  getBalls: (matchId: string, since = 0) =>
    request<{ balls: BallRecord[] }>(`/api/matches/${matchId}/balls?since=${since}`),
  submitPrediction: (
    matchId: string,
    innings: number,
    over: number,
    bucket: Bucket,
    token: string,
  ) =>
    request<PredictionRecord>(
      `/api/matches/${matchId}/predictions`,
      {
        method: 'POST',
        body: JSON.stringify({ innings, over, bucket }),
      },
      token,
    ),
  myPredictions: (matchId: string, token: string) =>
    request<PredictionRecord[]>(`/api/matches/${matchId}/predictions/me`, {}, token),
  getLeaderboard: (matchId: string) =>
    request<{ match_id: string; leaderboard: LeaderboardEntry[] }>(`/api/matches/${matchId}/leaderboard`),
  listChat: (matchId: string) => request<ChatMessageRecord[]>(`/api/matches/${matchId}/chat`),
  postChat: (matchId: string, text: string, token: string) =>
    request<ChatMessageRecord>(
      `/api/matches/${matchId}/chat`,
      { method: 'POST', body: JSON.stringify({ text }) },
      token,
    ),
  askMatch: (matchId: string, question: string) =>
    request<{ answer: string }>(`/api/matches/${matchId}/ask`, {
      method: 'POST',
      body: JSON.stringify({ question }),
    }),
  simulate: (matchId: string, action: 'step' | 'start' | 'stop' | 'reset', token: string) =>
    request<{ status: string }>(
      `/api/matches/${matchId}/simulate`,
      { method: 'POST', body: JSON.stringify({ action }) },
      token,
    ),
}
