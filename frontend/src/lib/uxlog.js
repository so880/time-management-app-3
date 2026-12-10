// 画面の操作の記録（UX ログ。2026-12-03）：押した所・カーソルの位置・困りごとの合図を取り、本体へまとめて送る。
// 分析は「その他 › 操作の記録」と tools/uxlog_report.py。何を取り・何を取らないかは docs/UXLOG.md。
//
// - 入口（main.jsx）で1回だけ startUxLog() を呼ぶ。全体の聞き手（window の capture）で取るので、各画面に手を入れなくてよい
// - 既定はオフ。本体の設定 uxlog_enabled がオンで、PC の中から開いたときだけ取る（GET /api/ux/config の accepting）
// - 取るもの：押した（時刻・画面の名前・部品の見分け・位置と画面の大きさ・反応までの時間・連打・押せない所）、
//   カーソルの位置（200ms ごと・動いたときだけ）、スクロールの深さ、画面の移り変わり、エラー（番号と道だけ）、
//   よくある操作の完了（goal：タイマーの開始・完了にする など。API の道から決める）
// - 取らないもの：キー入力・入力欄の中身・パスワード／合言葉の欄・部品の表示の文（textContent・aria-label。
//   本人が書いたやること・習慣・ルーレット項目・予定・メモの名前が入るため）・エラーの文。
//   部品は data-ux の名前とクラスの短い道で見分ける。private の画面（PRIVATE_SCREENS）・data-ux-private の範囲は priv の印も付ける
// - 送るのは数秒ごと（fetch）と、タブを離れるとき（sendBeacon）。本体が止まっていても画面は遅くならず、エラーも出さない
//   （api.js を通さない：通信が切れたお知らせを出さないため。失敗した分は捨てる）
import { useEffect } from 'react'

const ENDPOINT = '/api/ux/events'
const CONFIG_URL = '/api/ux/config'
const FLUSH_MS = 5000
const CONFIG_REFRESH_MS = 60000
const REACT_WAIT_MS = 3000      // 押してからこれだけ待って画面が変わらなければ「反応なし」
const NET_LINK_MS = 300         // 押してからこれ以内に始まった通信は、その押した記録の反応として待つ
const MAX_QUEUE = 1000          // 送れないまま溜まる上限（超えた分は捨てる）
const MAX_BATCH_EVENTS = 200
const MAX_BATCH_BYTES = 60000   // 本体の上限（64KB）より少し小さく
const MAX_MOVE_POINTS = 150

// 部品の表示の文を取らない画面（家計・カレンダー・今日（予定）・設定（合言葉）・ふりかえり（メモ）・起動画面（やることの文）・就活・時間割）
export const PRIVATE_SCREENS = ['money', 'cal', 'life', 'review', 'daysetup', 'sos',
  'more/settings', 'more/job', 'more/timetable']

export function isPrivateScreen(screen) {
  const s = String(screen || '')
  return PRIVATE_SCREENS.some((p) => s === p || s.startsWith(p + '/'))
}

const CONTROL_TAGS = new Set(['button', 'input', 'select', 'textarea', 'label', 'summary', 'option'])
const CONTROL_ROLES = new Set(['button', 'link', 'tab', 'checkbox', 'switch', 'menuitem', 'menuitemcheckbox',
  'menuitemradio', 'option', 'radio', 'slider', 'combobox', 'textbox', 'spinbutton'])
const FIELD_TAGS = new Set(['input', 'textarea', 'select'])
const CLASS_RE = /^[A-Za-z][A-Za-z0-9_-]{0,30}$/
const UX_RE = /^[A-Za-z0-9_.:-]{1,40}$/

const tagOf = (n) => String(n?.tagName || '').toLowerCase()
const attr = (n, k) => (typeof n?.getAttribute === 'function' ? n.getAttribute(k) : null)
const has = (n, k) => typeof n?.hasAttribute === 'function' && n.hasAttribute(k)

function ancestors(start) {
  const out = []
  for (let n = start; n && n.tagName && out.length < 40; n = n.parentElement) out.push(n)
  return out
}

function isControl(n) {
  const tag = tagOf(n)
  const role = attr(n, 'role')
  if (role && CONTROL_ROLES.has(role)) return true
  if (tag === 'a') return has(n, 'href')
  if (CONTROL_TAGS.has(tag)) return true
  if (has(n, 'onclick')) return true
  const ti = attr(n, 'tabindex')
  return ti != null && ti !== '-1'
}

