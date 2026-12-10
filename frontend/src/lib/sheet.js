// シート（Google スプレッドシート）の表示の形（React を使わない。__tests__/sheet.test.js）。2026-12-03 第2段階
// 本体の GET /api/sheet/view（backend/app/services/sheet_view.py）を、画面の文に直す。
// シートのやることは並べて出すだけで、解除の条件には入らない（見出しの補足でもそう書く）
import { daysBetween, fmtMD, fmtMinJa } from './format.js'

// 段の名前（Apps Script の tierOf_：1＝今日やる分／2＝締切が7日以内／3＝ほか）。
// 1段目（コードでは今日やる分・today_tasks）の画面での名前は「締め切りが近いもの」（2026-12-07 依頼者の決定 2）
export const SHEET_NEAR_TITLE = '締め切りが近いもの'
export const TIER_LABEL = { 1: SHEET_NEAR_TITLE, 2: '今週（7日以内）', 3: '先のもの' }

// 状態の短い文（ok は空）。off・not_set はホームでは出さない（その他 › やること・設定で出す）
export function stateText(v) {
  if (!v) return '読み込み中'
  if (v.state === 'ok') return ''
  if (v.state === 'old_gas') return v.message || 'Apps Script が古い版です。貼り直してください（設定 › Google 連携）'
  if (v.state === 'token') return v.message || 'Apps Script の合言葉が PC 用ではありません（設定 › Google 連携）'
  return v.message || ''
}

// ホームに出すか（Google 連携がオフ・シートが未設定・古い Apps Script のときはホームに出さない）
export const showOnHome = (v) => !!v && !['off', 'not_set', 'old_gas'].includes(v.state)

// 書けるか（読めない・古い版・合言葉違いのときは完了・メモを押せない）
export const canWrite = (v) => !!v?.can_write

// 締切の文「12/5 締切」「今日 17:00 締切」「期限切れ 12/1」
export function dueText(t, today) {
  if (!t?.due) return ''
  const time = t.due_time ? ` ${t.due_time}` : ''
  if (today && t.due < today) return `期限切れ ${fmtMD(t.due)}${time}`
  if (today && t.due === today) return `今日${time} 締切`
  return `${fmtMD(t.due)}${time} 締切`
}

// 今日の分の進み「数えた 25 / 40分」（今日の分があるものだけ）。無ければ ''
export function todayMinText(t) {
  if (!(typeof t?.today_min === 'number' && t.today_min > 0)) return ''
  return `数えた ${t.credited_today ?? 0} / ${t.today_min}分`
}

// 今日の分の進み（0〜1）。今日の分が無ければ null
export function todayRatio(t) {
  if (!(typeof t?.today_min === 'number' && t.today_min > 0)) return null
  return Math.max(0, Math.min(1, (t.credited_today ?? 0) / t.today_min))
}

// 今日かけた時間「今日 数えた 30分（計測 34分）」。どちらも 0 なら ''
export function todaySpentText(t) {
  const c = t?.credited_today ?? 0
  const m = t?.measured_today ?? 0
  if (!c && !m) return ''
  return m && m !== c ? `今日 数えた ${c}分（計測 ${m}分）` : `今日 ${c}分`
}

// 行の補足（区分・締切・理由・今日の分・今日の時間・シートのやった時間・送る途中）。
// compact（ホーム）：やった時間／目安は出さない（その他 › やること で見る）
export function rowSub(t, today, { compact = false } = {}) {
  const parts = []
  if (t.category) parts.push(t.category)
  const due = dueText(t, today)
  if (due) parts.push(due)
  else if ((t.reasons ?? []).includes('やる日')) parts.push('やる日が今日')
  const tm = todayMinText(t)
  if (tm) parts.push(`今日の分 ${tm}`)
  else {
    const sp = todaySpentText(t)
    if (sp) parts.push(sp)
  }
  if (t.estimate != null && !compact) parts.push(`やった ${t.done_min ?? 0} / 目安 ${t.estimate}分`)
  if (t.unsent_min > 0) parts.push(`シートへ送る途中 ${t.unsent_min}分`)
  if (t.pending_done) parts.push('スマホで完了済み')
  if (t.dup) parts.push('ID が重なっています')
  if (t.missing) parts.push('シートで見つかりません')
  return parts.join('・')
}

