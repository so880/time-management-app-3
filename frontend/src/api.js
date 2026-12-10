// バックエンド（FastAPI）との通信をここに集約する。
// データは必ずAPI経由で読み書きする（ブラウザ内には持たない）方針。
// 本体へは Vite の proxy（vite.config.js）が中継するので、URL は同じオリジンの相対パス（/api/...）で書く。
// 本体の番号（8000 など）は画面のコードに書かない。
// 名前の付け方：get（読む）/ add（足す）/ update・set（変える）/ delete（消す）/ その他は「動詞＋対象」

const DEFAULT_TIMEOUT_MS = 30000    // 本体が返事をしないまま待ち続けないように
const LONG_TIMEOUT_MS = 120000      // AI の審査・Google／Notion との同期・取り込みなど、時間がかかるもの

// 失敗の返事から理由（FastAPI の detail）を取り出す。JSON でなければ null
async function readDetail(res) {
  try {
    const j = await res.json()
    if (j?.detail) return typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
  } catch { /* JSON でない＝ Vite の proxy などが返したもの */ }
  return null
}

// URL の問い合わせ部分（?a=1&b=2）。値が空・null のものは送らない
function query(params) {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== '' && v != null) q.append(k, String(v))
  const s = q.toString()
  return s ? `?${s}` : ''
}
const enc = encodeURIComponent

async function request(path, { timeout = DEFAULT_TIMEOUT_MS, ...options } = {}) {
  // 待機中のタブ（lib/tabGuard.js・main.jsx）からは通信しない（裏で動き続けて重くなるのを防ぐ）
  if (window.fcDead) throw new Error('このタブは待機中です')
  // JSON を送るときだけ Content-Type を付ける（FormData はブラウザが境界つきで付ける）。呼び出し側の headers は足し合わせる
  const headers = { ...(typeof options.body === 'string' ? { 'Content-Type': 'application/json' } : {}),
    ...(options.headers ?? {}) }
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), timeout)
  let res
  try {
    res = await fetch(path, { ...options, headers, signal: ctrl.signal })
  } catch (e) {
    if (e?.name === 'AbortError') throw new Error('本体の返事が時間内に来ませんでした（もう一度試してください）')
    // ネットワークレベルの失敗（バックエンドが起動していない等）
    // → App.jsx がこのイベントを拾って「サーバーに接続できていません」バナーを出す
    window.dispatchEvent(new Event('fc-net-down'))
    throw new Error('サーバーに接続できません（start_all.bat を実行してください）')
  } finally {
    clearTimeout(timer)
  }
  if (res.status === 502 || res.status === 504) {
    // 本体が自分で返した 502（Google 連携・AI の失敗）なら理由（detail）が JSON で入っているので、それを表示する
    const detail = await readDetail(res)
    if (detail) {
      window.dispatchEvent(new Event('fc-net-up'))
      throw new Error(detail)
    }
    // Vite の proxy は動いているが本体が止まっている
    window.dispatchEvent(new Event('fc-net-down'))
    throw new Error('本体に接続できません（start_all.bat を実行してください）')
  }
  window.dispatchEvent(new Event('fc-net-up'))  // 返事があった＝接続は生きている
  if (!res.ok) {
    // サーバーが返した具体的な理由（detail）があればそれを表示する（制限中に断られた 423 もここ）
    const detail = await readDetail(res)
    const err = new Error(detail ?? `APIエラー: ${res.status} ${res.statusText}`)
    err.status = res.status
    throw err
  }
  if (res.status === 204) return null   // 中身のない成功
  return res.json()
}

const send = (method, path, body, opts = {}) =>
  request(path, { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }), ...opts })
const post = (path, body, opts) => send('POST', path, body, opts)
const put = (path, body, opts) => send('PUT', path, body, opts)
const patch = (path, body, opts) => send('PATCH', path, body, opts)
const del = (path, opts) => send('DELETE', path, undefined, opts)
const LONG = { timeout: LONG_TIMEOUT_MS }

