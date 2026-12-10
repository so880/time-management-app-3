// アプリのタブを同時に1枚だけ使えるようにする（同じブラウザの中。BroadcastChannel）。2026-11-19 作り直し。
//
// なぜ1枚だけか：タブが2枚とも動くと、定期読み込みが二重になり、起動時の「やることを決める」（DaySetup）・
// 習慣ロック（HabitLock）・小窓への開始／停止の指示を2つの画面から出せてしまうため。
//
// 決まり（判断は step() だけ。テスト：src/__tests__/tab-guard.test.js）
// - 見えている状態で開いた（読み直した）タブが使う側になる（claim）。前に使っていたタブは待機に回る
// - 裏で開いた（見えていない）タブは奪わない：「使っているタブはある？」と聞き（who）、返事（here）があれば待機、
//   ASK_MS 待っても返事が無ければ使う側になる（ブラウザが前回のタブを裏で復元したときなど）
// - 待機中のタブは、本人がそのタブに戻った（見えるようになった・クリックした）ときに読み直して、使う側になる。
//   本人が操作したときだけ動くので、2枚が勝手に交互に奪い合うことはない
// - 同時に2枚が使う側を名乗ったら、名乗った時刻（同じなら id）の新しい方が残る
// - 使っているタブも待機中のタブも PING_MS ごとと、見えるようになったときに本体へ知らせる（/api/tab/ping。本文に画面の番号
//   port：番号が変わったら古いタブではつながらないので、起動役は今の番号のタブだけを数える。2026-12-04）。起動役（launcher.py）は
//   これを見て、タブがもう開いていれば新しいタブを開かない。代わりに「最新にして」と頼まれたら（返事の refresh が変わる）、
//   裏にあるタブは次に本人が戻ったときに読み直す（見ている最中のタブは読み直さない＝入力中のものを消さない）
//
// 前の版のタブ（{t:'takeover', boot} を送り、より新しい boot を受け取ると退場する）とも話が通じるように、
// 名乗りには boot も入れる。

export const CHANNEL = 'focuscafe-tab'
export const ASK_MS = 500        // 裏で開いたタブが「使っているタブ」の返事を待つ時間
export const PING_MS = 20000     // 本体へ「開いている」と知らせる間隔

// 待機中のタブの表示（何もしなくてよいと分かる短い文）
export const STANDBY_TITLE = '待機中です（何もしなくて大丈夫です）'
export const STANDBY_BODY = 'ほかのタブでアプリを使っています。このタブは閉じてもかまいません。このタブに戻るかクリックすると、最新の状態に読み直して使えます。'

export function initialState() {
  return { mode: 'deciding', id: null, claim: null, refreshSeen: null, reloadPending: false, reloading: false }
}

// 名乗り a は b より新しいか（時刻 → id の順に比べる）
export function newerClaim(a, b) {
  if (!b) return true
  if (a.at !== b.at) return a.at > b.at
  return String(a.id) > String(b.id)
}

// 受け取った名乗り（前の版の {t:'takeover', boot} も読む）。名乗りでなければ null
export function readClaim(data) {
  if (!data || typeof data !== 'object' || data.t !== 'takeover') return null
  const at = Number(data.at ?? data.boot)
  if (!Number.isFinite(at)) return null
  return { at, id: data.id == null ? '' : String(data.id) }
}

