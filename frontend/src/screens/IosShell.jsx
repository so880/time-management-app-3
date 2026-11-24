// iOS 風シェル（iPhone 標準アプリの設計を手本にしている）
//
// 方針（初めて使う人が説明なしで分かること）
// - 下のタブは 5 つだけ（ホーム／今日／カレンダー／マネー／その他）。位置は固定、ドラッグや📌入替はしない
// - それ以外の画面は「その他」の一覧から開く。開いた画面は必ず左上に「‹ 戻る」があり、
//   ブラウザの「戻る」ボタン・Esc キーでも戻れる（history を積む）
// - 同じタブをもう一度押すと、その画面の先頭（初期状態）に戻る（iPhone の挙動）
// - 集中モード・ふりかえり・SOS の間はタブを隠して没入（従来どおり）
// - 設定タブは非表示でもマウントしたまま（環境音の再生を止めないため）。習慣の通知も常時動かす（useHabitNotifier）
import { useCallback, useEffect, useRef, useState } from 'react'
import { useHabitNotifier } from '../lib/useHabitNotifier.js'
import Active from '../fullscreen/Active.jsx'
import Review from '../fullscreen/Review.jsx'
import Sos from '../fullscreen/Sos.jsx'
import MoneyIos from './money/MoneyIos.jsx'
import HomeIos from './home/HomeIos.jsx'
import CalendarTab from './calendar/CalendarTab.jsx'
import LifeIos from './today/LifeIos.jsx'
import MoreIos, { MORE_PAGES } from './more/MoreIos.jsx'
import SettingsIos from './settings/SettingsIos.jsx'
import SoftTabBar from './SoftTabBar.jsx'
import { base } from './home/icons.jsx'
import { SubHeader } from './shared/parts.jsx'

// ---- タブバー用アイコン（線画 SVG。SF Symbols 風。選択中は色だけ青に変わる＝ CSS）。共通の属性は home/icons.jsx の base（線だけ少し細く） ----
const TAB_SVG = { ...base, strokeWidth: 1.7 }
const HomeIcon = () => (
  <svg {...TAB_SVG}>
    <path d="M3.5 10.5 12 3.5l8.5 7" />
    <path d="M5.5 9v11.5h4.5v-6h4v6h4.5V9" />
  </svg>
)
const DayIcon = () => (
  <svg {...TAB_SVG}>
    <rect x="3.5" y="5" width="17" height="15.5" rx="3" />
    <path d="M3.5 9.5h17M8 2.8V6M16 2.8V6" />
    <path d="M12 12.5v3.5h3" />
  </svg>
)
const MonthIcon = () => (
  <svg {...TAB_SVG}>
    <rect x="3.5" y="5" width="17" height="15.5" rx="3" />
    <path d="M3.5 9.5h17M8 2.8V6M16 2.8V6" />
    <path d="M7.5 13h2M11 13h2M14.5 13h2M7.5 16.5h2M11 16.5h2" />
  </svg>
)
const YenIcon = () => (
  <svg {...TAB_SVG}>
    <circle cx="12" cy="12" r="8.8" />
    <path d="M8.8 7.5 12 12l3.2-4.5M12 12v5M9.3 13.2h5.4M9.3 15.3h5.4" />
  </svg>
)
const MoreIcon = () => (
  <svg {...TAB_SVG}>
    <circle cx="12" cy="12" r="8.8" />
    <circle cx="8" cy="12" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="12" cy="12" r="1.1" fill="currentColor" stroke="none" />
    <circle cx="16" cy="12" r="1.1" fill="currentColor" stroke="none" />
  </svg>
)
// タブは 5 つ固定。名前は「中身がそのまま分かる言葉」。下のタブバーは Safari 風の浮いたバー（SoftTabBar）
const TABS = [
  { id: 'home', label: 'ホーム', Icon: HomeIcon },
  { id: 'life', label: '今日', Icon: DayIcon },
  { id: 'cal', label: 'カレンダー', Icon: MonthIcon },
  { id: 'money', label: 'マネー', Icon: YenIcon },
  { id: 'more', label: 'その他', Icon: MoreIcon },
]

function initialTab() {
  if (typeof window === 'undefined') return 'home'
  const t = new URLSearchParams(window.location.search).get('tab')
  return TABS.some((x) => x.id === t) ? t : 'home'
}