// ---------- 設定 ----------
export const getSettings = () => request('/api/settings')
export const updateSettings = (changes) => put('/api/settings', changes)

// ---------- 今日の状態 ----------
export const getState = () => request('/api/state')
export const patchState = (changes) => patch('/api/state', changes)

// ---------- 履歴 ----------
export const getLogs = () => request('/api/logs')

// ---------- ゲーム解放 ----------
export const getGameStatus = () => request('/api/game/status')

// ---------- ルーレット ----------
export const rollRoulette = () => post('/api/roulette/roll')
// いま回したら出る段と候補（読むだけ。ホームの「次の1つ」）
export const getRoulettePool = () => request('/api/roulette/pool')
// sheetTaskId：シートの行から始めたとき（記録をそのやることに結び付ける）
export const chooseTask = (category, task, sheetTaskId = '') =>
  post('/api/roulette/choose', { category, task, ...(sheetTaskId ? { sheet_task_id: sheetTaskId } : {}) })

// ---------- 集中モード ----------
export const finishTask = () => post('/api/task/finish')
export const shortenTask = () => post('/api/task/shorten')
export const sosTask = () => post('/api/task/sos')
export const finishSos = () => post('/api/sos/done')

// ---------- ふりかえり ----------
export const finishReview = (body) => post('/api/review/finish', body)

// ---------- 背景画像 ----------
export function uploadBackground(file) {
  const form = new FormData()
  form.append('file', file)
  // multipart は Content-Type をブラウザに任せる（request は文字列の body のときだけ JSON 用を付ける）
  return request('/api/background/upload', { method: 'POST', body: form, ...LONG })
}
export const deleteBackground = (fname) => del(`/api/background/${enc(fname)}`)

// ---------- 全データリセット ----------
export const resetAll = () => post('/api/reset')

// ---------- 今日のまとめ・集計 ----------
export const getBriefing = () => request('/api/briefing')
export const makeAiDayPlan = () => post('/api/briefing/ai_plan', undefined, LONG)
export const getWeekText = () => request('/api/export/week_text')
export const getStudyAverages = () => request('/api/stats/study_averages')
export const getRecentStats = (days = 14) => request(`/api/stats/recent${query({ days })}`)

// ---------- やること（必須 must / 習慣 habit / 週単位 periodic） ----------
export const getTodoToday = () => request('/api/todo/today')
export const checkTodo = (itemId, done, level = 'full') =>
  post('/api/todo/check', { item_id: itemId, done, level })
// 今日の必須を丸ごと差し替え（1行1件のプレーンテキスト。当日の完了記録は同名なら引き継ぐ）
export const replaceMust = (text) =>
  request('/api/todo/must/replace', { method: 'POST', headers: { 'Content-Type': 'text/plain; charset=utf-8' }, body: text })

// 起動時の「今日の必須」入力画面（その日に初めて開いたときだけ。done=true なら出さない）
export const getDaySetup = () => request('/api/todo/day_setup')
// rows: [{title, tag, due, must, asg_id}]（締切が今日・明日・期限切れの行は自動で必須）
// done：起動画面で「✓ 終わった」を押した繰り越し行の key（"m12" / "a5"）
export const confirmDaySetup = (rows, done = []) => post('/api/todo/day_setup', { rows, done })
export const getRouletteTags = () => request('/api/assignments/tags')
// いま取り組むべき習慣（時間帯内・未完了）。habit=null なら無し
export const getCurrentHabit = () => request('/api/todo/current_habit')

// ---------- 制限（サイト・ゲーム）と解除 ----------
export const getGateStatus = () => request('/api/gate/status')
// 制限などの決まりの一覧（ゲームの時間帯・特例の種類など。読めないときは lib/constants.js の予備の値）
export const getPolicy = () => request('/api/policy')
// 解除の申請（AI 審査。最大 1 分ほどかかる）・履歴・ブロックの記録
export const requestUnlock = (reason, start, end) =>
  post('/api/gate/emergency_unlock', { reason, gates: 'game+site', start, end }, LONG)