// 締め切りの面の短い締切の文「期限切れ 12/3」「今日 23:59 締め切り」「12/8 締め切り（あと4日）」
export function dueShort(t, today) {
  if (!t?.due) return ''
  const time = t.due_time ? ` ${t.due_time}` : ''
  if (today && t.due < today) return `期限切れ ${fmtMD(t.due)}${time}`
  if (today && t.due === today) return `今日${time} 締め切り`
  const n = today ? daysBetween(today, t.due) : null
  return `${fmtMD(t.due)}${time} 締め切り${n != null ? `（あと${n}日）` : ''}`
}

// 締め切りの色（期限切れ＝赤・今日＝オレンジ・今日やる分のほか＝青・ほか＝なし）
export function dueTone(t, today, isToday = false) {
  if (t?.due && today && t.due < today) return 'red'
  if (t?.due && today && t.due === today) return 'orange'
  return isToday ? 'blue' : ''
}

// 1日あたり（2026-12-07 依頼者の決定 8）。Apps Script の perDayMinutes_ と同じ式：
// （目安 − やった時間）÷ 今日を含めた締め切りまでの日数。今日やる分（1段目）は「今日は ○分」（今日の分があればその値）。
// 戻り値 { label, minutes, ratio, rest } か、出せないときは { note }
export function perDayView(t, today, { isToday = false } = {}) {
  if (!t) return null
  if (t.due && today && t.due < today) return { note: '終わったかどうかだけ（時間の計算はしません）' }
  if (t.due && today && t.due === today) return { note: '今日中に終われば完了（時間の計算はしません）' }
  const tm = typeof t.today_min === 'number' && t.today_min > 0 ? t.today_min : null
  if (t.estimate == null && tm == null) return { note: '目安(分)が空なので、1日あたりを出せません' }
  if (!t.due && tm == null) return { note: '締め切りが空なので、1日あたりを出せません' }
  const remain = t.estimate == null ? null : Math.max(0, t.estimate - (t.done_min ?? 0))
  const days = t.due && today ? daysBetween(today, t.due) + 1 : null
  const raw = typeof t.per_day === 'number' ? t.per_day : remain != null && days ? remain / days : null
  const minutes = isToday && tm != null ? tm : raw != null ? Math.ceil(raw) : null
  if (minutes == null) return { note: '目安(分)が空なので、1日あたりを出せません' }
  const credited = t.credited_today ?? 0
  const parts = []
  if (isToday && credited > 0) parts.push(`数えた ${credited}分`)
  if (remain != null && days) parts.push(`残り ${fmtMinJa(remain)} ÷ ${days}日`)
  return {
    label: isToday ? '今日は' : '1日あたり',
    minutes,
    ratio: minutes > 0 ? Math.max(0, Math.min(1, credited / minutes)) : 1,
    rest: parts.join('・'),
  }
}

// 今日やる分の件数（済み／全部）。名前が空の「済み」（今日の写しから外れたもの）も済みに数える
export function todayTally(v) {
  const rows = v?.today_tasks ?? []
  return { done: rows.filter((r) => r.done).length, total: rows.length }
}

// 状態の札の色（Capsule の tone）
export const stateTone = (v) => (!v ? '' : v.state === 'ok' ? 'green' : v.state === 'stale' ? 'orange' : 'red')

// 最後に読めた時刻の文「12:04 に読みました」「3分前に読みました」
export function fetchedText(v) {
  if (!v?.fetched) return 'まだ読めていません'
  const hm = String(v.fetched).slice(11, 16)
  return v.age_min != null && v.age_min >= 1 ? `${hm} に読みました（${v.age_min}分前）` : `${hm} に読みました`
}

// 本人の答えが要るもの（送れたか分からない・名前が違う・断られた）の文と選択肢
const NEED_TITLE = {
  unknown: 'シートに入ったか分かりません',
  mismatch: 'シートの名前が変わっていました',
  failed: 'シートに断られました',
}
export function needText(n) {
  const what = n.kind === 'time' ? `「${n.name || n.id}」に ${n.minutes ?? 0}分（${n.date ? fmtMD(n.date) : ''}）`
    : n.action === 'task_complete' ? `「${n.name || n.id}」の完了`
    : n.action === 'task_pending_clear' ? `「${n.name || n.id}」をまだにする`
    : n.action === 'memo_add' ? `思考メモ「${n.label || ''}」` : `「${n.name || n.id || ''}」`
  return { title: NEED_TITLE[n.state] || '答えが要ります', what, error: n.error || '' }
}
export function needChoices(n) {
  if (n.kind === 'time') {
    return n.state === 'unknown'
      ? [{ answer: 'added', label: '入っていた' }, { answer: 'resend', label: '入っていない・送る' }, { answer: 'drop', label: '送らない' }]
      : [{ answer: 'resend', label: n.state === 'mismatch' ? 'このやることに送る' : 'もう一度送る' }, { answer: 'drop', label: '送らない' }]
  }
  return [{ answer: 'resend', label: n.state === 'mismatch' ? 'このやることに送る' : 'もう一度送る' },
          { answer: 'drop', label: n.action === 'task_complete' ? '完了をやめる' : '送らない' }]
}
export const needKey = (n) => (n.kind === 'time' ? n.row_id : n.req_id)
export const needKind = (n) => (n.kind === 'time' ? 'time' : 'outbox')