function nodeName(n) {
  const tag = tagOf(n).replace(/[^a-z0-9-]/g, '').slice(0, 16) || 'x'
  const cls = String(attr(n, 'class') || '').split(/\s+/).filter((c) => CLASS_RE.test(c)).slice(0, 2)
  return [tag, ...cls].join('.')
}

// 部品の短い道（親 > 子。3段まで・80文字まで）
function classPath(nodes) {
  let out = ''
  for (const n of nodes.slice(0, 3)) {
    const next = out ? `${nodeName(n)} > ${out}` : nodeName(n)
    if (next.length > 80) break
    out = next
  }
  return out
}

// 押した部品の見分け。cursor は画面での指の形（getComputedStyle の cursor。押せる所の目安）
// 戻り値：{ tag, role?, ux?, cls?, priv?, ia }。表示の文（textContent・aria-label・title）は読まない：
// 本人が書いた文（やること・習慣・ルーレット項目・予定・メモの名前）がボタンの中に出るため（2026-12-03 安全側に変更）。
// 見分けは、部品に付けた名前 data-ux（決まった文字の id）と、クラスの短い道だけ
export function describeTarget(target, screen, cursor = '') {
  const chain = ancestors(target)
  const ctrlIdx = chain.findIndex(isControl)
  const node = ctrlIdx >= 0 ? chain[ctrlIdx] : chain[0]
  const fromNode = chain.slice(Math.max(0, ctrlIdx))
  const out = { tag: (tagOf(node).replace(/[^a-z0-9-]/g, '') || 'x').slice(0, 16), ia: ctrlIdx >= 0 || cursor === 'pointer' }
  const role = attr(node, 'role')
  if (role && /^[a-z]{1,20}$/.test(role)) out.role = role
  const uxNode = chain.find((n) => has(n, 'data-ux'))
  const ux = uxNode ? attr(uxNode, 'data-ux') : null
  if (ux && UX_RE.test(ux)) out.ux = ux
  const cls = classPath(fromNode)
  if (cls) out.cls = cls
  if (isPrivateScreen(screen) || chain.some((n) => has(n, 'data-ux-private'))) out.priv = true
  return out
}

// 連打：同じ部品の近く（radius px）を windowMs 以内に続けて押した回数（1 から数える。3 以上が連打）
export function createRageDetector({ windowMs = 700, radius = 30 } = {}) {
  let last = null
  return (t, x, y, key) => {
    const near = last && key === last.key && t - last.t <= windowMs && Math.hypot(x - last.x, y - last.y) <= radius
    last = { t, x, y, key, n: near ? last.n + 1 : 1 }
    return last.n
  }
}

// カーソルの間引き：intervalMs ごと・minDist px 以上動いたときだけ取る
export function createMoveSampler({ intervalMs = 200, minDist = 4 } = {}) {
  let last = null
  return (t, x, y) => {
    if (last && (t - last.t < intervalMs || Math.hypot(x - last.x, y - last.y) < minDist)) return false
    last = { t, x, y }
    return true
  }
}

// API の道を中身（番号・名前・日付）を含まない形に（本体の uxlog.normalize_api_path と同じ決まり）
export function normalizeApiPath(url) {
  let path
  try { path = new URL(String(url), 'http://x').pathname } catch { return '' }
  if (!path.startsWith('/api/')) return ''
  let segs
  try { segs = decodeURIComponent(path).split('/').slice(2) } catch { segs = path.split('/').slice(2) }
  return '/api/' + segs.filter(Boolean).slice(0, 10).map((s) => (/^[a-z][a-z0-9_]{0,30}$/.test(s) ? s : ':x')).join('/')
}

// よくある操作の完了（書き込みの API が成功したとき）。名前は本体の uxlog_analysis.GOAL_JA と同じ
const GOALS = {
  'POST /api/widget/start': 'timer_start',
  'POST /api/remote/start': 'timer_start',
  'POST /api/widget/stop': 'timer_stop',
  'POST /api/todo/check': 'todo_check',
  'POST /api/roulette/roll': 'roulette_roll',
  'POST /api/roulette/choose': 'roulette_choose',
  'POST /api/todo/day_setup': 'day_setup',
  'POST /api/autotimer/answer': 'autotimer_answer',
  'POST /api/assignments': 'assignment_add',
  'POST /api/life/events': 'event_add',
  'POST /api/money/entries': 'money_add',
  'POST /api/review/finish': 'review_finish',
  'POST /api/gate/exemption_request': 'exemption_request',
  'POST /api/habits': 'habit_add',
  'POST /api/task/finish': 'focus_finish',
  'POST /api/sheet/complete': 'sheet_complete',
  'POST /api/sheet/ask': 'sheet_ask',
  'POST /api/sheet/resolve': 'sheet_resolve',
  'POST /api/sheet/memo': 'sheet_memo',
  'POST /api/fatigue': 'fatigue_mark',
}
export function goalOf(method, path) {
  return GOALS[`${String(method || 'GET').toUpperCase()} ${path}`] ?? null
}