export const getUnlockLog = () => request('/api/gate/unlock_log')
// 面接などの特例（AI 審査）
export const getExemptions = () => request('/api/gate/exemptions')
export const requestExemption = (body) => post('/api/gate/exemption_request', body, LONG)
export const cancelExemption = (id) => post(`/api/gate/exemption_request/${enc(id)}/cancel`)
export const getBlockedLog = () => request('/api/gate/blocked_log')
export const setGateConfig = (body) => post('/api/gate/config', body)

// ---------- 小窓（quick_widget） ----------
export const getWidgetStatus = () => request('/api/widget/status')
// 計測中の「計測 ○分／数えた ○分」と、いま数えているか（lib/timerLive.js）
export const getTimerLive = () => request('/api/timer/live')
export const showWidget = () => post('/api/widget/show')
// 小窓にタスク名を渡してタイマーを開始させる（閉じていれば起動して最初の ping で指示）
// 開始・停止を頼んだあとは、計測状態をすぐ読み直してもらう（lib/widgetStatus.js が 'fc-widget-changed' を聞く）
const widgetChanged = (r) => { window.dispatchEvent(new Event('fc-widget-changed')); return r }
export const startWidgetTimer = (task) => post('/api/widget/start', { task }).then(widgetChanged)
// 小窓のタイマーを止めて記録させる（画角外の習慣の「終了」ボタンなど）
// 止めたら 'fc-widget-stop-requested'（lib/widgetStatus.js：経過の表示をすぐ止め、「止めました」を出す）
export const stopWidgetTimer = () => post('/api/widget/stop').then((r) => {
  window.dispatchEvent(new CustomEvent('fc-widget-stop-requested', { detail: { task: r?.task || '' } }))
  return widgetChanged(r)
})

// ---------- ⏱ 自動のタイマー（backend/app/autotimer_api.py。答えは PC の中からだけ） ----------
export const getAutoTimerStatus = () => request('/api/autotimer/status')
export const getAutoTimerPending = () => request('/api/autotimer/pending')
export const answerAutoTimer = (id, choice, habit = '') =>
  post('/api/autotimer/answer', { id, choice, habit }).then(widgetChanged)
export const setAutoTimerConfig = (enabled) => put('/api/autotimer/config', { enabled })

// ---------- スマホ・iPad（Tailscale 経由。backend/app/remote_api.py・docs/PHONE.md） ----------
export const getRemoteInfo = (detect = false) => request(`/api/remote/info${query({ detect: detect ? 'true' : '' })}`)
export const setRemoteConfig = (body) => put('/api/remote/config', body)
export const getRemoteSummary = () => request('/api/remote/summary')
// スマホから PC の小窓のタイマーを始める（習慣は本体が 423 で断る）
export const remoteStartTimer = (task) => post('/api/remote/start', { task }).then(widgetChanged)
export const recordWake = (time = '') => post('/api/remote/wake', { time })
export const recordSleep = (time = '') => post('/api/remote/sleep', { time })

// ---------- 習慣 ----------
export const getHabits = () => request('/api/habits')
export const addHabit = (body) => post('/api/habits', body)
export const deleteHabit = (title) => del(`/api/habits/${enc(title)}`)
export const getHabitHistory = (days = 14) => request(`/api/habits/history${query({ days })}`)
export const getHabitDailyRates = (days = 7) => request(`/api/habits/daily_rates${query({ days })}`)
export const setHabitMinAction = (title, text) => put('/api/habits/min_action', { title, text })

// ---------- 今日（生活の記録）・時間割・予定 ----------
export const getLifeDay = (date) => request(`/api/life/day${query({ date })}`)

export const getSchedule = () => request('/api/life/schedule')
export const addScheduleBlock = (body) => post('/api/life/schedule', body)
export const updateScheduleBlock = (id, body) => put(`/api/life/schedule/${enc(id)}`, body)
export const deleteScheduleBlock = (id) => del(`/api/life/schedule/${enc(id)}`)

