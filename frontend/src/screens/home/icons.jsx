// ホームで使う線のアイコン（SF Symbols 風。色は currentColor、大きさは CSS の width/height）
// 画面の部品には絵文字を使わない（docs/DESIGN.md）

// 線のアイコンの共通の属性（screens/shared/icons.jsx も使う）
export const base = {
  viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.8,
  strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true, focusable: 'false',
}

export const IconLock = (p) => (
  <svg {...base} {...p}><rect x="5" y="10.5" width="14" height="10" rx="2.5" /><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3" /></svg>
)
export const IconLockOpen = (p) => (
  <svg {...base} {...p}><rect x="5" y="10.5" width="14" height="10" rx="2.5" /><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 6.8-1.2" /></svg>
)
export const IconPlay = (p) => (
  <svg {...base} {...p}><path d="M8 5.5v13l10.5-6.5z" fill="currentColor" stroke="none" /></svg>
)
export const IconDice = (p) => (
  <svg {...base} {...p}>
    <rect x="4" y="4" width="16" height="16" rx="4" />
    <circle cx="9" cy="9" r="1.2" fill="currentColor" stroke="none" /><circle cx="15" cy="15" r="1.2" fill="currentColor" stroke="none" />
    <circle cx="15" cy="9" r="1.2" fill="currentColor" stroke="none" /><circle cx="9" cy="15" r="1.2" fill="currentColor" stroke="none" />
    <circle cx="12" cy="12" r="1.2" fill="currentColor" stroke="none" />
  </svg>
)
export const IconCheck = (p) => (
  <svg {...base} {...p}><path d="M5.5 12.5l4.2 4.2L18.5 7.8" /></svg>
)
export const IconPlus = (p) => (
  <svg {...base} {...p}><path d="M12 5.5v13M5.5 12h13" /></svg>
)
export const IconXmark = (p) => (
  <svg {...base} {...p}><path d="M6.5 6.5l11 11M17.5 6.5l-11 11" /></svg>
)
export const IconChevronRight = (p) => (
  <svg {...base} {...p}><path d="M9.5 6l6 6-6 6" /></svg>
)
export const IconChevronDown = (p) => (
  <svg {...base} {...p}><path d="M6 9.5l6 6 6-6" /></svg>
)
export const IconStop = (p) => (
  <svg {...base} {...p}><rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor" stroke="none" /></svg>
)
export const IconWindow = (p) => (
  <svg {...base} {...p}><rect x="3.5" y="5" width="17" height="14" rx="2.5" /><path d="M3.5 9h17" /></svg>
)
// まとまりの見出しの印：必須＝今日だけのチェック、習慣＝くり返し、記録＝鉛筆、予定＝カレンダー
export const IconChecklist = (p) => (
  <svg {...base} {...p}><rect x="4.5" y="4.5" width="15" height="15" rx="4" /><path d="M8.5 12.2l2.4 2.4 4.6-4.9" /></svg>
)
export const IconRepeat = (p) => (
  <svg {...base} {...p}><path d="M5 11V9.5A3.5 3.5 0 0 1 8.5 6H18" /><path d="M15.5 3.5L18 6l-2.5 2.5" /><path d="M19 13v1.5a3.5 3.5 0 0 1-3.5 3.5H6" /><path d="M8.5 20.5L6 18l2.5-2.5" /></svg>
)
export const IconPencil = (p) => (
  <svg {...base} {...p}><path d="M14.5 5.5l4 4L9 19H5v-4z" /><path d="M12.5 7.5l4 4" /></svg>
)
export const IconCalendar = (p) => (
  <svg {...base} {...p}><rect x="4" y="5.5" width="16" height="14.5" rx="3" /><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4" /></svg>
)
export const IconSparkles = (p) => (
  <svg {...base} {...p}><path d="M11 4l1.6 4.4L17 10l-4.4 1.6L11 16l-1.6-4.4L5 10l4.4-1.6z" /><path d="M18 15l.7 1.8 1.8.7-1.8.7L18 20l-.7-1.8-1.8-.7 1.8-.7z" /></svg>
)
// シート（表の形。シートのやること・2026-12-03）
export const IconSheet = (p) => (
  <svg {...base} {...p}><rect x="4" y="4.5" width="16" height="15" rx="3" /><path d="M4 9.5h16M4 14.5h16M10 9.5v10" /></svg>
)