// スクロールの深さ（見えている下の端の割合 0〜1）。スクロールできなければ null
export function scrollDepth(top, clientH, scrollH) {
  if (!(scrollH > clientH + 10)) return null
  return Math.min(1, Math.round(((top + clientH) / scrollH) * 100) / 100)
}

// 送るまとまり（JSON の文字列）に分ける。1件で上限を超えるものは捨てる
export function buildBatches(queue, sid, { maxEvents = MAX_BATCH_EVENTS, maxBytes = MAX_BATCH_BYTES } = {}) {
  const head = `{"v":1,"sid":${JSON.stringify(sid)},"events":[`
  const out = []
  let cur = []
  let size = head.length + 2
  for (const ev of queue) {
    const s = JSON.stringify(ev)
    if (head.length + 2 + s.length > maxBytes) continue
    if (cur.length >= maxEvents || size + s.length + 1 > maxBytes) {
      out.push(head + cur.join(',') + ']}')
      cur = []
      size = head.length + 2
    }
    cur.push(s)
    size += s.length + 1
  }
  if (cur.length) out.push(head + cur.join(',') + ']}')
  return out
}

// ---- 押した反応の見分け（テストできるよう、ここは DOM の最小限の性質だけを使う） ----
const POPUP_ROLES = new Set(['dialog', 'alertdialog', 'alert', 'status', 'menu', 'listbox', 'tooltip'])
const REGION_UP = 3

function insideAuto(n) {
  for (let x = n; x && x.nodeType === 1; x = x.parentElement) if (has(x, 'data-ux-auto')) return true
  return false
}

function isPopup(n) {
  if (!n || n.nodeType !== 1) return false
  if (POPUP_ROLES.has(attr(n, 'role'))) return true
  const cls = String(attr(n, 'class') || '').split(/\s+/)
  return cls.includes('toast')
}

// 押した部品の近く：押せる部品（なければ押した所）から REGION_UP 段上まで（ページ全体・画面の入れ物は越えない）
export function reactionRegion(target) {
  const chain = ancestors(target)
  const i = Math.max(0, chain.findIndex(isControl))
  let r = chain[i]
  for (let k = 1; k <= REGION_UP && chain[i + k]; k++) {
    const n = chain[i + k]
    const tag = tagOf(n)
    const cls = String(attr(n, 'class') || '')
    if (tag === 'body' || tag === 'html' || /(^|\s)(tab-pane|ios-content|ios-shell)(\s|$)/.test(cls) || has(n, 'id')) break
    r = n
  }
  return r
}

// MutationObserver の1件が、region の押した記録への反応か
export function isReaction(rec, region) {
  const t = rec?.target
  if (!t || insideAuto(t)) return false
  const inRegion = !!region && typeof region.contains === 'function' && region.contains(t)
  // region の中、または region のすぐ上（2段まで）の入れ物（例：押した summary の details が開いた）
  let near = inRegion
  for (let x = region?.parentElement, k = 0; !near && x && k < 2; x = x.parentElement, k++) near = x === t
  if (rec.type === 'childList') {
    const added = Array.from(rec.addedNodes || []).filter((n) => n.nodeType === 1)
    const removed = Array.from(rec.removedNodes || []).filter((n) => n.nodeType === 1)
    if (added.some((n) => isPopup(n) || (typeof n.querySelector === 'function' && n.querySelector('[role=dialog],[role=alert],[role=status],[role=menu],.toast')))) return true
    if (removed.some((n) => isPopup(n) || n === region || (typeof n.contains === 'function' && region && n.contains(region)))) return true
    return (added.length > 0 || removed.length > 0) && near   // 部品が増えた・減った（開いた・閉じた・並びが変わった）
  }
  // 属性の変化は近くだけ（いつも出ているお知らせの欄が毎秒書き換わるのを反応と数えない）
  if (rec.type === 'attributes') return near
  return false
}