// 状態と出来事から、次の状態とやること（actions）を決める。
// actions: 'claim'（名乗りを送る）・'ask'（使っているタブを聞く）・'here'（使っていると答える）・
//          'mount'（画面を動かす）・'standby'（待機に回る）・'reload'（読み直す）
export function step(state, ev) {
  const s = { ...state }
  const claimNow = () => {
    s.mode = 'active'
    s.claim = { at: ev.now, id: ev.id ?? s.id ?? '' }
    return { state: s, actions: ['claim', 'mount'] }
  }
  switch (ev.type) {
    case 'start':
      s.id = ev.id
      if (ev.visible) return claimNow()
      return { state: s, actions: ['ask'] }
    case 'ask-timeout':
      if (s.mode !== 'deciding') return { state: s, actions: [] }
      return claimNow()
    case 'message': {
      const d = ev.data
      const other = readClaim(d)
      if (other) {
        if (s.mode === 'deciding') { s.mode = 'standby'; return { state: s, actions: ['standby'] } }
        if (s.mode !== 'active') return { state: s, actions: [] }
        if (newerClaim(other, s.claim)) { s.mode = 'standby'; return { state: s, actions: ['standby'] } }
        // 自分より古い名乗り（同時に開いた・前の版のタブ）：自分の名乗りを送り直して、相手に待機してもらう
        return { state: s, actions: ['claim'] }
      }
      const t = d && typeof d === 'object' ? d.t : null
      if (t === 'who' && s.mode === 'active') return { state: s, actions: ['here'] }
      if (t === 'here' && s.mode === 'deciding') { s.mode = 'standby'; return { state: s, actions: ['standby'] } }
      return { state: s, actions: [] }
    }
    case 'return':   // 本人がこのタブに戻った（見えるようになった・クリックした）
      if (!ev.visible || s.reloading) return { state: s, actions: [] }
      if (s.mode === 'standby' || (s.mode === 'active' && s.reloadPending)) {
        s.reloading = true
        return { state: s, actions: ['reload'] }
      }
      return { state: s, actions: [] }
    case 'ping': {   // 本体の返事。refresh が変わった＝起動役が「最新にして」と頼んだ
      const r = ev.refresh
      if (typeof r !== 'number') return { state: s, actions: [] }
      if (s.refreshSeen != null && r !== s.refreshSeen && !ev.visible && s.mode === 'active') s.reloadPending = true
      s.refreshSeen = r
      return { state: s, actions: [] }
    }
    default:
      return { state: s, actions: [] }
  }
}

// PC のブラウザで開いたときだけ本体へ知らせる（スマホ・iPad の Tailscale 経由のタブは数えない）
export function isLocalHost(hostname) {
  return hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '[::1]'
}

// 知らせの本文：このタブの画面の番号（location.port。番号が無い・読めないときは null）
export function pingBody(port) {
  const n = Number(port)
  return { port: Number.isInteger(n) && n > 0 && n <= 65535 ? n : null }
}

// ブラウザでの組み立て（main.jsx から1回だけ呼ぶ）。onActive：画面を動かす／onStandby：待機の表示にする
export function startTabGuard({ onActive, onStandby }) {
  const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
  const visible = () => document.visibilityState === 'visible'
  let state = initialState()
  let askTimer = null
  const bc = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel(CHANNEL)

  const run = (ev) => {
    const r = step(state, ev)
    state = r.state
    for (const a of r.actions) {
      if (a === 'claim') bc?.postMessage({ t: 'takeover', boot: state.claim.at, at: state.claim.at, id: state.claim.id })
      else if (a === 'ask') {
        bc?.postMessage({ t: 'who' })
        askTimer = setTimeout(() => run({ type: 'ask-timeout', now: Date.now() }), ASK_MS)
      } else if (a === 'here') bc?.postMessage({ t: 'here' })
      else if (a === 'mount') onActive()
      else if (a === 'standby') { clearTimeout(askTimer); onStandby() }
      else if (a === 'reload') window.location.reload()
    }
  }

  if (bc) {
    bc.onmessage = (e) => run({ type: 'message', data: e.data })
    const back = () => run({ type: 'return', visible: visible() })
    document.addEventListener('visibilitychange', back)
    window.addEventListener('focus', back)
    document.addEventListener('pointerdown', back, true)
    run({ type: 'start', visible: visible(), now: Date.now(), id })
  } else {
    // BroadcastChannel の無いブラウザ：見張りはせず、そのまま使う
    state = { ...state, mode: 'active' }
    onActive()
  }

  if (isLocalHost(window.location.hostname)) {
    const ping = () => {
      fetch('/api/tab/ping', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(pingBody(window.location.port)),
      })
        .then((res) => (res.ok ? res.json() : null))
        .then((j) => { if (j) run({ type: 'ping', refresh: j.refresh, visible: visible() }) })
        .catch(() => { /* 本体が止まっている間は知らせない（起動役は「タブなし」とみなす） */ })
    }
    ping()
    setInterval(ping, PING_MS)
    // 見えるようになったらすぐ知らせる（裏の間はブラウザが間引くため、本体の再起動のあとに早く気づいてもらう）
    document.addEventListener('visibilitychange', () => { if (visible()) ping() })
  }
}
