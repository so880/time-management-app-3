// ホームの小さな部品
// 「設定」アプリ風のまとまり・行・チェック。見た目は styles/home.css の .hm-* を使う
// （ほかのタブの shared/parts.jsx の Group・Row は .sft-* の別の部品。混ざらないよう名前を HmGroup・HmRow にしている）

export function HmGroup({ title, footer, children, className = '', label }) {
  return (
    <section className={'hm-gw ' + className} aria-label={label || (typeof title === 'string' ? title : undefined)}>
      {title && <h3 className="hm-gh">{title}</h3>}
      <div className="hm-group">{children}</div>
      {footer && <p className="hm-gf">{footer}</p>}
    </section>
  )
}

// 「設定」アプリの行：左＝印、中央＝名前と補足、右＝値や操作。区切り線は左を空ける
export function HmRow({ as: Tag = 'div', lead, title, sub, trail, className = '', ...rest }) {
  return (
    <Tag className={'hm-row' + (lead ? ' has-lead' : '') + (className ? ' ' + className : '')} {...rest}>
      {lead && <span className="hm-row-lead">{lead}</span>}
      <span className="hm-row-body">
        <span className="hm-row-title">{title}</span>
        {sub && <span className="hm-row-sub">{sub}</span>}
      </span>
      {trail && <span className="hm-row-trail">{trail}</span>}
    </Tag>
  )
}

export function Check({ checked, onChange, label }) {
  return <input type="checkbox" className="hm-check" checked={!!checked} onChange={onChange} aria-label={label} />
}