function IosShell({ settings, state, logs, compactMode, setCompactMode,
                    onSettingsChange, onStateChange, onLogsChanged, showToast }) {
  // ?tab=life などで最初に開くタブを選べる（確認用。無ければホーム）
  const [tab, setTab] = useState(initialTab)
  // 同じタブをもう一度押したときだけ +1 → 子画面が初期状態（先頭・今日）に戻る
  const [resetTicks, setResetTicks] = useState({})
  // 🗓 カレンダーで日付をタップ → 「今日」タブでその日を開く
  const [lifeJump, setLifeJump] = useState({ date: null, tick: 0 })
  // その他から開いた画面のスタック（['job', 'presence', ...]）。history と同期する
  const [stack, setStack] = useState([])
  const [kbHelp, setKbHelp] = useState(false)
  useHabitNotifier(settings)   // 🔁 習慣の開始通知（画面には何も出さない。どのタブでも動く）
  const tabRef = useRef(tab)
  const stackRef = useRef([])
  stackRef.current = stack

  const page = state.page ?? 'dashboard'
  const inFlow = page !== 'dashboard' // 集中モード・ふりかえり・SOS 中はタブより優先

  // ◐ テーマ（黒／白）：設定 ui_theme を html[data-theme] に反映（CSS 変数で色が変わる）
  useEffect(() => {
    const t = settings?.ui_theme === 'light' ? 'light' : 'dark'
    document.documentElement.dataset.theme = t
  }, [settings?.ui_theme])

  // ---- 画面スタック（ブラウザの戻る・Esc と同期） ----
  // F23：ページ全体はスクロールしない（.tab-pane の中だけ）ので、先頭へ戻すのも表示中の .tab-pane
  const scrollTop = () => {
    window.scrollTo({ top: 0 })
    document.querySelectorAll('.tab-pane:not([hidden]), .fit-body, .fit-scroll').forEach((el) => { el.scrollTop = 0 })
  }
  const push = useCallback((id) => {
    if (!MORE_PAGES[id]) return
    const next = [...stackRef.current, id]
    setStack(next)
    try { window.history.pushState({ fcStack: next.length }, '') } catch { /* 無視 */ }
    scrollTop()
  }, [])
  const pop = useCallback(() => {
    if (stackRef.current.length === 0) return
    // history に積んであれば back() → popstate で縮める。無ければ直接縮める
    if (window.history.state && window.history.state.fcStack === stackRef.current.length) {
      window.history.back()
    } else {
      setStack((s) => s.slice(0, -1))
    }
  }, [])
  useEffect(() => {
    const onPop = (e) => {
      const depth = (e.state && typeof e.state.fcStack === 'number') ? e.state.fcStack : 0
      setStack((s) => (s.length > depth ? s.slice(0, depth) : s))
      scrollTop()
    }
    window.addEventListener('popstate', onPop)
    try { window.history.replaceState({ fcStack: 0 }, '') } catch { /* 無視 */ }
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  const selectTab = useCallback((id) => {
    if (tabRef.current === id && stackRef.current.length === 0) {
      // 同じタブをもう一度 → 先頭・初期状態へ（iPhone と同じ）
      setResetTicks((t) => ({ ...t, [id]: (t[id] ?? 0) + 1 }))
    }
    setTab(id)
    tabRef.current = id
    if (stackRef.current.length > 0) {
      setStack([])
      try { window.history.replaceState({ fcStack: 0 }, '') } catch { /* 無視 */ }
    }
    scrollTop()
  }, [])

  // ホームなどから「その他の画面」を直接開く（例：制限チップ → 制限画面）
  const openPage = useCallback((id) => {
    if (TABS.some((t) => t.id === id)) { selectTab(id); return }
    if (tabRef.current !== 'more') { setTab('more'); tabRef.current = 'more' }
    setStack([])
    try { window.history.replaceState({ fcStack: 0 }, '') } catch { /* 無視 */ }
    push(id)
  }, [push, selectTab])

  // 🗓 カレンダーで日付を押す → 「今日」タブでその日を開く（タブの切り替えは selectTab と同じ）
  const openDay = useCallback((d) => {
    setLifeJump((j) => ({ date: d, tick: j.tick + 1 }))
    selectTab('life')
  }, [selectTab])

  // ---- ⌨️ キーボード：1〜5=タブ / ?=ヘルプ / Esc=戻る・閉じる / ←→・T は表示中のタブへ ----
  useEffect(() => {
    const onKey = (e) => {
      const el = e.target
      const typing = el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA'
        || el.tagName === 'SELECT' || el.isContentEditable)
      if (typing || e.ctrlKey || e.metaKey || e.altKey) return
      if (e.key === '?') { setKbHelp((v) => !v); return }
      if (e.key === 'Escape') {
        if (kbHelp) { setKbHelp(false); return }
        if (stackRef.current.length > 0) pop()
        return
      }
      const n = parseInt(e.key, 10)
      if (n >= 1 && n <= TABS.length) { selectTab(TABS[n - 1].id); return }
      if (['ArrowLeft', 'ArrowRight', 't', 'T'].includes(e.key)) {
        window.dispatchEvent(new CustomEvent('fc-key', { detail: { key: e.key, tab: tabRef.current } }))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [kbHelp, pop, selectTab])

  // ---- その他 › 各画面の中身（MoreIos.jsx の MORE_PAGES[id].render） ----
  const renderSub = (id) => MORE_PAGES[id]?.render?.({ settings, onSettingsChange, showToast }) ?? null
  const top = stack[stack.length - 1] || null
  const backLabel = stack.length > 1 ? (MORE_PAGES[stack[stack.length - 2]]?.label ?? '戻る') : 'その他'

  return (
    <div className="ios-shell soft-nav">
      <div className="ios-content">
        {inFlow && (
          <div key={page} className="page-anim tab-pane">
            {page === 'active' ? (
              <Active state={state} compactMode={compactMode} showToast={showToast}
                      setCompactMode={setCompactMode} onStateChange={onStateChange} />
            ) : page === 'review' ? (
              <Review state={state} onStateChange={onStateChange} onLogsChanged={onLogsChanged} showToast={showToast} />
            ) : (
              <Sos state={state} onStateChange={onStateChange} showToast={showToast} />
            )}
          </div>
        )}

        {/* 各タブ：非表示でもマウントしたまま（入力途中・スクロール位置を保つ）。
            同じタブをもう一度押したときだけ key が変わり初期状態へ */}
        <div className="tab-pane" hidden={inFlow || tab !== 'home'}>
          <HomeIos key={`h${resetTicks.home ?? 0}`}
                   settings={settings} state={state} logs={logs}
                   onStateChange={onStateChange} onSettingsChange={onSettingsChange}
                   resetTick={resetTicks.home ?? 0} showToast={showToast}
                   onOpenPage={openPage} />
        </div>
        <div className="tab-pane" hidden={inFlow || tab !== 'life'}>
          <LifeIos key={`l${resetTicks.life ?? 0}`}
                   settings={settings} onSettingsChange={onSettingsChange} showToast={showToast}
                   resetTick={resetTicks.life ?? 0}
                   jumpDate={lifeJump.date} jumpTick={lifeJump.tick} />
        </div>
        <div className="tab-pane" hidden={inFlow || tab !== 'cal'}>
          <CalendarTab key={`c${resetTicks.cal ?? 0}`}
                       settings={settings} onSettingsChange={onSettingsChange} showToast={showToast}
                       onOpenDay={openDay} />
        </div>
        <div className="tab-pane" hidden={inFlow || tab !== 'money'}>
          <MoneyIos key={`m${resetTicks.money ?? 0}`}
                    settings={settings} onSettingsChange={onSettingsChange} showToast={showToast}
                    resetTick={resetTicks.money ?? 0} />
        </div>

        {/* その他：一覧 ⇄ 各画面（スタック）。設定（環境音）は止めないため常時マウント（表示だけ切替） */}
        <div className="tab-pane osf-pane" hidden={inFlow || tab !== 'more'}>
          <div className="osf-side" hidden={stack.length > 0}>
            <MoreIos onOpen={push} settings={settings} onKbHelp={() => setKbHelp(true)} />
          </div>
          <div className="osf-detail" hidden={!top}>
            {top && top !== 'settings' && (
              <div key={`${top}-${stack.length}`} className="page-anim sub-page sft sft-sub">
                <SubHeader title={MORE_PAGES[top]?.label ?? ''} backLabel={backLabel} onBack={pop} />
                {renderSub(top)}
              </div>
            )}
            <div hidden={top !== 'settings'} className="sub-page sft sft-sub">
              {top === 'settings' && <SubHeader title="設定" backLabel={backLabel} onBack={pop} />}
              <SettingsIos settings={settings} logs={logs}
                           onSettingsChange={onSettingsChange} onStateChange={onStateChange}
                           onLogsChanged={onLogsChanged} showToast={showToast} />
            </div>
          </div>
        </div>
      </div>

      {kbHelp && (
        <div className="kb-help" onClick={() => setKbHelp(false)} role="dialog" aria-modal="true" aria-label="キーボード操作">
          <div className="kb-help-box" onClick={(e) => e.stopPropagation()}>
            <div className="w-label">⌨️ キーボード操作</div>
            <div className="kb-row"><kbd>1</kbd>〜<kbd>5</kbd> タブ切替（ホーム／今日／カレンダー／マネー／その他）</div>
            <div className="kb-row"><kbd>←</kbd><kbd>→</kbd> 今日＝前日/翌日・カレンダー＝前月/翌月</div>
            <div className="kb-row"><kbd>T</kbd> 今日（今月）へ戻る</div>
            <div className="kb-row"><kbd>Esc</kbd> 前の画面へ戻る／このヘルプを閉じる　<kbd>?</kbd> このヘルプ</div>
            <div className="caption u-mt6">入力欄にカーソルがあるときは無効（普通に文字が打てます）</div>
          </div>
        </div>
      )}

      {!inFlow && <SoftTabBar tabs={TABS} tab={tab} onSelect={selectTab} />}
    </div>
  )
}

export default IosShell