export const addLifeEvent = (body) => post('/api/life/events', body)
export const deleteLifeEvent = (id) => del(`/api/life/events/${enc(id)}`)
export const setLifeEventDone = (id, done) => post(`/api/life/events/${enc(id)}/done`, { done })

export const addLifeEntry = (body) => post('/api/life/entries', body)
export const deleteLifeEntry = (id) => del(`/api/life/entries/${enc(id)}`)

// 休講の切り替え（その日だけ）
export const toggleCancellation = (date, blockId) => post('/api/life/cancel_toggle', { date, block_id: blockId })

// 集計（日次サマリー・週次レポート）
export const getLifeSummary = (date) => request(`/api/life/summary${query({ date })}`)
export const getLifeWeek = (date) => request(`/api/life/week${query({ date })}`)

// 月カレンダー・曜日振替
export const getLifeCalendar = (month) => request(`/api/life/calendar${query({ month })}`)
export const setDayOverride = (body) => post('/api/life/override', body)

// ---------- ルーレット項目（assignments） ----------
// 書き込んだら 'fc-assignments-changed' を出す（lib/sharedPoll.js の共有の読み込みが読み直す）
const assignmentsChanged = (r) => { window.dispatchEvent(new Event('fc-assignments-changed')); return r }
export const getAssignments = () => request('/api/assignments')
export const addAssignment = (body) => post('/api/assignments', body).then(assignmentsChanged)
export const deleteAssignment = (id) => del(`/api/assignments/${enc(id)}`).then(assignmentsChanged)
// 変更は必ずこれを使う：今の値の上に changes を重ねて全部送る
// （PUT は全部の値を受け取り、送らなかった値は本体の既定値（重点なし・抽選に出す）に戻るため。
//   以前は名前・期限・進捗だけを送る画面があり、重点（🔥）と「抽選に出さない」が消えていた）
// item はルーレット項目の一覧（/api/assignments）の行、またはまとめ（/api/briefing）の行（due_date の代わりに due）
export async function updateAssignmentFields(item, changes) {
  let cur = item
  if (!('focus' in cur) || !('enabled' in cur)) {
    // 重点・抽選の値を持っていない行なら、一覧から今の値を読む（分からないまま既定値で上書きしない）
    cur = (await getAssignments()).find((a) => a.id === item.id) ?? item
  }
  const body = {
    title: cur.title, due_date: cur.due_date ?? cur.due ?? '', progress: cur.progress ?? 0, note: cur.note ?? '',
    category: cur.category ?? 'その他', focus: !!cur.focus, enabled: cur.enabled !== false,
    ...changes,
  }
  return put(`/api/assignments/${enc(item.id)}`, body).then(assignmentsChanged)
}

// 毎週の項目（テンプレート）
export const getRecurringAssignments = () => request('/api/assignments/recurring')
export const addRecurringAssignment = (body) => post('/api/assignments/recurring', body).then(assignmentsChanged)
export const updateRecurringAssignment = (id, body) => put(`/api/assignments/recurring/${enc(id)}`, body).then(assignmentsChanged)
export const deleteRecurringAssignment = (id) => del(`/api/assignments/recurring/${enc(id)}`).then(assignmentsChanged)

// ---------- 就活（夏インターン・本選考） ----------
export const getJobs = () => request('/api/jobs')
export const addJob = (body) => post('/api/jobs', body)
export const updateJob = (id, body) => put(`/api/jobs/${enc(id)}`, body)
export const deleteJob = (id) => del(`/api/jobs/${enc(id)}`)
export const addJobEvent = (body) => post('/api/jobs/events', body)
export const deleteJobEvent = (id) => del(`/api/jobs/events/${enc(id)}`)
export const addJobDoc = (body) => post('/api/jobs/docs', body)
export const updateJobDoc = (id, body) => put(`/api/jobs/docs/${enc(id)}`, body)
export const deleteJobDoc = (id) => del(`/api/jobs/docs/${enc(id)}`)

