// 「その他」タブ：まとまりごとのウィジェット（soft/MoreDash.jsx）。押すとその画面が開く
// （左上「‹ その他」とブラウザの戻る・Esc で戻れる）。
// ここは画面の一覧（MORE_PAGES：名前と中身）と、ウィジェットに出す状態の読み込みを担当する。
import { useGateStatus, usePresenceConfig } from '../lib/sharedPoll.js'
import EditPanel from '../views/EditPanel.jsx'
import HabitPanel from './HabitPanel.jsx'
import JobIos from './JobIos.jsx'
import LockIos from './LockIos.jsx'
import PresenceIos from './PresenceIos.jsx'
import RoulettePage from './RoulettePage.jsx'
import ScheduleEditor from './ScheduleEditor.jsx'
import MoreDash from './soft/MoreDash.jsx'

// id → 画面名（IosShell の見出しと戻るラベル）と中身（render。p = { settings, onSettingsChange, showToast }）
// 設定（settings）は環境音を止めないよう IosShell が常にマウントしておくので render を持たない
export const MORE_PAGES = {
  job: { label: '就活', render: (p) => <JobIos showToast={p.showToast} /> },
  lock: { label: '制限', render: (p) => <LockIos showToast={p.showToast} /> },
  presence: { label: '在席判定・カメラ', render: (p) => <PresenceIos showToast={p.showToast} /> },
  gate: { label: '制限の設定', render: (p) => <HabitPanel {...p} part="gate" /> },
  gameblock: { label: 'ゲームブロック', render: (p) => <EditPanel {...p} only="gameblock" /> },
  habits: { label: '習慣', render: (p) => <HabitPanel {...p} part="habits" /> },
  roulette: { label: 'ルーレット項目', render: (p) => <RoulettePage showToast={p.showToast} /> },
  refresh: { label: '気分転換の候補', render: (p) => <EditPanel {...p} only="refresh" /> },
  timetable: { label: '時間割', render: (p) => <ScheduleEditor showToast={p.showToast} /> },
  goals: { label: '目標の日付', render: (p) => <EditPanel {...p} only="goals" /> },
  routine: { label: '勉強できる時間帯', render: (p) => <EditPanel {...p} only="routine" /> },
  duration: { label: '勉強1回の長さ', render: (p) => <EditPanel {...p} only="duration" /> },
  bgurl: { label: '背景画像のURL', render: (p) => <EditPanel {...p} only="bgurl" /> },
  settings: { label: '設定' },
}

function MoreIos({ onOpen, settings, onKbHelp }) {
  // 右端の「ロック中／オン」などの表示用（制限の状態・カメラの設定はアプリ全体で 1 つの読み込み：lib/sharedPoll.js）
  const gate = useGateStatus()
  const cam = usePresenceConfig()
  return <MoreDash gate={gate} cam={cam} settings={settings} onOpen={onOpen} onKbHelp={onKbHelp} />
}

export default MoreIos
