// マネータブの記録の一覧（支出・固定費・欲しい物）。「記録を見る」のシートの中身
import { useState } from 'react'
import { NEED_LABEL, USAGE_LABEL, monthlyOf, subs, wishes, yen } from '../../../money/logic.js'
import { Badge, RecBadge, Stars, aiTag, starText } from '../../../money/parts.jsx'
import { fmtMDJa } from '../../../lib/format.js'
import { Group, Note, Pill, RoundBtn, Row, Segmented } from '../parts.jsx'
import { IconChevronDown, IconChevronLeft, IconChevronRight, IconTrash } from '../icons.jsx'
import { useMoney } from './MoneyContext.js'

// 開閉できる記録の行（押すと下に詳細と操作）
function Item({ open, onToggle, title, sub, amount, extra, children }) {
  return (
    <div className={'msf-item' + (open ? ' open' : '')}>
      <Row onClick={onToggle} aria-expanded={open} title={title} sub={sub}
           right={<>{extra}<span className="msf-amt sft-num">{amount}</span><IconChevronDown className="msf-chev" /></>} />
      {open && <div className="msf-item-body">{children}</div>}
    </div>
  )
}

// 支出 1 件の詳細（内容・カテゴリ・満足感の編集と削除）
function SpendBody({ e }) {
  const { cats, patchEntry, del } = useMoney()
  return (
    <>
      <div className="msf-edit">
        <label>内容<input type="text" defaultValue={e.detail}
                         onBlur={(ev) => { if (ev.target.value !== e.detail) patchEntry(e.id, { detail: ev.target.value }) }} /></label>
        <label>カテゴリ<select value={e.category} onChange={(ev) => patchEntry(e.id, { category: ev.target.value }, true)}>
          {cats.map((c) => <option key={c} value={c}>{c}</option>)}
        </select></label>
        <span className="msf-edit-stars">満足感<Stars value={e.satisfaction ?? 0} onSet={(v) => patchEntry(e.id, { satisfaction: v })} /></span>
      </div>
      {e.advice && <p className="msf-advice">{e.advice}{aiTag(e)}</p>}
      <Pill tone="danger" className="sm" icon={<IconTrash />} onClick={() => del(e)}>削除</Pill>
    </>
  )
}

function SpendList({ byDate }) {
  const { spendSorted, listMode, changeListMode, setListPage, pageCur, pageMax, pageNums, pageSize, open, toggle } = useMoney()
  const rows = listMode === 'all' ? spendSorted : spendSorted.slice((pageCur - 1) * pageSize, pageCur * pageSize)
  const groups = []
  for (const e of rows) {
    const last = groups[groups.length - 1]
    if (byDate && last && last.date === e.date) last.items.push(e)
    else groups.push({ date: byDate ? e.date : '', items: [e] })
  }
  return (
    <>
      <div className="msf-list-top">
        <Segmented label="記録一覧の表示" value={listMode}
                   onChange={changeListMode}
                   items={[{ id: 'paged', label: '10件ずつ' }, { id: 'all', label: '全部' }]} />
        <span className="sft-note">通常の支出・新しい順・全{spendSorted.length}件</span>
      </div>
      {spendSorted.length === 0 && <Note>まだ記録がありません。</Note>}
      {groups.map((g) => (
        <Group key={g.date + ':' + g.items[0].id} title={g.date ? fmtMDJa(g.date) : null}>
          {g.items.map((e) => (
            <Item key={e.id} open={!!open[e.id]} onToggle={() => toggle(e.id)}
                  title={e.detail || '（名前なし）'}
                  sub={[byDate ? '' : e.date, e.category].filter(Boolean).join('・')}
                  extra={<><Badge validity={e.validity} />{starText(e.satisfaction)}</>}
                  amount={yen(e.amount)}><SpendBody e={e} /></Item>
          ))}
        </Group>
      ))}
      {listMode === 'paged' && pageMax > 1 && (
        <nav className="msf-pages" aria-label="ページ">
          <RoundBtn size="sm" icon={<IconChevronLeft />} label="前のページ" disabled={pageCur <= 1} onClick={() => setListPage(pageCur - 1)} />
          {pageNums.map((p) => (
            <Pill key={p} className={'sm' + (p === pageCur ? ' tint' : ' text')} aria-current={p === pageCur || undefined} onClick={() => setListPage(p)}>{p}</Pill>
          ))}
          <RoundBtn size="sm" icon={<IconChevronRight />} label="次のページ" disabled={pageCur >= pageMax} onClick={() => setListPage(pageCur + 1)} />
        </nav>
      )}
    </>
  )
}

