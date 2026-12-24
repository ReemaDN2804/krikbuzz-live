import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { api } from './api'
import type {
  BallRecord,
  Bucket,
  ChatMessageRecord,
  LeaderboardEntry,
  MatchSummary,
  PredictionRecord,
  UserPublic,
} from './types'

type TabId = 'commentary' | 'scorecard' | 'predict' | 'chat' | 'ask'
type SocketState = 'connecting' | 'connected' | 'reconnecting' | 'offline'

const TOKEN_KEY = 'krikbuzz_token'
const CACHE_MATCH_KEY = 'krikbuzz_cached_match_demo'
const CACHE_BALLS_KEY = 'krikbuzz_cached_balls_demo'

function formatBallBadge(ball: BallRecord): string {
  if (ball.is_wicket) return 'W'
  if (ball.extra_type === 'wide') return `${ball.total_runs}wd`
  if (ball.extra_type === 'noball') return `${ball.total_runs}nb`
  return String(ball.total_runs)
}

export default function App() {
  const [matchId] = useState('demo')
  const [match, setMatch] = useState<MatchSummary | null>(() => {
    try {
      const raw = localStorage.getItem(CACHE_MATCH_KEY)
      return raw ? (JSON.parse(raw) as MatchSummary) : null
    } catch {
      return null
    }
  })
  const [balls, setBalls] = useState<BallRecord[]>(() => {
    try {
      const raw = localStorage.getItem(CACHE_BALLS_KEY)
      return raw ? (JSON.parse(raw) as BallRecord[]) : []
    } catch {
      return []
    }
  })
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [socketState, setSocketState] = useState<SocketState>('connecting')
  const [activeTab, setActiveTab] = useState<TabId>('commentary')

  // Auth state
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY))
  const [user, setUser] = useState<UserPublic | null>(null)
  const [authOpen, setAuthOpen] = useState(false)
  const [authMode, setAuthMode] = useState<'login' | 'signup'>('login')
  const [authEmail, setAuthEmail] = useState('')
  const [authPassword, setAuthPassword] = useState('')
  const [authName, setAuthName] = useState('')
  const [authError, setAuthError] = useState<string | null>(null)
  const [authBusy, setAuthBusy] = useState(false)

  // Predictions & Leaderboard
  const [predictions, setPredictions] = useState<PredictionRecord[]>([])
  const [leaderboard, setLeaderboard] = useState<LeaderboardEntry[]>([])
  const [predStatus, setPredStatus] = useState<string | null>(null)
  const [predBusy, setPredBusy] = useState(false)

  // Chat
  const [chatMessages, setChatMessages] = useState<ChatMessageRecord[]>([])
  const [chatInput, setChatInput] = useState('')
  const [chatError, setChatError] = useState<string | null>(null)
  const [chatBusy, setChatBusy] = useState(false)

  // Ask the match + Voice
  const [askInput, setAskInput] = useState('')
  const [askAnswer, setAskAnswer] = useState<string | null>(null)
  const [askError, setAskError] = useState<string | null>(null)
  const [askBusy, setAskBusy] = useState(false)
  const [listening, setListening] = useState(false)

  // Wicket push notifications
  const [wicketAlerts, setWicketAlerts] = useState(false)

  const lastSeqRef = useRef<number>(0)
  const wicketAlertsRef = useRef(wicketAlerts)
  wicketAlertsRef.current = wicketAlerts

  useEffect(() => {
    lastSeqRef.current = balls[balls.length - 1]?.seq ?? 0
    try {
      localStorage.setItem(CACHE_BALLS_KEY, JSON.stringify(balls.slice(-120)))
    } catch {
      // ignore storage quota
    }
  }, [balls])

  useEffect(() => {
    if (match) {
      try {
        localStorage.setItem(CACHE_MATCH_KEY, JSON.stringify(match))
      } catch {
        // ignore storage quota
      }
    }
  }, [match])

  const refreshMatchAndMeta = useCallback(async () => {
    try {
      const [m, lb, chat] = await Promise.all([
        api.getMatch(matchId),
        api.getLeaderboard(matchId),
        api.listChat(matchId),
      ])
      setMatch(m)
      setLeaderboard(lb.leaderboard)
      setChatMessages(chat)
      setLoadError(null)
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'Unable to reach match API')
    } finally {
      setLoading(false)
    }
  }, [matchId])

  // Initial load
  useEffect(() => {
    void refreshMatchAndMeta()
  }, [refreshMatchAndMeta])

  // Restore session
  useEffect(() => {
    if (!token) {
      setUser(null)
      setPredictions([])
      return
    }
    api
      .me(token)
      .then((u) => {
        setUser(u)
        return api.myPredictions(matchId, token)
      })
      .then((preds) => setPredictions(preds))
      .catch(() => {
        localStorage.removeItem(TOKEN_KEY)
        setToken(null)
        setUser(null)
      })
  }, [token, matchId])

  // WebSocket with automatic reconnect & since=<lastSeq> replay
  useEffect(() => {
    let closed = false
    let socket: WebSocket | null = null
    let retryTimer: number | null = null
    let attempt = 0

    const connect = () => {
      if (closed) return
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      const since = lastSeqRef.current
      setSocketState(attempt === 0 ? 'connecting' : 'reconnecting')
      socket = new WebSocket(`${protocol}//${window.location.host}/ws?matchId=${matchId}&since=${since}`)

      socket.onopen = () => {
        attempt = 0
        setSocketState('connected')
      }

      socket.onmessage = (event: MessageEvent<string>) => {
        try {
          const msg = JSON.parse(event.data) as Record<string, unknown>
          if (msg.type === 'ball') {
            const ball = msg as unknown as BallRecord
            setBalls((prev) => {
              if (prev.some((b) => b.seq === ball.seq)) return prev
              return [...prev, ball].sort((a, b) => a.seq - b.seq)
            })
            void api.getMatch(matchId).then(setMatch).catch(() => undefined)
            if (
              ball.is_wicket &&
              wicketAlertsRef.current &&
              typeof Notification !== 'undefined' &&
              Notification.permission === 'granted'
            ) {
              new Notification(`WICKET! ${ball.batter} out (${ball.wicket_type ?? 'out'})`, {
                body: `${ball.bowler} strikes on ${ball.display_over}. Score: ${ball.score}/${ball.wickets}`,
              })
            }
          } else if (msg.type === 'commentary') {
            const seq = Number(msg.seq)
            const aiText = String(msg.ai_commentary ?? '')
            setBalls((prev) =>
              prev.map((b) => (b.seq === seq ? { ...b, ai_commentary: aiText } : b)),
            )
          } else if (msg.type === 'chat') {
            const chat = msg as unknown as ChatMessageRecord
            setChatMessages((prev) => (prev.some((c) => c.id === chat.id) ? prev : [...prev, chat]))
          } else if (msg.type === 'leaderboard') {
            const lb = msg.leaderboard as LeaderboardEntry[] | undefined
            if (lb) setLeaderboard(lb)
            if (token) {
              void api.myPredictions(matchId, token).then(setPredictions).catch(() => undefined)
            }
          } else if (msg.type === 'innings_summary' || msg.type === 'match_completed') {
            void api.getMatch(matchId).then(setMatch).catch(() => undefined)
          } else if (msg.type === 'match_reset') {
            setBalls([])
            setPredictions([])
            void refreshMatchAndMeta()
          }
        } catch {
          // ignore malformed event
        }
      }

      socket.onclose = () => {
        if (closed) return
        setSocketState(navigator.onLine ? 'reconnecting' : 'offline')
        attempt += 1
        const delay = Math.min(8000, 1000 * 2 ** Math.min(attempt - 1, 3))
        retryTimer = window.setTimeout(connect, delay)
      }

      socket.onerror = () => {
        socket?.close()
      }
    }

    connect()
    return () => {
      closed = true
      if (retryTimer !== null) window.clearTimeout(retryTimer)
      socket?.close()
    }
  }, [matchId, refreshMatchAndMeta, token])

  const tabList: readonly [TabId, string][] = [
    ['commentary', 'Live Feed'],
    ['scorecard', 'Scorecard'],
    ['predict', 'Predict'],
    ['chat', 'Fan Chat'],
    ['ask', 'Ask Match'],
  ]

  const handleTabKeyDown = (e: React.KeyboardEvent, idx: number) => {
    if (e.key === 'ArrowRight') {
      const next = tabList[(idx + 1) % tabList.length]
      if (next) setActiveTab(next[0])
    } else if (e.key === 'ArrowLeft') {
      const prev = tabList[(idx - 1 + tabList.length) % tabList.length]
      if (prev) setActiveTab(prev[0])
    }
  }

  const handleSpeakAnswer = () => {
    if (!askAnswer || typeof window === 'undefined' || !('speechSynthesis' in window)) return
    window.speechSynthesis.cancel()
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(askAnswer))
  }

  const currentInningsScore = useMemo(() => {
    if (!match || match.innings_scores.length === 0) return null
    return (
      match.innings_scores.find((s) => s.innings === match.current_innings) ??
      match.innings_scores[match.innings_scores.length - 1]
    )
  }, [match])

  const latestBall = balls.length > 0 ? balls[balls.length - 1] : null
  const recentBalls = balls.slice(-6)
  const nextPredictOver = match ? Math.min(match.max_overs, match.current_over + (latestBall && latestBall.innings === match.current_innings ? 1 : 0)) : 1
  const currentOverStarted = Boolean(
    match && balls.some((b) => b.innings === match.current_innings && b.over === nextPredictOver),
  )

  const handleAuthSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setAuthError(null)
    setAuthBusy(true)
    try {
      const res =
        authMode === 'signup'
          ? await api.signup(authEmail, authPassword, authName)
          : await api.login(authEmail, authPassword)
      localStorage.setItem(TOKEN_KEY, res.token)
      setToken(res.token)
      setUser(res.user)
      setAuthOpen(false)
      setAuthPassword('')
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Authentication failed')
    } finally {
      setAuthBusy(false)
    }
  }

  const handleLogout = () => {
    localStorage.removeItem(TOKEN_KEY)
    setToken(null)
    setUser(null)
    setPredictions([])
  }

  const handleToggleWicketAlerts = async () => {
    if (typeof Notification === 'undefined') {
      setPredStatus('Browser notifications are not supported here.')
      return
    }
    if (!wicketAlerts && Notification.permission !== 'granted') {
      const perm = await Notification.requestPermission()
      if (perm !== 'granted') return
    }
    setWicketAlerts((v) => !v)
  }

  const handlePredict = async (bucket: Bucket) => {
    if (!token || !match) {
      setAuthOpen(true)
      return
    }
    setPredBusy(true)
    setPredStatus(null)
    try {
      const rec = await api.submitPrediction(
        matchId,
        match.current_innings,
        nextPredictOver,
        bucket,
        token,
      )
      setPredictions((prev) => [...prev, rec])
      setPredStatus(`Locked in ${bucket} runs for Innings ${rec.innings}, Over ${rec.over}!`)
    } catch (err) {
      setPredStatus(err instanceof Error ? err.message : 'Could not submit prediction')
    } finally {
      setPredBusy(false)
    }
  }

  const handleSendChat = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!token) {
      setAuthOpen(true)
      return
    }
    if (!chatInput.trim()) return
    setChatBusy(true)
    setChatError(null)
    try {
      await api.postChat(matchId, chatInput.trim(), token)
      setChatInput('')
    } catch (err) {
      setChatError(err instanceof Error ? err.message : 'Message blocked')
    } finally {
      setChatBusy(false)
    }
  }

  const submitQuestion = async (q: string) => {
    if (!q.trim()) return
    setAskBusy(true)
    setAskError(null)
    try {
      const res = await api.askMatch(matchId, q.trim())
      setAskAnswer(res.answer)
    } catch (err) {
      setAskError(err instanceof Error ? err.message : 'Unable to answer right now')
    } finally {
      setAskBusy(false)
    }
  }

  const handleAskSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    await submitQuestion(askInput)
  }

  const handleVoiceAsk = () => {
    const win = window as unknown as {
      SpeechRecognition?: new () => {
        lang: string
        onresult: (ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void
        onerror: () => void
        onend: () => void
        start: () => void
      }
      webkitSpeechRecognition?: new () => {
        lang: string
        onresult: (ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void
        onerror: () => void
        onend: () => void
        start: () => void
      }
    }
    const SpeechRec = win.SpeechRecognition || win.webkitSpeechRecognition
    if (!SpeechRec) {
      setAskError('Voice recognition is not supported in this browser.')
      return
    }
    const rec = new SpeechRec()
    rec.lang = 'en-IN'
    setListening(true)
    setAskError(null)
    rec.onresult = (ev) => {
      const transcript = ev.results[0]?.[0]?.transcript ?? ''
      setAskInput(transcript)
      void submitQuestion(transcript)
    }
    rec.onerror = () => {
      setAskError('Could not capture voice input. Try typing your question.')
      setListening(false)
    }
    rec.onend = () => setListening(false)
    rec.start()
  }

  return (
    <div className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Krikbuzz Live home">
          <span className="brand-mark" aria-hidden="true">K</span>
          <span>KRIKBUZZ <b>LIVE</b></span>
        </a>
        <div className="topbar-actions">
          <span className={`ws-pill ${socketState}`} aria-live="polite">
            <span className="ws-dot" />
            {socketState === 'connected'
              ? `LIVE · #${lastSeqRef.current}`
              : socketState.toUpperCase()}
          </span>
          <button
            type="button"
            className={`btn-ghost ${wicketAlerts ? 'is-active' : ''}`}
            onClick={() => void handleToggleWicketAlerts()}
            aria-pressed={wicketAlerts}
          >
            {wicketAlerts ? 'Wicket Alerts ON' : 'Wicket Alerts'}
          </button>
          {user ? (
            <div className="user-chip">
              <span>{user.name} ({user.role})</span>
              <button type="button" className="btn-ghost" onClick={handleLogout}>
                Log out
              </button>
            </div>
          ) : (
            <button type="button" className="btn-lime" onClick={() => setAuthOpen(true)}>
              Sign in
            </button>
          )}
        </div>
      </header>

      <main className="workspace">
        {loading && !match ? (
          <section className="card" aria-busy="true">
            <p className="muted">Loading live match centre…</p>
          </section>
        ) : loadError && !match ? (
          <section className="card error-card" role="alert">
            <p>{loadError}</p>
            <button type="button" className="btn-lime" onClick={() => void refreshMatchAndMeta()}>
              Retry
            </button>
          </section>
        ) : match ? (
          <>
            <section className="scoreboard-card" aria-label="Live scoreboard">
              <div className="scoreboard-top">
                <div>
                  <p className="eyebrow">
                    {match.format} · {match.status.toUpperCase()} · {(match.phase ?? 'Powerplay').toUpperCase()}
                    {latestBall?.extra_type === 'noball' ? ' · FREE HIT NEXT' : ''}
                    {socketState === 'offline' ? ' · OFFLINE CACHE' : ''}
                  </p>
                  <h1 className="match-title">{match.title}</h1>
                </div>
                {match.winner && <div className="winner-pill">{match.winner}</div>}
              </div>

              <div className="score-hero">
                <div>
                  <div className="score-team">
                    {currentInningsScore?.batting_team ?? match.team_a}
                  </div>
                  <div className="score-figures" aria-live="polite">
                    <strong>
                      {currentInningsScore?.runs ?? 0}/{currentInningsScore?.wickets ?? 0}
                    </strong>
                    <span className="overs-text">
                      ({currentInningsScore?.overs ?? '0.0'} / {match.max_overs} ov)
                    </span>
                  </div>
                </div>
                <div className="score-meta">
                  <div>
                    <span className="meta-label">RUN RATE</span>
                    <span className="meta-val">{currentInningsScore?.run_rate.toFixed(2) ?? '0.00'}</span>
                  </div>
                  {match.target_runs !== null && currentInningsScore && (
                    <div>
                      <span className="meta-label">TARGET</span>
                      <span className="meta-val">
                        {match.target_runs} (Need {Math.max(0, match.target_runs - currentInningsScore.runs)})
                      </span>
                    </div>
                  )}
                  {match.required_run_rate !== null && match.required_run_rate !== undefined && (
                    <div>
                      <span className="meta-label">REQ RR</span>
                      <span className="meta-val">{match.required_run_rate.toFixed(2)}</span>
                    </div>
                  )}
                </div>
              </div>

              {latestBall && (
                <div className="crease-bar">
                  <span>
                    <b>{latestBall.batter}*</b> &amp; {latestBall.non_striker}
                    {currentInningsScore?.partnership
                      ? ` · P'ship ${currentInningsScore.partnership.runs} (${currentInningsScore.partnership.balls})`
                      : ''}
                  </span>
                  <span>Bowler: <b>{latestBall.bowler}</b></span>
                </div>
              )}

              <div className="recent-strip" aria-label="Recent deliveries">
                <span className="meta-label">LAST 6</span>
                <div className="ball-pills">
                  {recentBalls.length === 0 ? (
                    <span className="muted">Waiting for first ball…</span>
                  ) : (
                    recentBalls.map((b) => (
                      <span
                        key={b.seq}
                        className={`ball-pill ${
                          b.is_wicket ? 'wicket' : b.batter_runs >= 4 ? 'boundary' : ''
                        }`}
                      >
                        {formatBallBadge(b)}
                      </span>
                    ))
                  )}
                </div>
              </div>

              {user?.role === 'admin' && (
                <div className="admin-bar">
                  <span className="meta-label">ADMIN SIMULATOR</span>
                  <div className="admin-actions">
                    <button
                      type="button"
                      className="btn-ghost"
                      onClick={() => void api.simulate(matchId, 'step', token!)}
                    >
                      +1 Ball
                    </button>
                    <button
                      type="button"
                      className="btn-ghost"
                      onClick={() => void api.simulate(matchId, 'start', token!)}
                    >
                      Resume
                    </button>
                    <button
                      type="button"
                      className="btn-ghost"
                      onClick={() => void api.simulate(matchId, 'stop', token!)}
                    >
                      Pause
                    </button>
                    <button
                      type="button"
                      className="btn-ghost"
                      onClick={() => void api.simulate(matchId, 'reset', token!)}
                    >
                      Reset
                    </button>
                  </div>
                </div>
              )}
            </section>

            <nav className="tabbar" role="tablist" aria-label="Match sections">
              {tabList.map(([id, label], idx) => (
                <button
                  key={id}
                  role="tab"
                  type="button"
                  aria-selected={activeTab === id}
                  className={`tab-btn ${activeTab === id ? 'is-active' : ''}`}
                  onClick={() => setActiveTab(id)}
                  onKeyDown={(e) => handleTabKeyDown(e, idx)}
                >
                  {label}
                </button>
              ))}
            </nav>

            {activeTab === 'commentary' && (
              <section className="card" role="tabpanel" aria-label="Ball-by-ball commentary">
                {balls.length === 0 ? (
                  <p className="muted">No deliveries bowled yet. Feed updates automatically.</p>
                ) : (
                  <ul className="feed-list">
                    {[...balls].reverse().map((b) => (
                      <li key={b.seq} className="feed-item">
                        <div className="feed-over">
                          <span className="over-tag">{b.display_over}</span>
                          <span
                            className={`ball-pill ${
                              b.is_wicket ? 'wicket' : b.batter_runs >= 4 ? 'boundary' : ''
                            }`}
                          >
                            {formatBallBadge(b)}
                          </span>
                        </div>
                        <div className="feed-body">
                          <p className="feed-main">{b.ai_commentary || b.commentary}</p>
                          <p className="feed-sub">
                            {b.bowler} to {b.batter} · Score {b.score}/{b.wickets}
                            {b.is_free_hit ? ' · FREE HIT' : ''}
                            {b.ai_commentary ? ' · AI Commentary' : ''}
                          </p>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )}

            {activeTab === 'scorecard' && (
              <section className="card" role="tabpanel" aria-label="Full scorecard">
                {match.innings_summaries.length > 0 && (
                  <div className="summary-stack">
                    {match.innings_summaries.map((sum) => (
                      <article key={sum.innings} className="innings-summary-box">
                        <h3>
                          Innings {sum.innings} Highlights · {sum.batting_team} ({sum.score})
                        </h3>
                        <ul>
                          {sum.highlights.map((h, idx) => (
                            <li key={idx}>{h}</li>
                          ))}
                        </ul>
                      </article>
                    ))}
                  </div>
                )}

                {match.innings_scores.length === 0 ? (
                  <p className="muted">Scorecard will appear once the first ball is bowled.</p>
                ) : (
                  match.innings_scores.map((inn) => (
                    <div key={inn.innings} className="innings-block">
                      <h2>
                        Innings {inn.innings}: {inn.batting_team} — {inn.runs}/{inn.wickets} (
                        {inn.overs} ov, RR {inn.run_rate})
                      </h2>
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>Batter</th>
                              <th>R</th>
                              <th>B</th>
                              <th>4s</th>
                              <th>6s</th>
                              <th>SR</th>
                            </tr>
                          </thead>
                          <tbody>
                            {inn.batters.map((bt) => (
                              <tr key={bt.name}>
                                <td>
                                  {bt.name} {!bt.out ? '*' : `(${bt.dismissal ?? 'out'})`}
                                </td>
                                <td>{bt.runs}</td>
                                <td>{bt.balls}</td>
                                <td>{bt.fours}</td>
                                <td>{bt.sixes}</td>
                                <td>{bt.strike_rate}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>Bowler</th>
                              <th>O</th>
                              <th>R</th>
                              <th>W</th>
                              <th>Econ</th>
                            </tr>
                          </thead>
                          <tbody>
                            {inn.bowlers.map((bw) => (
                              <tr key={bw.name}>
                                <td>{bw.name}</td>
                                <td>{bw.overs}</td>
                                <td>{bw.runs}</td>
                                <td>{bw.wickets}</td>
                                <td>{bw.economy}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {inn.fall_of_wickets && inn.fall_of_wickets.length > 0 && (
                        <p className="muted" style={{ marginTop: -4, marginBottom: 14 }}>
                          <b>Fall of Wickets:</b>{' '}
                          {inn.fall_of_wickets
                            .map((f) => `${f.wicket_number}-${f.runs} (${f.batter}, ${f.overs} ov)`)
                            .join(' · ')}
                        </p>
                      )}
                    </div>
                  ))
                )}
              </section>
            )}

            {activeTab === 'predict' && (
              <section className="card" role="tabpanel" aria-label="Over predictions and leaderboard">
                <div className="predict-box">
                  <h2>
                    Predict Innings {match.current_innings}, Over {nextPredictOver} Runs
                  </h2>
                  <p className="muted">
                    Exact bucket = 10 pts · Adjacent bucket = 3 pts · Locks as soon as the over starts.
                  </p>
                  <div className="bucket-row">
                    {(['0-5', '6-10', '11+'] as const).map((bucket) => (
                      <button
                        key={bucket}
                        type="button"
                        className="bucket-btn"
                        disabled={predBusy || currentOverStarted || match.status === 'completed'}
                        onClick={() => void handlePredict(bucket)}
                      >
                        {bucket} runs
                      </button>
                    ))}
                  </div>
                  {predStatus && <p className="status-msg">{predStatus}</p>}
                  {!user && (
                    <p className="muted">
                      <button type="button" className="link-btn" onClick={() => setAuthOpen(true)}>
                        Sign in
                      </button>{' '}
                      to submit predictions and climb the leaderboard.
                    </p>
                  )}
                </div>

                {predictions.length > 0 && (
                  <div className="my-preds">
                    <h3>Your Predictions</h3>
                    <ul>
                      {predictions.map((p) => (
                        <li key={p.id}>
                          Inn {p.innings} Over {p.over}: <b>{p.bucket}</b>{' '}
                          {p.points !== null
                            ? `→ ${p.points} pts (Actual: ${p.actual_runs})`
                            : '· Pending'}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="leaderboard-box">
                  <h3>Live Leaderboard</h3>
                  {leaderboard.length === 0 ? (
                    <p className="muted">No predictions scored yet.</p>
                  ) : (
                    <table>
                      <thead>
                        <tr>
                          <th>#</th>
                          <th>Fan</th>
                          <th>Pts</th>
                          <th>Exact</th>
                        </tr>
                      </thead>
                      <tbody>
                        {leaderboard.map((row) => (
                          <tr key={row.user_id}>
                            <td>{row.rank}</td>
                            <td>{row.name}</td>
                            <td>{row.points}</td>
                            <td>{row.exact_hits}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </section>
            )}

            {activeTab === 'chat' && (
              <section className="card" role="tabpanel" aria-label="Live fan chat">
                <div className="chat-list" aria-live="polite">
                  {chatMessages.length === 0 ? (
                    <p className="muted">No fan messages yet. Say hello!</p>
                  ) : (
                    chatMessages.map((m) => (
                      <div key={m.id} className="chat-msg">
                        <strong>{m.user_name}:</strong> <span>{m.text}</span>
                      </div>
                    ))
                  )}
                </div>
                {chatError && <p className="error-msg" role="alert">{chatError}</p>}
                <form className="inline-form" onSubmit={(e) => void handleSendChat(e)}>
                  <label htmlFor="chat-input" className="sr-only">Fan chat message</label>
                  <input
                    id="chat-input"
                    type="text"
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    placeholder={user ? 'Cheer on your team… (5 msgs / 10s)' : 'Sign in to chat'}
                    maxLength={500}
                    disabled={chatBusy}
                  />
                  <button type="submit" className="btn-lime" disabled={chatBusy}>
                    Send
                  </button>
                </form>
              </section>
            )}

            {activeTab === 'ask' && (
              <section className="card" role="tabpanel" aria-label="Ask the match AI">
                <h2>Ask the Match</h2>
                <p className="muted">
                  Grounded strictly in stored ball-by-ball data. Never invents stats.
                </p>
                <div className="chip-row">
                  {[
                    'Who is the top scorer?',
                    'Who has the most wickets?',
                    'What is the current score and run rate?',
                  ].map((q) => (
                    <button
                      key={q}
                      type="button"
                      className="btn-ghost"
                      onClick={() => {
                        setAskInput(q)
                        void submitQuestion(q)
                      }}
                    >
                      {q}
                    </button>
                  ))}
                </div>
                <form className="inline-form" onSubmit={(e) => void handleAskSubmit(e)}>
                  <label htmlFor="ask-input" className="sr-only">Ask a question about the match</label>
                  <input
                    id="ask-input"
                    type="text"
                    value={askInput}
                    onChange={(e) => setAskInput(e.target.value)}
                    placeholder="Ask about scorers, wickets, overs, extras…"
                    maxLength={500}
                    disabled={askBusy}
                  />
                  <button
                    type="button"
                    className={`btn-ghost ${listening ? 'is-active' : ''}`}
                    onClick={handleVoiceAsk}
                    aria-label="Voice ask"
                  >
                    {listening ? 'Listening…' : 'Voice'}
                  </button>
                  <button type="submit" className="btn-lime" disabled={askBusy}>
                    {askBusy ? 'Thinking…' : 'Ask'}
                  </button>
                </form>
                {askError && <p className="error-msg" role="alert">{askError}</p>}
                {askAnswer && (
                  <div className="answer-box" aria-live="polite">
                    <p style={{ margin: 0 }}>{askAnswer}</p>
                    {typeof window !== 'undefined' && 'speechSynthesis' in window && (
                      <button
                        type="button"
                        className="btn-ghost"
                        style={{ marginTop: 8 }}
                        onClick={handleSpeakAnswer}
                      >
                        Read aloud
                      </button>
                    )}
                  </div>
                )}
              </section>
            )}
          </>
        ) : null}
      </main>

      {authOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Account authentication">
          <div className="modal-card">
            <div className="modal-head">
              <h2>{authMode === 'login' ? 'Sign in' : 'Create fan account'}</h2>
              <button type="button" className="btn-ghost" onClick={() => setAuthOpen(false)}>
                Close
              </button>
            </div>
            <form onSubmit={(e) => void handleAuthSubmit(e)} className="auth-form">
              {authMode === 'signup' && (
                <label>
                  Name
                  <input
                    type="text"
                    required
                    value={authName}
                    onChange={(e) => setAuthName(e.target.value)}
                  />
                </label>
              )}
              <label>
                Email
                <input
                  type="email"
                  required
                  value={authEmail}
                  onChange={(e) => setAuthEmail(e.target.value)}
                />
              </label>
              <label>
                Password
                <input
                  type="password"
                  required
                  minLength={6}
                  value={authPassword}
                  onChange={(e) => setAuthPassword(e.target.value)}
                />
              </label>
              {authError && <p className="error-msg" role="alert">{authError}</p>}
              <button type="submit" className="btn-lime" disabled={authBusy}>
                {authBusy ? 'Please wait…' : authMode === 'login' ? 'Sign in' : 'Sign up'}
              </button>
            </form>
            <p className="muted">
              {authMode === 'login' ? "New fan? " : 'Already registered? '}
              <button
                type="button"
                className="link-btn"
                onClick={() => setAuthMode(authMode === 'login' ? 'signup' : 'login')}
              >
                {authMode === 'login' ? 'Create an account' : 'Sign in instead'}
              </button>
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
