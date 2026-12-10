// アプリ本体：初期化 → 背景 → iOS風シェル → 画面ルーティング
// 画面は iOS 風シェル（IosShell：下のタブ5つ＋その他）だけ。全画面（DaySetup/HabitLock）はそのまま。
import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from './api.js'
import ConfirmHost from './components/ConfirmHost.jsx'
import IosShell from './screens/IosShell.jsx'
import PhoneHome from './screens/phone/PhoneHome.jsx'
import { PHONE_MAX_WIDTH, pickView, VIEW_KEY } from './lib/phoneView.js'
import { useMedia } from './lib/useMedia.js'
import { usePolling } from './lib/usePolling.js'
import DaySetup from './fullscreen/DaySetup.jsx'
import HabitLock from './fullscreen/HabitLock.jsx'
import { UxScreen } from './lib/uxlog.js'

// 本体に繋がらないときのお知らせ（どの画面でも同じものを 1 つだけ出す）
// remote（スマホ・iPad から Tailscale 経由）のときは、PC が止まっている・Tailscale が切れている案内
function NetBanner({ remote }) {
  return (
    <div className="net-banner" role="alert">
      {remote
        ? '⚠️ PC に接続できていません。PC が起動しているか、スマホの Tailscale がオンか確認してください（PC が止まっているときは Apps Script のスマホのページを使ってください）'
        : '⚠️ サーバーに接続できていません。start_all.bat が動いているか確認してください（復帰すると自動で消えます）'}
    </div>
  )
}

// 本人が選んだ画面（スマホのホーム／PC と同じ画面）。読めない・書けないブラウザ（プライベートなど）でも動く
function readSavedView() {
  try { return window.localStorage.getItem(VIEW_KEY) || '' } catch { return '' }
}
function writeSavedView(v) {
  try { window.localStorage.setItem(VIEW_KEY, v) } catch { /* 保存できなくても、この画面の間は切り替わる */ }
}

// スマホ・iPad から今までの画面を開いたときの小さな案内（できる操作が PC より少ないことと、スマホのホームへの切り替え）
function RemoteNote({ onPhone }) {
  return (
    <div className="remote-note sft" role="note">
      <span>スマホ・iPad からは見ることと一部の操作だけです</span>
      <button type="button" className="sft-pill text sm" onClick={onPhone}>スマホのホーム</button>
    </div>
  )
}