// ---------- Google 連携（Apps Script 中継） ----------
export const syncGoogleCalendar = () => post('/api/gcal/sync', undefined, LONG)
// Googleメインカレンダーの読み取り（表示専用。5分ごとに自動でも行われる）
export const pullGoogleCalendar = () => post('/api/gcal/pull', undefined, LONG)
export const getGoogleSyncStatus = () => request('/api/gcal/status')
// PC の合言葉を新しくする（本体が作って Apps Script と入れ替える。値は返らない。制限中は 423）
export const rotateGasToken = () => post('/api/gcal/token_rotate', undefined, LONG)
export const importPhoneRecords = () => post('/api/gcal/import_phone', undefined, LONG)

// ---------- 金銭管理（マネー） ----------
export const getMoneyEntries = () => request('/api/money/entries')
export const addMoneyEntry = (body) => post('/api/money/entries', body)
export const patchMoneyEntry = (id, body) => patch(`/api/money/entries/${enc(id)}`, body)
export const buyMoneyWish = (id) => post(`/api/money/entries/${enc(id)}/buy`)
export const deleteMoneyEntry = (id) => del(`/api/money/entries/${enc(id)}`)
export const bulkAddMoneyEntries = (items) => post('/api/money/entries/bulk', { items }, LONG)
export const renameMoneyCategory = (oldName, newName) => post('/api/money/categories/rename', { old: oldName, new: newName })
export const importMoneyBackup = (obj) => post('/api/money/backup/import', obj, LONG)
export const exportMoneyBackup = () => request('/api/money/backup/export')
export const resetAmazonEnrichment = () => post('/api/money/amazon/reset')
// 利用通知メールの自動取り込み
export const checkMoneyMail = () => post('/api/money/mail/check', undefined, LONG)
export const getMoneyMailStatus = () => request('/api/money/mail/status')
export const backfillMoneyMail = (since) => post('/api/money/mail/backfill', { since }, LONG)
// AI（Gemini）
export const testMoneyAi = () => post('/api/money/ai/test', undefined, LONG)
export const judgeMoneyEntry = (id) => post(`/api/money/ai/judge/${enc(id)}`, undefined, LONG)
export const requestMoneyAiReview = () => post('/api/money/ai/review', undefined, LONG)

// ---------- Webカメラ在席判定 ----------
export const getPresenceConfig = () => request('/api/presence/config')
export const setPresenceConfig = (body) => post('/api/presence/config', body)
export const getPresenceDay = (date = '') => request(`/api/presence/day${query({ date })}`)
export const getPresenceWeek = (date = '') => request(`/api/presence/week${query({ date })}`)
export const getHabitOptions = () => request('/api/presence/habit_options')
export const setHabitOption = (title, offCamera, minMinutes, recordOnly = false, cameraOff = false) =>
  put('/api/presence/habit_options',
    { title, off_camera: offCamera, min_minutes: minMinutes, record_only: recordOnly, camera_off: cameraOff })
export const requestCameraTest = () => post('/api/presence/camera_test')
// 顔の確からしさ・暗さの基準（下げる＝甘くする変更は制限中は 423・翌日から）
export const setPresenceThresholds = (body) => post('/api/presence/thresholds', body)
// 📷 カメラの映り方を確かめる（画像はメモリだけ・PC の中からだけ・2分で止まる）
export const startPresencePreview = () => post('/api/presence/preview/start')
export const stopPresencePreview = () => post('/api/presence/preview/stop')
export const getPresencePreview = () => request('/api/presence/preview/state', { cache: 'no-store' })
export const presencePreviewImageUrl = (seq) => `/api/presence/preview/frame.jpg?seq=${encodeURIComponent(seq)}`
// 較正（10分の案内つき）
export const getPresenceCalibration = () => request('/api/presence/calibration')
export const startPresenceCalibration = () => post('/api/presence/calibration/start')
export const stopPresenceCalibration = () => post('/api/presence/calibration/stop')
export const finishPresenceCalibration = () => post('/api/presence/calibration/finish')
export const stopPresenceEnforce = () => post('/api/presence/enforce/stop')
// 勉強ではない状態の判定（スマホ・深くもたれた姿勢。本番から戻す・甘くするのは制限中 423・翌日から）
export const getActivityState = () => request('/api/activity/state')
export const setActivityEval = (label) => post('/api/activity/eval', { label })
export const getActivityReport = () => request('/api/activity/report')
export const suggestActivity = () => post('/api/activity/suggest', undefined, LONG)
export const applyActivitySuggestion = () => post('/api/activity/thresholds/apply', undefined, LONG)
export const setActivityStage = (stage) => post('/api/activity/stage', { stage })