// ---------------------------------------------------------------------------
// ここから下はブラウザで動く部分（テストでは読むだけ）

const st = {
  started: false, accepting: false, sid: '', queue: [], screens: { base: null, shell: null }, screen: null,
  moves: null, depth: {}, pending: [], observer: null, timers: [], screenTimer: null, origFetch: null, off: [],
  lastClick: null,
}
const rage = createRageDetector()
const sampleMove = createMoveSampler()

const on = () => st.started && st.accepting && !window.fcDead
const nowMs = () => Date.now()
const viewport = () => ({ w: Math.max(1, Math.round(window.innerWidth)), h: Math.max(1, Math.round(window.innerHeight)) })
const currentScreen = () => st.screens.base || st.screens.shell || 'boot'

function push(ev) {
  if (!on() || st.queue.length >= MAX_QUEUE) return
  st.queue.push(ev)
}

function newSid() {
  try {
    const a = new Uint32Array(3)
    window.crypto.getRandomValues(a)
    return Array.from(a, (n) => n.toString(36)).join('').slice(0, 20).padEnd(8, '0')
  } catch {
    return (Math.random().toString(36).slice(2) + 'abcdefgh').slice(0, 12)
  }
}

function closeMoves() {
  if (st.moves && st.moves.pts.length) push({ k: 'moves', t: st.moves.t, s: st.moves.s, w: st.moves.w, h: st.moves.h, pts: st.moves.pts })
  st.moves = null
}

function closeScroll() {
  for (const [s, depth] of Object.entries(st.depth)) push({ k: 'scroll', t: nowMs(), s, ...viewport(), depth })
  st.depth = {}
}

function checkScreen() {
  st.screenTimer = null
  const s = currentScreen()
  if (s === st.screen) return
  const from = st.screen
  closeMoves()
  st.screen = s
  resolvePending()   // 画面が変わった＝押した反応があった
  push(from ? { k: 'screen', t: nowMs(), s, from } : { k: 'screen', t: nowMs(), s })
}

// 今の画面の名前を知らせる（part：'base'＝全画面（起動画面・習慣ロック・スマホのホーム）／'shell'＝タブ・その他の画面・集中モード）
export function setUxScreen(part, name) {
  st.screens[part] = name || null
  if (!st.screenTimer) st.screenTimer = setTimeout(checkScreen, 0)   // 同じ描画の中の付け替えは1回にまとめる
}

// 部品の中に置いて、今の画面の名前を知らせる（描くものはない）
export function UxScreen({ part, name }) {
  useEffect(() => {
    setUxScreen(part, name)
    return () => setUxScreen(part, null)
  }, [part, name])
  return null
}

// ---- 押した反応（押した後に最初に画面が変わるまで） ----
// 毎秒変わる時計など「自分で動く所」を反応と数えないよう、次のものだけを反応とみなす：
// 押した部品の近く（region：押せる部品から3段上まで）の変化、新しく出た窓・メニュー・お知らせ、
// 画面の切り替え、押した直後に始まった書き込みの通信の完了、値の変化・入力欄へのカーソルの移動。
// data-ux-auto を付けた範囲（自分で動く所）の変化は数えない
const REACT_ATTRS = ['class', 'hidden', 'open', 'aria-expanded', 'aria-selected', 'aria-pressed', 'aria-checked', 'disabled']

// pred に合う待ちを「反応あり」で終える（既定は全部）
function resolvePending(pred = () => true) {
  if (!st.pending.length) return
  const t = performance.now()
  const done = st.pending.filter(pred)
  st.pending = st.pending.filter((p) => !done.includes(p))
  for (const p of done) finishClick(p, Math.round(t - p.at))
  if (!st.pending.length) st.observer?.disconnect()
}

function finishClick(p, react) {
  clearTimeout(p.timer)
  if (react != null) p.ev.react = react
  else if (!p.ev.ia) p.ev.dead = true   // 押せる部品ではない所を押して、何も起きなかった
  push(p.ev)
}

function watchReaction(ev, region) {
  const p = { ev, at: performance.now(), timer: null, region }
  p.timer = setTimeout(() => {
    const i = st.pending.indexOf(p)
    if (i >= 0) st.pending.splice(i, 1)
    if (!st.pending.length) st.observer?.disconnect()
    finishClick(p, null)
  }, REACT_WAIT_MS)
  st.pending.push(p)
  if (!st.observer) {
    st.observer = new MutationObserver((recs) => {
      resolvePending((q) => recs.some((r) => isReaction(r, q.region)))
    })
  }
  if (st.pending.length === 1) {
    st.observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: REACT_ATTRS })
  }
}

