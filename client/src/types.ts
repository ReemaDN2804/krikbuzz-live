export type Role = 'fan' | 'admin'
export type Bucket = '0-5' | '6-10' | '11+'

export interface UserPublic {
  id: string
  email: string
  name: string
  role: Role
}

export interface BatterStat {
  name: string
  runs: number
  balls: number
  fours: number
  sixes: number
  strike_rate: number
  out: boolean
  dismissal: string | null
}

export interface BowlerStat {
  name: string
  overs: string
  legal_balls: number
  runs: number
  wickets: number
  economy: number
}

export interface Partnership {
  runs: number
  balls: number
  batter_a: string
  batter_b: string
}

export interface FallOfWicket {
  wicket_number: number
  runs: number
  overs: string
  batter: string
  dismissal: string
}

export interface InningsScore {
  innings: number
  batting_team: string
  bowling_team: string
  runs: number
  wickets: number
  legal_balls: number
  overs: string
  run_rate: number
  extras: number
  completed: boolean
  partnership?: Partnership | null
  fall_of_wickets?: FallOfWicket[]
  batters: BatterStat[]
  bowlers: BowlerStat[]
}

export interface InningsSummaryRecord {
  innings: number
  batting_team: string
  score: string
  highlights: string[]
  generated_at: string
}

export interface MatchSummary {
  id: string
  title: string
  team_a: string
  team_b: string
  team_a_short: string
  team_b_short: string
  format: string
  max_overs: number
  status: 'scheduled' | 'live' | 'completed' | 'abandoned'
  current_innings: number
  current_over: number
  phase?: 'Powerplay' | 'Middle' | 'Death'
  target_runs: number | null
  required_run_rate?: number | null
  winner: string | null
  last_seq: number
  innings_scores: InningsScore[]
  innings_summaries: InningsSummaryRecord[]
}

export interface BallRecord {
  type: 'ball'
  match_id: string
  seq: number
  innings: number
  over: number
  ball: number
  display_over: string
  batter_runs: number
  total_runs: number
  extras: number
  extra_type: string | null
  is_legal: boolean
  is_free_hit?: boolean
  is_wicket: boolean
  wicket_type: string | null
  batter: string
  non_striker: string
  bowler: string
  commentary: string
  ai_commentary: string | null
  score: number
  wickets: number
  overs: string
  run_rate: number
  created_at: string
}

export interface PredictionRecord {
  id: string
  match_id: string
  user_id: string
  innings: number
  over: number
  bucket: Bucket
  points: number | null
  actual_runs: number | null
  scored_at: string | null
  created_at: string
}

export interface LeaderboardEntry {
  rank: number
  user_id: string
  name: string
  points: number
  predictions_count: number
  exact_hits: number
}

export interface ChatMessageRecord {
  type: 'chat'
  id: string
  match_id: string
  user_id: string
  user_name: string
  text: string
  created_at: string
}