// ---------- Notion 連携（トークンは本体の SQLite にだけ保存。画面には返らない） ----------
export const getNotionStatus = () => request('/api/notion/status')
export const setNotionConfig = (body) => post('/api/notion/config', body)
export const getNotionDatabases = () => request('/api/notion/databases', LONG)
export const syncNotion = () => post('/api/notion/sync', undefined, LONG)
export const linkNotionPage = (pageId, asgId) => post('/api/notion/link', { page_id: pageId, asg_id: asgId })

// ---------- シート（Google スプレッドシート。backend/app/sheet_api.py。2026-12-03 第2段階） ----------
// 読むのは本体の写し（Apps Script は呼ばない）。書く口は PC の中からだけ（スマホのホームからは 403）
const sheetChanged = (r) => { window.dispatchEvent(new Event('fc-sheet-changed')); return r }
export const getSheetView = () => request('/api/sheet/view')
export const refreshSheet = () => post('/api/sheet/refresh', undefined, LONG)
export const getSheetCompletePreview = (id) => request(`/api/sheet/complete_preview/${enc(id)}`)
export const completeSheetTask = (id, minutes, review) =>
  post('/api/sheet/complete', { id, minutes, review }, LONG).then(sheetChanged)
export const clearSheetPending = (id) => post('/api/sheet/pending_clear', { id }, LONG).then(sheetChanged)
export const addSheetMemo = (text) => post('/api/sheet/memo', { text }, LONG).then(sheetChanged)
export const getSheetLinkable = () => request('/api/sheet/linkable')
export const linkSheetLog = (logId, taskId) => post('/api/sheet/link', { log_id: logId, task_id: taskId }).then(sheetChanged)
export const answerSheetAsk = (id, answer) => post('/api/sheet/ask', { id, answer }).then(sheetChanged)
export const resolveSheet = (kind, key, answer) => post('/api/sheet/resolve', { kind, key: String(key), answer }).then(sheetChanged)
export const getSheetTaskTime = (id) => request(`/api/sheet/task/${enc(id)}/time`)
export const setSheetCap = (minutes) => put('/api/sheet/cap', { minutes }, LONG).then(sheetChanged)
// シートのやることを小窓のタイマーで始める（計測をそのやることに結び付ける）
export const startSheetTimer = (task, sheetTaskId) =>
  post('/api/widget/start', { task, sheet_task_id: sheetTaskId }).then(widgetChanged)

// ---------- 疲れた（記録だけ。backend/app/widget_api.py の POST・fatigue_api.py） ----------
export const markFatigue = () => post('/api/fatigue')
export const deleteFatigue = (id) => del(`/api/fatigue/${enc(id)}`)
export const getFatigue = (days) => request(`/api/fatigue${query({ days })}`)

// ---------- 操作の記録（UX ログ。記録そのものは lib/uxlog.js が api.js を通さずに送る） ----------
export const getUxConfig = () => request('/api/ux/config')
export const setUxConfig = (enabled) => put('/api/ux/config', { enabled })
export const getUxReport = (days = 7) => request(`/api/ux/report${query({ days })}`)
export const deleteUxLogs = () => del('/api/ux/events')