// 押した部品の近く。画面の大きな部分（画面の35%より広い）になるときは押せる部品だけに狭め、
// それも広ければ近くは見ない（画面の入れ物を押したとき、中の時計などの変化を反応と数えないため）
function smallRegion(target) {
  const area = Math.max(1, window.innerWidth * window.innerHeight)
  const big = (n) => {
    try { const r = n.getBoundingClientRect(); return r.width * r.height > area * 0.35 } catch { return true }
  }
  const region = reactionRegion(target)
  if (region && !big(region)) return region
  const ctrl = ancestors(target).find(isControl) || target
  return big(ctrl) ? null : ctrl
}

// ---- 全体の聞き手 ----
function onClick(e) {
  if (!on() || e.detail === 0) return   // detail=0 はキーボードで押したもの（位置がない）
  const target = e.target instanceof Element ? e.target : e.target?.parentElement
  if (!target) return
  const s = currentScreen()
  let cursor = ''
  try { cursor = window.getComputedStyle(target).cursor } catch { /* 読めなくてもよい */ }
  const d = describeTarget(target, s, cursor)
  const x = Math.max(0, Math.round(e.clientX))
  const y = Math.max(0, Math.round(e.clientY))
  const ev = { k: 'click', t: nowMs(), s, x, y, ...viewport(), ...d }
  // ラベルを押すと、ブラウザが中の入力欄にも同じ位置で押した知らせを出す：1回として数える
  const last = st.lastClick
  st.lastClick = { t: ev.t, x, y, tag: d.tag }
  if (last && last.tag === 'label' && FIELD_TAGS.has(d.tag) && ev.t - last.t < 50 && last.x === x && last.y === y) return
  const n = rage(ev.t, x, y, d.ux || d.cls || d.tag)
  if (n > 1) ev.rage = n
  watchReaction(ev, smallRegion(target))
}

function onMove(e) {
  if (!on() || (e.pointerType && e.pointerType !== 'mouse' && e.pointerType !== 'pen')) return
  const t = nowMs()
  const x = Math.max(0, Math.round(e.clientX))
  const y = Math.max(0, Math.round(e.clientY))
  if (!sampleMove(t, x, y)) return
  const s = currentScreen()
  const vp = viewport()
  if (st.moves && (st.moves.s !== s || st.moves.w !== vp.w || st.moves.h !== vp.h || st.moves.pts.length >= MAX_MOVE_POINTS)) closeMoves()
  if (!st.moves) st.moves = { t, s, ...vp, pts: [] }
  st.moves.pts.push([x, y])
}

function onScroll(e) {
  if (!on()) return
  const el = e.target === document ? document.scrollingElement : e.target
  if (!el || typeof el.scrollTop !== 'number') return
  const d = scrollDepth(el.scrollTop, el.clientHeight, el.scrollHeight)
  if (d == null) return
  const s = currentScreen()
  if (!(st.depth[s] >= d)) st.depth[s] = d
}

// 値が変わった（チェックボックスなど）・入力欄にカーソルが移った（押して書く欄が開いた）も「反応」。
// ボタンそのものへのカーソルの移動は押す前に起きるので数えない
function onChange() { resolvePending() }
function onFocus(e) {
  const t = e.target
  if (FIELD_TAGS.has(tagOf(t)) || t?.isContentEditable === true) resolvePending()
}

function onError(e) {
  if (!on() || !(e instanceof ErrorEvent)) return   // 画像の読み込みの失敗などは数えない
  push({ k: 'error', t: nowMs(), s: currentScreen(), kind: 'js' })   // 文（message）は中身を含みうるので取らない
}

function onRejection() {
  if (!on()) return
  push({ k: 'error', t: nowMs(), s: currentScreen(), kind: 'promise' })
}

function requestInfo(args) {
  const [input, init] = args
  const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input?.url ?? ''
  const method = String(init?.method || (typeof input === 'object' && input?.method) || 'GET').toUpperCase()
  return { path: normalizeApiPath(url), method }
}