function App() {
  const [settings, setSettings] = useState(null)
  const [state, setState] = useState(null)
  const [logs, setLogs] = useState([])
  const [error, setError] = useState(null)
  const [compactMode, setCompactMode] = useState(false)
  const [toast, setToast] = useState(null)
  const [netDown, setNetDown] = useState(false)  // ⚠️ バックエンドに繋がらない状態
  // 起動時の「今日の必須」入力画面（null=未確認、done=false なら全画面で出す）
  const [daySetup, setDaySetup] = useState(null)
  const [setupForced, setSetupForced] = useState(false)  // ?daysetup=1 で開いた画面を確定したら閉じる
  // 習慣の時間帯の全画面ロック（habit が入っていれば表示。30秒ごと＋操作後に再取得）
  const [habitNow, setHabitNow] = useState(null)
  // スマホ・iPad から Tailscale 経由で開いたか（GET /api/remote/info。読めなければ PC の中として扱う）
  const [remote, setRemote] = useState(null)
  const [savedView, setSavedView] = useState(readSavedView)
  const narrow = useMedia(`(max-width: ${PHONE_MAX_WIDTH - 1}px)`)

  // 前のトーストのタイマーは消してから出す（続けて出したとき、新しい方が早く消えないように）
  const toastTimer = useRef(null)
  const showToast = useCallback((msg) => {
    setToast(msg)
    clearTimeout(toastTimer.current)
    toastTimer.current = setTimeout(() => setToast(null), 2500)
  }, [])

  // 初期化（設定・今日の状態・記録を読む。日付が変わったあとの今日の値は本体がその場で当てはめる）。失敗したら理由を出す
  useEffect(() => {
    Promise.all([api.getSettings(), api.getState(), api.getLogs()])
      .then(([s, st, lg]) => {
        setSettings(s)
        setState(st)
        setLogs(lg)
      })
      .catch((e) => setError(e.message))
    api.getRemoteInfo().then((r) => setRemote(!!r?.remote)).catch(() => setRemote(false))
  }, [])

  // 小窓・iPhone・別タブからの記録を、リロードなしで画面に反映する：
  // すぐ1回＋30秒ごと＋ウィンドウをアクティブにしたとき・画面が見えたときに state と記録を取り直す
  // （日付が変わったら「今日の必須」入力画面が出るよう day_setup も取り直す。読めなければ入力画面は出さずに進む）
  usePolling(() => {
    api.getState().then(setState).catch(() => {})
    api.getLogs().then(setLogs).catch(() => {})
    api.getDaySetup().then(setDaySetup).catch(() => setDaySetup((d) => d ?? { done: true }))
    api.getCurrentHabit().then(setHabitNow).catch(() => {})
  }, 30000, [], { refreshOn: ['focus'], onVisible: true })

  // 集中モード（page=active）の間は、今日の状態を 1.5 秒ごとに読み直す：
  // スマホの「PC の計測を止めて記録」や別のタブで終えたとき、経過時間の表示を約1秒で止めて元の画面へ戻すため
  // （30秒ごとの読み込みだけだと、止まったあとも最大30秒数え続けていた）
  const focusActive = state?.page === 'active'
  usePolling((isAlive) => {
    if (!focusActive) return
    api.getState().then((st) => { if (isAlive()) setState(st) }).catch(() => {})
  }, 1500, [focusActive])

  // API通信の生死をバナーで見えるようにする（api.js が投げるイベントを拾う）
  useEffect(() => {
    const down = () => setNetDown(true)
    const up = () => setNetDown(false)
    window.addEventListener('fc-net-down', down)
    window.addEventListener('fc-net-up', up)
    return () => {
      window.removeEventListener('fc-net-down', down)
      window.removeEventListener('fc-net-up', up)
    }
  }, [])

  const reloadLogs = useCallback(() => {
    api.getLogs().then(setLogs).catch(() => {})
  }, [])

  const refreshHabitNow = useCallback(() => {
    api.getCurrentHabit().then(setHabitNow).catch(() => {})
    api.getState().then(setState).catch(() => {})
    window.dispatchEvent(new Event('fc-todo-changed'))
  }, [])

  // 小窓の計測が止まったら（規定時間で習慣が自動完了しているかもしれない）すぐ読み直す（lib/widgetStatus.js が出す）
  useEffect(() => {
    window.addEventListener('fc-widget-stopped', refreshHabitNow)
    return () => window.removeEventListener('fc-widget-stopped', refreshHabitNow)
  }, [refreshHabitNow])

  // 「今日を始める」を押したあと：やること系ウィジェットに再取得を促す
  const finishDaySetup = useCallback((r) => {
    setDaySetup(r)
    setSetupForced(true)
    api.getState().then(setState).catch(() => {})
    window.dispatchEvent(new Event('fc-todo-changed'))
  }, [])

  // 同じブラウザでアプリを使うタブは1枚だけ：main.jsx と lib/tabGuard.js が決める（待機中のタブではこの App は動かない）

  // 背景（設定 bg_mode：カフェ画像／アップロード画像／黒画面）
  useEffect(() => {
    if (!settings) return
    const mode = settings.bg_mode ?? 'カフェ画像'
    const body = document.body
    if (mode === '黒画面') {
      body.style.backgroundImage = 'none'
      body.style.backgroundColor = 'var(--body-bg-black)'
    } else if (mode === 'アップロード画像' && settings.bg_current_file) {
      body.style.backgroundImage =
        `url('/bg/${encodeURIComponent(settings.bg_current_file)}')`
      body.style.backgroundColor = 'var(--body-bg-photo)'
    } else {
      body.style.backgroundImage = `url('${settings.bg_url ?? ''}')`
      body.style.backgroundColor = 'var(--body-bg-photo)'
    }
  }, [settings])

  // テーマ（黒／白）：設定 ui_theme を html[data-theme] に（CSS 変数で色が変わる。どの画面でもここだけで決める）
  const uiTheme = settings?.ui_theme
  useEffect(() => {
    document.documentElement.dataset.theme = uiTheme === 'light' ? 'light' : 'dark'
  }, [uiTheme])

  // リキッドグラス（=iOS風UI）のクラス（styles/base.css の body.liquid-glass 系が使う。従来レイアウト廃止で常に付ける）
  useEffect(() => {
    document.body.classList.add('liquid-glass')
  }, [])

  if (error) {
    return (
      <div className="app-boot">
        <h1>☕ Focus &amp; Cafe Roulette</h1>
        <p className="app-boot-error">
          バックエンドに接続できません：{error}<br />
          start_all.bat を実行してください。
        </p>
      </div>
    )
  }
  if (!settings || !state || daySetup === null || remote === null) {
    return <div className="app-boot">読み込み中…</div>
  }

  const chooseView = (v) => { writeSavedView(v); setSavedView(v) }
  const view = pickView({ remote, width: narrow ? PHONE_MAX_WIDTH - 1 : PHONE_MAX_WIDTH,
    query: window.location.search, saved: savedView })
  if (view === 'phone') {
    // スマホのホーム：今日の必須の入力・習慣の全画面ロックは出さない（どちらも PC の前でする操作）
    return (
      <>
        <PhoneHome showToast={showToast} onFullView={() => chooseView('full')} />
        <UxScreen part="base" name="phone" />
        <ConfirmHost />
        {toast && <div className="toast" role="status">{toast}</div>}
        {netDown && <NetBanner remote={remote} />}
      </>
    )
  }

  // その日に初めて開いたとき：今日の必須を決めるまでアプリは使えない（空でも確定できる）
  // URL に ?daysetup=1 を付けると確定済みでももう一度この画面を開ける（見直し・やり直し用）
  // 習慣の時間帯（未完了。着手は未完了）：全画面でロック。小窓で開始 だけできる
  const forceSetup = new URLSearchParams(window.location.search).get('daysetup') === '1'
  let screen
  // スマホ・iPad からは、今日の必須の入力・習慣の全画面ロックを出さない（どちらも PC の前でする操作。本体も遠くからの書き込みを断る）
  if (!remote && (!daySetup.done || (forceSetup && !setupForced))) {
    screen = <DaySetup key={daySetup.date} setup={daySetup} onDone={finishDaySetup} showToast={showToast} />
  } else if (!remote && habitNow?.habit) {
    screen = <HabitLock key={habitNow.habit.id} info={habitNow} onChanged={refreshHabitNow} showToast={showToast} />
  } else {
    screen = (
      <IosShell
        settings={settings} state={state} logs={logs}
        compactMode={compactMode} setCompactMode={setCompactMode}
        onSettingsChange={setSettings} onStateChange={setState}
        onLogsChanged={reloadLogs} showToast={showToast}
      />
    )
  }

  return (
    <>
      {screen}
      <UxScreen part="base" name={screen.type === DaySetup ? 'daysetup' : screen.type === HabitLock ? 'habitlock' : null} />
      {remote && <RemoteNote onPhone={() => chooseView('phone')} />}
      <ConfirmHost />
      {toast && <div className="toast" role="status">{toast}</div>}
      {netDown && <NetBanner remote={remote} />}
    </>
  )
}

export default App