// 今日の分の問いの文
export function askText(a) {
  return a.kind === 'today_min'
    ? `「${a.name}」今日の分（${a.today_min}分）が終わりました。全部終わりましたか？`
    : `「${a.name}」締切が今日か過ぎています。終わりましたか？`
}

// 完了の返事の文（2026-12-04：本体は送信待ちに入れてすぐ返す＝queued。シートへは裏で送る）
export function completeText(r) {
  if (r?.already) return 'もう完了にしています'
  if (r?.queued) return '完了にしました（シートへは裏で送ります）'
  if (r?.sent) return 'シートを完了にしました'
  return r?.error ? `送信待ちに入れました（${r.error}）。つながりしだい送ります` : '送信待ちに入れました。つながりしだい送ります'
}

// 完了を断られた行の文（送ったが名前が違った・断られた。答えるまで「済み」にしない）
export const REFUSED_TEXT = 'シートを完了にできませんでした（その他 › やること の「答えが要るもの」で答えてください）'

// 押したばかりの完了（本体の返事と読み直しを待つ間）を、届いた表示に重ねる（2026-12-04）。
// 今日やる分は「済み・送っています」に、2・3段目とスマホの保留からは外す（本体の sheet_view と同じ見せ方）。
// 押す前に読み始めた古い表示が届いても、行が戻ってちらつかない
export function withLocalDone(view, ids) {
  if (!view || !ids || ids.size === 0) return view
  const mark = (t) => (ids.has(t.id) ? { ...t, done: true, sending: true, complete_refused: false } : t)
  const keep = (t) => !ids.has(t.id)
  return {
    ...view,
    today_tasks: (view.today_tasks ?? []).map(mark),
    tier2: (view.tier2 ?? []).filter(keep),
    tier3: (view.tier3 ?? []).filter(keep),
    pending: (view.pending ?? []).filter(keep),
  }
}

// 送信待ちの完了（本体の completes_pending）があるか。ある間だけ画面が速く読み直す（useSheet。押したばかりの完了も速く読む）。
// 時間の行・思考メモが送れないまま長く残るだけでは速くしない
export function hasSheetWaiting(view) {
  return (view?.completes_pending ?? 0) > 0
}

// 見張っている完了（ids）のうち、シートに断られた行（refused：知らせる）と、見張りを終えるもの（finished：
// 断られた・送れた（送っていない）・一覧に無い）
export function newlyRefused(view, ids) {
  const rows = [...(view?.today_tasks ?? []), ...(view?.tier2 ?? []), ...(view?.tier3 ?? [])]
  const byId = new Map(rows.map((t) => [t.id, t]))
  const refused = []
  const finished = []
  for (const id of ids) {
    const t = byId.get(id)
    if (t?.complete_refused) {
      refused.push(t)
      finished.push(id)
    } else if (!t || !t.sending) finished.push(id)
  }
  return { refused, finished }
}

// 完了を押した前後に届く表示の見分け（useSheet。React を使わない）。
// - 完了を押した・返事が来たら番号（gen）を増やす。読み始めたときと番号が違う表示は使わない（古い表示で行が戻らない）
// - 返事が来た完了（settled）は、その後に読み始めた表示を実際に受け取れたときに重ね（localDone）から外す
//   （受け取れなかった・捨てた回では外さない：続けて2つ押しても、1つ目が未完了に戻って見えない）
export function createViewGate() {
  let gen = 0
  const settled = new Set()
  return {
    begin: () => ({ g: gen, s: new Set(settled) }),
    pressed: () => { gen += 1 },
    answered: (id) => { settled.add(id); gen += 1 },
    // 使う表示なら重ねから外す ID の集まり、使わない表示なら null
    accept: (m) => {
      if (m.g !== gen) return null
      m.s.forEach((id) => settled.delete(id))
      return m.s
    },
  }
}