// API の返事を横で見る（返事そのものは変えずにそのまま返す）
function noteFetch(args, res, failed) {
  if (!on()) return
  const { path, method } = requestInfo(args)
  if (!path || path.startsWith('/api/ux/')) return
  const s = currentScreen()
  if (failed) { push({ k: 'error', t: nowMs(), s, kind: 'api', status: 0, method, path }); return }
  if (res.status >= 400) { push({ k: 'error', t: nowMs(), s, kind: 'api', status: res.status, method, path }); return }
  const goal = goalOf(method, path)
  if (goal) push({ k: 'goal', t: nowMs(), s, name: goal })
}

function wrapFetch() {
  if (st.origFetch || typeof window.fetch !== 'function') return
  const orig = window.fetch
  st.origFetch = orig
  window.fetch = (...args) => {
    const p = orig.apply(window, args)
    if (on()) {
      // 押した直後（NET_LINK_MS 以内）に始まった書き込みの通信は、その押した記録の反応（返事が来た時刻で終える）。
      // 読むだけ（GET）は定期の読み込みと重なることがあるので結び付けない（押して開いた画面は、画面の変化で測る）
      const t0 = performance.now()
      const write = requestInfo(args).method !== 'GET'
      const linked = write ? st.pending.filter((q) => t0 - q.at <= NET_LINK_MS) : []
      const settle = () => { if (linked.length) resolvePending((q) => linked.includes(q)) }
      p.then((res) => { try { noteFetch(args, res, false); settle() } catch { /* 記録の失敗で画面を止めない */ } },
        (err) => { try { if (err?.name !== 'AbortError') noteFetch(args, null, true); settle() } catch { /* 同上 */ } })
    }
    return p
  }
}

// ---- 送る ----
function drain() {
  closeMoves()
  closeScroll()
  const q = st.queue.splice(0)
  return q.length && st.accepting ? buildBatches(q, st.sid) : []
}

function flush() {
  const fetchFn = st.origFetch || window.fetch
  for (const body of drain()) {
    fetchFn.call(window, ENDPOINT, { method: 'POST', body, headers: { 'Content-Type': 'text/plain' } })
      .then((r) => { if (r.status === 409 || r.status === 403) st.accepting = false })
      .catch(() => { /* 本体が止まっている：捨てる（画面は遅くしない） */ })
  }
}

function flushBeacon() {
  resolvePending()
  for (const body of drain()) {
    try {
      if (!navigator.sendBeacon?.(ENDPOINT, new Blob([body], { type: 'text/plain' }))) { /* 送れなければ捨てる */ }
    } catch { /* 同上 */ }
  }
}

// オンかどうかを本体に聞く（オフ・スマホから・本体が止まっているときは取らない）
export function refreshUxConfig() {
  const fetchFn = st.origFetch || window.fetch
  return fetchFn.call(window, CONFIG_URL, { cache: 'no-store' })
    .then((r) => (r.ok ? r.json() : null))
    .then((c) => {
      const next = !!c?.accepting
      if (next && !st.accepting) { st.screen = null; setUxScreen('base', st.screens.base) }   // 始めたときの画面を記録
      if (!next) st.queue = []
      st.accepting = next
    })
    .catch(() => { st.accepting = false })
}

function listen(target, type, fn, opts) {
  target.addEventListener(type, fn, opts)
  st.off.push(() => target.removeEventListener(type, fn, opts))
}

export function startUxLog() {
  if (st.started || typeof window === 'undefined') return
  st.started = true
  st.sid = newSid()
  wrapFetch()
  listen(window, 'click', onClick, { capture: true, passive: true })
  listen(window, 'pointermove', onMove, { passive: true })
  listen(document, 'scroll', onScroll, { capture: true, passive: true })
  listen(document, 'change', onChange, true)
  listen(document, 'focusin', onFocus, true)
  listen(window, 'error', onError, true)
  listen(window, 'unhandledrejection', onRejection)
  listen(window, 'pagehide', flushBeacon)
  listen(document, 'visibilitychange', () => { if (document.visibilityState === 'hidden') flushBeacon() })
  listen(window, 'fc-uxlog-config', () => { refreshUxConfig() })
  st.timers.push(setInterval(flush, FLUSH_MS), setInterval(refreshUxConfig, CONFIG_REFRESH_MS))
  refreshUxConfig()
}

export function stopUxLog() {
  if (!st.started) return
  flushBeacon()
  st.started = false
  st.accepting = false
  st.off.splice(0).forEach((f) => f())
  st.timers.splice(0).forEach((t) => clearInterval(t))
  st.observer?.disconnect()
  st.queue = []
}
