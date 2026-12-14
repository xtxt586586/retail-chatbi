import {useRef, useState} from 'react'
import {ArrowRight, ChartNoAxesCombined, KeyRound, Layers3, ShieldCheck} from 'lucide-react'
import {Brand} from './Navigation'

const accounts = [{id: 'hq', name: '总部'}, {id: 'east', name: '华东'}, {id: 'south', name: '华南'}]
const measures = ['净 GMV', '30 天退货订单率', '投放 ROAS', '净 GMV 环比']

export function Login({checking, logging, error, onLogin}: {
  checking: boolean
  logging: boolean
  error: string
  onLogin: (event: React.FormEvent<HTMLFormElement>) => void
}) {
  const [username, setUsername] = useState('')
  const password = useRef<HTMLInputElement>(null)

  return (
    <main className="auth-shell">
      <section className="auth-overview">
        <Brand/>
        <div className="auth-story">
          <span className="auth-mark"><ChartNoAxesCombined size={28}/></span>
          <h1>电商运营自助 BI<br/>与经营分析平台</h1>
          <p>经营问数、指标分析与数据资产管理</p>
          <ul className="auth-metrics">{measures.map(name => <li key={name}>{name}</li>)}</ul>
          <div className="auth-controls">
            <span><ShieldCheck size={17}/>大区行级权限</span>
            <span><KeyRound size={17}/>只读 SQL 审计</span>
            <span><Layers3 size={17}/>混合检索</span>
          </div>
        </div>
      </section>
      <section className="auth-access">
        {checking ? <p className="loading-line" role="status">正在连接工作台…</p> : (
          <form className="login-panel" onSubmit={onLogin}>
            <h2>登录工作台</h2>
            <div className="demo-controls">
              <span>演示账号</span>
              <div role="group" aria-label="演示账号">
                {accounts.map(account => (
                  <button key={account.id} type="button" aria-pressed={username === account.id} onClick={() => {
                    setUsername(account.id)
                    password.current?.focus()
                  }}>{account.name} <small>{account.id}</small></button>
                ))}
              </div>
            </div>
            <label>账号<input name="username" autoComplete="username" required value={username}
              onChange={event => setUsername(event.target.value)}/></label>
            <label>密码<input ref={password} name="password" type="password" autoComplete="current-password"
              placeholder="请输入当前环境配置的密码" required/></label>
            {error && <p role="alert" className="message">{error}</p>}
            <button className="primary" disabled={logging}>
              {logging ? '登录中…' : '登录'}<ArrowRight size={17}/>
            </button>
          </form>
        )}
      </section>
    </main>
  )
}