function SubsList() {
  const { entries, open, toggle, ym, patchEntry, del } = useMoney()
  const list = subs(entries).sort((a, b) => monthlyOf(b) - monthlyOf(a))
  if (list.length === 0) return <Note>まだありません。</Note>
  return (
    <Group>
      {list.map((e) => (
        <Item key={e.id} open={!!open[e.id]} onToggle={() => toggle(e.id)}
              title={e.detail || '（名前なし）'}
              sub={`${e.category}・支払 ${yen(e.amount)}／${e.planMonths}ヶ月・${USAGE_LABEL[e.usage] ?? '頻度未設定'}`}
              extra={<Badge validity={e.validity} />} amount={`${yen(monthlyOf(e))}/月`}>
          {e.reason && <Note>契約理由：{e.reason}</Note>}
          {e.advice && <p className="msf-advice">{e.advice}{aiTag(e)}</p>}
          <div className="msf-edit">
            <span className="msf-edit-stars">今月（{ym}）の満足度<Stars value={e.satLog?.[ym] ?? 0} onSet={(v) => patchEntry(e.id, { sat_month: ym, sat_value: v })} /></span>
            <Pill tone="danger" className="sm" icon={<IconTrash />} onClick={() => del(e)}>削除</Pill>
          </div>
        </Item>
      ))}
    </Group>
  )
}

function WishList() {
  const { entries, open, toggle, buy, del } = useMoney()
  const list = wishes(entries).sort((a, b) => (b.createdAt || 0) - (a.createdAt || 0))
  if (list.length === 0) return <Note>まだありません。</Note>
  return (
    <Group>
      {list.map((e) => (
        <Item key={e.id} open={!!open[e.id]} onToggle={() => toggle(e.id)}
              title={e.detail || '（名前なし）'} sub={e.category}
              extra={<><RecBadge rec={e.recommendation} />{starText(e.wantLevel)}</>} amount={yen(e.amount)}>
          <Note>必要度：{NEED_LABEL[e.need] ?? ''}{e.reason && `　理由：${e.reason}`}</Note>
          {e.ownedSimilar && <Note>似ていて持っている物：{e.ownedSimilar}</Note>}
          {e.betterPoint && <Note>良い点：{e.betterPoint}</Note>}
          {e.advice && <p className="msf-advice">{e.advice}{aiTag(e)}</p>}
          <div className="msf-edit">
            <Pill tone="tint" className="sm" onClick={() => buy(e)}>買った → 支出に記録する</Pill>
            <Pill tone="danger" className="sm" icon={<IconTrash />} onClick={() => del(e)}>削除</Pill>
          </div>
        </Item>
      ))}
    </Group>
  )
}

// 記録（支出・固定費・欲しい物）はふだんはしまっておき、「記録を見る」で開く
export default function MoneyRecords() {
  const [kind, setKind] = useState('spend')
  return (
    <>
      <Segmented label="記録の種類" value={kind} onChange={setKind}
                 items={[{ id: 'spend', label: '支出' }, { id: 'subs', label: '固定費・サブスク' }, { id: 'wish', label: '欲しい物' }]} />
      {kind === 'spend' && <SpendList byDate />}
      {kind === 'subs' && <SubsList />}
      {kind === 'wish' && <WishList />}
    </>
  )
}
