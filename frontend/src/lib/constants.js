// 画面で使う決まった値
// 本体（backend）と同じ意味の値は API の返事を使う（決まりの一覧は GET /api/policy：lib/sharedPoll.js の usePolicy）。
// ここにあるのは (1) 画面だけの決まり と (2) 予備の値（本体の値を写したもの。API が読めないとき・読み込み中だけ使う）。
// 予備の値は POLICY_FALLBACK などこのファイルにだけ置き、ほかのファイルに同じ値を書かない

// (1) 画面だけの決まり
// タブの見出し（集中モード・SOS が書き換えて、終わったら戻す）
export const BASE_TITLE = 'Focus & Cafe Roulette'

// (2) 予備の値
// GET /api/policy の返事の予備（形は本体の返事と同じ）。本体の値の場所：
//   game_window：backend/app/policy.py GAME_WINDOW（在席の監視時間帯 MONITOR_WINDOW も同じ）
//   exempt_kinds・exempt_margin_min：policy.py EXEMPT_KINDS・EXEMPT_MARGIN_MIN
//   short_task_threshold_min：これ以下（分）の勉強は「短い課題」（集中モードに「終了してもう1回抽選」を出す）
//   goal_cap：目標の日付の数の上限
//   job_statuses：backend/app/jobs_api.py STATUSES
//   roulette_deadline_days：ルーレット項目の「締め切り」の境目の日数（backend/app/config.py ROULETTE_DEADLINE_DAYS）
export const POLICY_FALLBACK = {
  game_window: { start: '07:00', end: '21:00' },
  exempt_kinds: ['面接', '面談', '説明会', '選考', '座談会', 'インターン', 'テスト', '試験', 'GD', 'グループディスカッション'],
  exempt_margin_min: 60,
  short_task_threshold_min: 40,
  goal_cap: 6,
  roulette_deadline_days: 7,
  job_statuses: ['気になる', 'ES提出', 'Webテスト', '日程調整', '面接', '内定', 'お見送り'],
}
// 面接などの特例の申請の決まり（policy.py EXEMPT_*）。/api/gate/exemptions の rules が読めないときだけ
export const EXEMPT_RULES_FALLBACK = {
  min_lead_hours: 24, max_minutes: 180, week_cap: 3,
  margin_min: POLICY_FALLBACK.exempt_margin_min, kinds: POLICY_FALLBACK.exempt_kinds,
}
// 時間帯の無い（自由枠の）習慣をタイマーで完了にする分数（backend/app/todo_api.py habit_duration_minutes の既定）
const FREE_HABIT_MIN = 25

// 習慣をタイマーで完了にする分数：本体が返す need_minutes（あれば）→ 自由枠の既定
export const habitNeedMinutes = (h) => (typeof h?.need_minutes === 'number' && h.need_minutes > 0 ? h.need_minutes : FREE_HABIT_MIN)

// ゲームの時間帯の表示 "07:00〜21:00"。src は game_window を持つもの（/api/gate/status か /api/policy）。無ければ予備の値
export function gameWindowText(src, sep = '〜') {
  const w = src?.game_window ?? POLICY_FALLBACK.game_window
  return `${w.start}${sep}${w.end}`
}
