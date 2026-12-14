import {useRef} from 'react'
import {
  ArrowUpRight, BookOpen, ChartNoAxesCombined, History, LayoutDashboard,
  LogOut, MessageSquare, Plus, ShieldCheck, ShieldX, SlidersHorizontal, Trash2, X,
} from 'lucide-react'
import {intentTitle, type Thread, type User} from './types'

export function Brand() {
  return (
    <div className="brand">
      <span className="mark"><LayoutDashboard size={20}/></span>
      <div><strong>电商运营自助 BI</strong><span>与经营分析平台</span></div>
    </div>
  )
}

const dictionary = [
  ['净 GMV', '区间实付订单行金额减区间成功退款金额。分别按支付日和退款成功日入账。'],
  ['30 天退货订单率', '支付满 30 天的订单中，支付后 30 天内发生成功退货退款的订单占比。排除纯退款，按店铺和订单去重。'],
  ['投放 ROAS', '按支付日归因到活动的实付金额除以按投放日记账的花费。两侧分别按日期、店铺、活动聚合。花费为零时返回空值。'],
  ['净 GMV 环比', '当月净 GMV 除以上个自然月净 GMV，再减去 1。上月净 GMV 为零时返回空值。'],
]

type SidebarProps = {
  user: User
  threads: Thread[]
  current: string
  disabled: boolean
  loading: boolean
  onSelect: (id: string) => void
  onDelete: (id: string) => void
  onNew: () => void
  onLogout: () => void
}

export function Sidebar({user, threads, current, disabled, loading, onSelect, onDelete, onNew, onLogout}: SidebarProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  const names = user.region_ids.map(id => id === 1 ? '华东' : '华南')
  const scope = names.length ? names.join('+') + '大区只读' : '总部 · 华东+华南'
  return (
    <aside className="sidebar">
      <Brand/>
      <button className="new" disabled={disabled} onClick={onNew}><Plus size={17}/>新建分析</button>
      <nav className="thread-nav" aria-label="历史分析会话">
        <h2><History size={15}/>历史分析会话</h2>
        {threads.length ? (
          <ul>
            {threads.map(thread => {
              const id = thread.thread_id
              const title = thread.first_turn ? thread.first_turn.question ?? intentTitle(thread.first_turn.intent) : '新分析'
              return (
              <li key={id}>
                <button
                  type="button"
                  className="thread-link"
                  data-testid={'thread-' + id}
                  aria-current={id === current ? 'page' : undefined}
                  disabled={disabled}
                  onClick={() => onSelect(id)}
                >
                  <MessageSquare size={15}/>
                  <span>{title}</span>
                </button>
                <button type="button" className="icon thread-delete" disabled={disabled}
                  title="删除会话" aria-label={'删除会话：' + title}
                  onClick={() => {
                    if (window.confirm('删除会话「' + title + '」？删除后无法恢复。')) onDelete(id)
                  }}>
                  <Trash2 size={15} aria-hidden="true"/>
                </button>
              </li>
              )
            })}
          </ul>
        ) : <p className="subtle">{loading ? '加载中…' : '暂无历史会话'}</p>}
      </nav>
      <button className="dictionary" onClick={() => dialog.current?.showModal()}>
        <BookOpen size={17}/>业务口径词典
      </button>
      <div className="account">
        <span className="avatar">{user.user.slice(0, 2).toUpperCase()}</span>
        <div>
          <span className="account-name">{user.user}</span>
          <span className="scope"><ShieldCheck size={13}/>{scope}</span>
        </div>
        <button className="icon logout" aria-label="退出登录" title="退出登录" disabled={disabled} onClick={onLogout}>
          <LogOut size={17}/>
        </button>
      </div>
      <dialog className="dictionary-dialog" ref={dialog} aria-labelledby="dictionary-title">
        <header>
          <h2 id="dictionary-title"><BookOpen size={20}/>业务口径词典</h2>
          <form method="dialog"><button className="icon" aria-label="关闭词典"><X size={19}/></button></form>
        </header>
        <dl>{dictionary.map(([name, description]) => (
          <div key={name}><dt>{name}</dt><dd>{description}</dd></div>
        ))}</dl>
      </dialog>
    </aside>
  )
}

export function Scenarios({user, onAsk}: {user: User; onAsk: (question: string) => void}) {
  const region = user.region_ids[0] === 2 ? '华东' : '华南'
  const questions = [
    {label: '核心经营指标', icon: ChartNoAxesCombined, kind: 'metric', text: '2026年11月逐日净 GMV'},
    {label: '自定义多维筛选', icon: SlidersHorizontal, kind: 'custom', text: '2026年11月天猫渠道家居类目的支付订单数，按店铺取前 3'},
    {
      label: '跨区越权演示', icon: ShieldX, kind: 'access',
      text: '2026年11月' + region + '净 GMV',
      note: user.region_ids.length ? '预期拦截' : '总部账号可查看该大区',
    },
  ]
  return (
    <section className="empty" aria-labelledby="empty-title">
      <span className="empty-icon"><ChartNoAxesCombined size={25}/></span>
      <h2 id="empty-title">开始经营分析</h2>
      <div className="samples">
        {questions.map(({label, icon: Icon, kind, text, note}) => (
          <button key={kind} className={'sample sample-' + kind} onClick={() => onAsk(text)}>
            <span className="sample-icon"><Icon size={19}/></span>
            <ArrowUpRight className="sample-arrow" size={17}/>
            <strong>{label}</strong>
            <span>{text}</span>
            {note && <small>{note}</small>}
          </button>
        ))}
      </div>
    </section>
  )
}
