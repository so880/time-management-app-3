// 下のタブバー：画面の下に浮かぶ丸いバー。真ん中に今のタブ、左右に隣のタブがのぞく
// タブと動き（同じタブをもう一度押すと先頭へ戻る・1〜5 キー）は IosShell.jsx の selectTab のまま
import PeekSwitcher from './home/PeekSwitcher.jsx'

export default function SoftTabBar({ tabs, tab, onSelect }) {
  const items = tabs.map(({ id, label, Icon }) => ({ id, label, icon: <Icon />, onReselect: () => onSelect(id) }))
  return (
    <nav className="hd-softbar read-b" aria-label="メインタブ">
      <PeekSwitcher items={items} value={tab} onChange={onSelect} itemWidth={132} fade={0.16} className="hd-softbar-peek" label="メインタブ" />
    </nav>
  )
}
