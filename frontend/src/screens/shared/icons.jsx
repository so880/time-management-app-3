// ホーム以外のタブで使う線のアイコン。ホームのアイコン（screens/home/icons.jsx）と同じ描き方
// 画面の部品には絵文字を使わない（docs/DESIGN.md）
export {
  IconCheck, IconChevronDown, IconChevronRight, IconDice, IconLock, IconLockOpen, IconPlay, IconPlus,
  IconSparkles, IconWindow, IconXmark,
} from '../home/icons.jsx'
import { base } from '../home/icons.jsx'

export const IconChevronLeft = (p) => <svg {...base} {...p}><path d="M14.5 6l-6 6 6 6" /></svg>
export const IconEllipsis = (p) => (
  <svg {...base} {...p}>
    <circle cx="6" cy="12" r="1.5" fill="currentColor" stroke="none" />
    <circle cx="12" cy="12" r="1.5" fill="currentColor" stroke="none" />
    <circle cx="18" cy="12" r="1.5" fill="currentColor" stroke="none" />
  </svg>
)
export const IconCalendar = (p) => (
  <svg {...base} {...p}><rect x="3.5" y="5" width="17" height="15.5" rx="3" /><path d="M3.5 9.5h17M8 2.8V6M16 2.8V6" /></svg>
)
export const IconList = (p) => (
  <svg {...base} {...p}><path d="M9 6.5h11M9 12h11M9 17.5h11" /><circle cx="4.5" cy="6.5" r="1" fill="currentColor" /><circle cx="4.5" cy="12" r="1" fill="currentColor" /><circle cx="4.5" cy="17.5" r="1" fill="currentColor" /></svg>
)
export const IconChart = (p) => <svg {...base} {...p}><path d="M4 20h16" /><path d="M7 16.5V11M12 16.5V6.5M17 16.5V13" /></svg>
export const IconTimeline = (p) => <svg {...base} {...p}><path d="M4 7h9M8 12h11M5 17h7" /></svg>
export const IconCopy = (p) => <svg {...base} {...p}><rect x="8.5" y="8.5" width="11" height="11" rx="2.5" /><path d="M15.5 8.5V6a1.5 1.5 0 0 0-1.5-1.5H6A1.5 1.5 0 0 0 4.5 6v8A1.5 1.5 0 0 0 6 15.5h2.5" /></svg>
export const IconCloud = (p) => <svg {...base} {...p}><path d="M7.5 18.5h10a4 4 0 0 0 .4-8 6 6 0 0 0-11.5 1.6A3.3 3.3 0 0 0 7.5 18.5z" /></svg>
export const IconTrash = (p) => <svg {...base} {...p}><path d="M4.5 7h15M9.5 7V5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2M6.5 7l.9 12a1.5 1.5 0 0 0 1.5 1.4h6.2a1.5 1.5 0 0 0 1.5-1.4l.9-12" /></svg>
export const IconTag = (p) => <svg {...base} {...p}><path d="M3.5 12.2V4.5a1 1 0 0 1 1-1h7.7l8.3 8.3-8.7 8.7z" /><circle cx="8" cy="8" r="1.4" /></svg>
export const IconMail = (p) => <svg {...base} {...p}><rect x="3.5" y="5.5" width="17" height="13" rx="2.5" /><path d="M4 7l8 6 8-6" /></svg>
export const IconDownload = (p) => <svg {...base} {...p}><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14" /></svg>
export const IconBox = (p) => <svg {...base} {...p}><path d="M4 7.5 12 4l8 3.5v9L12 20l-8-3.5z" /><path d="M4 7.5 12 11l8-3.5M12 11v9" /></svg>
export const IconDoc = (p) => <svg {...base} {...p}><path d="M6.5 3.5h7l4 4v13h-11z" /><path d="M13.5 3.5v4h4M9 12.5h6M9 16h6" /></svg>
export const IconTray = (p) => <svg {...base} {...p}><path d="M3.5 13.5 6 5.5h12l2.5 8v5h-17z" /><path d="M3.5 13.5h5l1 2h5l1-2h5" /></svg>
export const IconArrowUp = (p) => <svg {...base} {...p}><path d="M12 19V5M6 11l6-6 6 6" /></svg>
export const IconArrowDown = (p) => <svg {...base} {...p}><path d="M12 5v14M6 13l6 6 6-6" /></svg>
export const IconYen = (p) => <svg {...base} {...p}><path d="M7 4.5 12 12l5-7.5M12 12v7.5M8 13h8M8 16h8" /></svg>
export const IconInfo = (p) => <svg {...base} {...p}><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5.5M12 7.8v.01" /></svg>
