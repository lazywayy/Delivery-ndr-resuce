import { useCallback, useEffect, useState, type FormEvent } from 'react'
import {
  Activity, AlertCircle,
  CheckCircle2, Clock3, LayoutDashboard, LogOut, MessageSquare,
  Package, RefreshCw, Search, ShieldCheck, Truck, Wallet
} from 'lucide-react'
import './App.css'

type Shipment = {
  awb: string
  brand?: string
  status?: string
  payment_mode?: string
  cod_amount?: number
  attempt_no?: number
  city?: string
  customer_name?: string
  customer_phone_masked?: string
  reason_code?: string | null
  conversation_state?: string | null
  conversation_outcome?: string | null
  human_takeover?: boolean
}

type Conversation = {
  id: string
  awb: string
  reason_code?: string
  state?: string
  outcome?: string
  human_takeover?: boolean
  opted_out?: boolean
  created_at?: string
  messages?: { id?: number; role: string; content: string; created_at?: string }[]
}

type Metrics = {
  total_shipments?: number
  total_conversations?: number
  customers_contacted?: number
  rescued?: number
  total_reattempts?: number
  address_corrections?: number
  prepaid_conversions?: number
  rto?: number
  opt_out?: number
  handed_to_ops?: number
  pending?: number
  human_takeover_count?: number
  rescue_rate_pct?: number
  rto_rate_pct?: number
  median_resolution_minutes?: number
  avg_resolution_minutes?: number
  total_estimated_cost_inr?: number
  cost_per_rescued_inr?: number
  rto_cost_avoided_inr?: number
  estimated_net_savings_inr?: number
}

type Page = 'Overview' | 'Shipments' | 'Conversations' | 'Audit history'

const money = (value?: number) =>
  `₹${(value ?? 0).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`

const readable = (value?: string | null) =>
  value ? value.replaceAll('_', ' ').replace(/\b\w/g, c => c.toUpperCase()) : '—'

function App() {
  const [apiKey, setApiKey] = useState('')
  const [operatorId, setOperatorId] = useState('judge')
  const [authenticated, setAuthenticated] = useState(false)
  const [page, setPage] = useState<Page>('Overview')
  const [metrics, setMetrics] = useState<Metrics | null>(null)
  const [shipments, setShipments] = useState<Shipment[]>([])
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [activeConversation, setActiveConversation] = useState<Conversation | null>(null)
  const [selectedAwb, setSelectedAwb] = useState('')
  const [chatLanguage, setChatLanguage] = useState('English')
  const [chatInput, setChatInput] = useState('')
  const [chatBusy, setChatBusy] = useState(false)
  const [totalShipments, setTotalShipments] = useState(0)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('all')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [lastUpdated, setLastUpdated] = useState('')

  const request = useCallback(async (path: string, options: RequestInit = {}) => {
    const response = await fetch(`/api${path}`, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        'X-Operator-Key': apiKey,
        'X-Operator-Id': operatorId,
        ...(options.headers as Record<string, string> | undefined),
      },
    })
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.detail || `Request failed (${response.status})`)
    }
    return response.json()
  }, [apiKey, operatorId])

  const loadData = useCallback(async () => {
    if (!apiKey) return
    setLoading(true)
    setError('')
    try {
      const [metricData, shipmentData, conversationData] = await Promise.all([
        request('/metrics'),
        request('/shipments?limit=100&offset=0'),
        request('/conversations?limit=100'),
      ])
      setMetrics(metricData)
      setShipments(shipmentData.items ?? [])
      setTotalShipments(shipmentData.total ?? 0)
      setConversations(conversationData.items ?? [])
      setLastUpdated(new Date().toLocaleTimeString())
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unable to load workspace'
      setError(message)
      if (message.includes('401') || message.includes('403') ||
          message.toLowerCase().includes('unauthorized') ||
          message.toLowerCase().includes('operator')) {
        setAuthenticated(false)
      }
    } finally {
      setLoading(false)
    }
  }, [apiKey, request])

  const signIn = async (event: FormEvent) => {
    event.preventDefault()
    if (apiKey.trim() !== '123456') {
      setError('Invalid judge demo code.')
      return
    }
    setError('')
    setAuthenticated(true)
    void loadData()
  }

  const signOut = () => {
    setAuthenticated(false)
    setApiKey('')
    setMetrics(null)
    setShipments([])
    setConversations([])
    setActiveConversation(null)
    setChatInput('')
    setError('')
  }

  const startConversation = async (event: FormEvent) => {
    event.preventDefault()
    const awb = selectedAwb || shipments[0]?.awb
    if (!awb || chatBusy) return

    setChatBusy(true)
    setError('')
    try {
      const shipment = shipments.find(item => item.awb === awb)
      const conversation = await request('/conversations', {
        method: 'POST',
        body: JSON.stringify({
          awb,
          reason_code: shipment?.reason_code || undefined,
          language: chatLanguage,
        }),
      })
      setActiveConversation(conversation)
      setChatInput('')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start conversation')
    } finally {
      setChatBusy(false)
    }
  }

  const openConversation = async (id: string) => {
    setError('')
    try {
      const conversation = await request(`/conversations/${encodeURIComponent(id)}`)
      setActiveConversation(conversation)
      setChatInput('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load conversation')
    }
  }

  const sendChatMessage = async (event: FormEvent) => {
    event.preventDefault()
    const message = chatInput.trim()
    if (!message || !activeConversation || chatBusy) return

    setChatBusy(true)
    setError('')
    try {
      const conversation = await request(
        `/conversations/${encodeURIComponent(activeConversation.id)}/messages`,
        {
          method: 'POST',
          body: JSON.stringify({ message }),
        }
      )
      setActiveConversation(conversation)
      setChatInput('')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Message could not be sent')
    } finally {
      setChatBusy(false)
    }
  }

  const filteredShipments = shipments.filter(item => {
    const query = search.toLowerCase()
    const matchesSearch = !query || [
      item.awb, item.customer_name, item.brand, item.city
    ].some(value => value?.toLowerCase().includes(query))
    const matchesStatus = status === 'all' ||
      item.status?.toLowerCase() === status.toLowerCase()
    return matchesSearch && matchesStatus
  })

  const navigation: { name: Page; icon: typeof LayoutDashboard }[] = [
    { name: 'Overview', icon: LayoutDashboard },
    { name: 'Shipments', icon: Package },
    { name: 'Conversations', icon: MessageSquare },
    { name: 'Audit history', icon: ShieldCheck },
  ]

  if (!authenticated) {
    return (
      <main className="login-page">
        <section className="login-card">
          <div className="brand-lockup">
            <div className="brand-icon"><Truck size={23} /></div>
            <div><strong>delivery<span>rescue</span></strong><small>OPERATIONS WORKSPACE</small></div>
          </div>
          <div className="login-heading">
            <span className="eyebrow">OPERATOR ACCESS</span>
            <h1>Good work starts<br />with a clear view.</h1>
            <p>Sign in to monitor delivery exceptions, customer conversations and recovery operations.</p>
          </div>
          <form onSubmit={signIn} className="login-form">
            <label htmlFor="operator">Operator ID</label>
            <input id="operator" value={operatorId}
              onChange={e => setOperatorId(e.target.value)}
              placeholder="Your operator ID" autoComplete="username" />
            <label htmlFor="api-key">Judge Demo Code</label>
            <input id="api-key" type="password" value={apiKey}
              onChange={e => setApiKey(e.target.value)}
              placeholder="Enter demo code" autoComplete="current-password" />
            {error && <div className="error-message"><AlertCircle size={16} />{error}</div>}
            <button className="primary-button" type="submit">Continue to workspace</button>
          </form>
          <div className="secure-note"><ShieldCheck size={16} /> Hackathon demo access · Temporary judge code.</div>
        </section>
        <aside className="login-aside">
          <div className="aside-orbit orbit-one" /><div className="aside-orbit orbit-two" />
          <div className="aside-content">
            <span className="eyebrow">DELIVERY EXCEPTION MANAGEMENT</span>
            <h2>Every delayed delivery deserves a better outcome.</h2>
            <p>One workspace to understand exceptions, coordinate customer communication and track recovery.</p>
            <div className="aside-points">
              <div><CheckCircle2 size={18} /> Shipment visibility</div>
              <div><CheckCircle2 size={18} /> Conversation monitoring</div>
              <div><CheckCircle2 size={18} /> Operational accountability</div>
            </div>
          </div>
          <span className="aside-footer">DELIVERY NDR RESCUE · OPERATIONS</span>
        </aside>
      </main>
    )
  }

  const statCards = [
    { label: 'Total shipments', value: metrics?.total_shipments ?? 0, icon: Package, tone: 'blue' },
    { label: 'Conversations', value: metrics?.total_conversations ?? 0, icon: MessageSquare, tone: 'violet' },
    { label: 'Simulated recoveries', value: metrics?.rescued ?? 0, icon: CheckCircle2, tone: 'green' },
    { label: 'Pending resolution', value: metrics?.pending ?? 0, icon: Clock3, tone: 'amber' },
  ]

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-lockup sidebar-brand">
          <div className="brand-icon"><Truck size={21} /></div>
          <div><strong>delivery<span>rescue</span></strong><small>OPERATIONS</small></div>
        </div>
        <div className="workspace-label">WORKSPACE</div>
        <div className="workspace-switch"><div className="workspace-avatar">D</div><div><strong>Delivery operations</strong><small>Rescue workspace</small></div></div>
        <div className="nav-label">MONITOR</div>
        <nav className="navigation">
          {navigation.map(item => {
            const Icon = item.icon
            return <button key={item.name} className={page === item.name ? 'nav-item active' : 'nav-item'}
              onClick={() => setPage(item.name)}>
              <Icon size={18} /><span>{item.name}</span>
              {item.name === 'Shipments' && <small>{totalShipments}</small>}
            </button>
          })}
        </nav>
        <div className="sidebar-bottom">
          <div className="security-status"><ShieldCheck size={17} /><div><strong>Protected workspace</strong><small>Operator authentication enabled</small></div></div>
          <button className="profile-button" onClick={signOut}>
            <div className="profile-avatar">{operatorId.slice(0, 1).toUpperCase()}</div>
            <div className="profile-text"><strong>{operatorId}</strong><small>Operator session</small></div>
            <LogOut size={17} />
          </button>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="breadcrumb">Workspace <span>/</span> <strong>{page}</strong></div>
          <div className="topbar-actions">
            <span className="connection-status"><i /> API session active</span>
            <button className="icon-button" title="Refresh data" onClick={() => void loadData()} disabled={loading}>
              <RefreshCw size={18} className={loading ? 'spinning' : ''} />
            </button>
            <div className="top-avatar">{operatorId.slice(0, 1).toUpperCase()}</div>
          </div>
        </header>

        <div className="content-area">
          {error && <div className="error-banner"><AlertCircle size={17} />{error}</div>}

          <div className="page-heading">
            <div>
              <span className="eyebrow">DELIVERY OPERATIONS</span>
              <h1>{page === 'Overview' ? 'Good morning.' : page}</h1>
              <p>{page === 'Overview' ? 'Here is what is happening across your delivery operations.' :
                page === 'Shipments' ? 'Search and monitor shipments that need attention.' :
                page === 'Conversations' ? 'Review customer conversations and their current outcomes.' :
                'Review recorded API activity and operational changes.'}</p>
            </div>
            <div className="updated-label">{lastUpdated ? `Updated ${lastUpdated}` : 'Waiting for data'}</div>
          </div>

          {page === 'Overview' && <>
            <div className="section-heading"><div><h2>Operational snapshot</h2><p>Pilot workspace · Sandbox results</p></div></div>
            <div className="pilot-notice">
              DEMO ENVIRONMENT · TMS LOCAL SANDBOX · No real customer messages or carrier scheduling.
            </div>
            <div className="stats-grid">
              {statCards.map(card => {
                const Icon = card.icon
                return <article className="stat-card" key={card.label}>
                  <div className={`stat-icon ${card.tone}`}><Icon size={19} /></div>
                  <span>{card.label}</span>
                  <strong>{card.value.toLocaleString('en-IN')}</strong>
                </article>
              })}
            </div>
            <div className="overview-grid">
              <section className="panel impact-panel">
                <div className="panel-heading"><div><h2>Estimated pilot impact</h2><p>Illustrative estimates, not realized savings</p></div><div className="panel-icon green"><Wallet size={19} /></div></div>
                <div className="impact-total">{money(metrics?.estimated_net_savings_inr)}</div>
                <span className="impact-caption">Estimated net savings</span>
                <div className="impact-divider" />
                <div className="impact-row"><span>Estimated RTO cost avoided</span><strong>{money(metrics?.rto_cost_avoided_inr)}</strong></div>
                <div className="impact-row"><span>Estimated operating cost</span><strong>{money(metrics?.total_estimated_cost_inr)}</strong></div>
                <div className="impact-row"><span>Cost per rescued shipment</span><strong>{money(metrics?.cost_per_rescued_inr)}</strong></div>
              </section>
              <section className="panel performance-panel">
                <div className="panel-heading"><div><h2>Resolution performance</h2><p>Recorded pilot outcomes · Not live delivery results</p></div><div className="panel-icon blue"><Activity size={19} /></div></div>
                <div className="performance-item"><div><span>Rescue rate</span><strong>{(metrics?.rescue_rate_pct ?? 0).toFixed(1)}%</strong></div><div className="progress-track"><i className="progress-green" style={{ width: `${Math.min(100, Math.max(0, metrics?.rescue_rate_pct ?? 0))}%` }} /></div></div>
                <div className="performance-item"><div><span>RTO rate</span><strong>{(metrics?.rto_rate_pct ?? 0).toFixed(1)}%</strong></div><div className="progress-track"><i className="progress-blue" style={{ width: `${Math.min(100, Math.max(0, metrics?.rto_rate_pct ?? 0))}%` }} /></div></div>
                <div className="performance-footer"><div><Clock3 size={16} /><span>Median resolution time</span></div><strong>{metrics?.median_resolution_minutes ?? 0} min</strong></div>
              </section>
            </div>
            <section className="panel table-panel">
              <div className="panel-heading"><div><h2>Recent shipments</h2><p>Latest records available to this operator</p></div><button className="text-button" onClick={() => setPage('Shipments')}>View all shipments →</button></div>
              <ShipmentTable items={shipments.slice(0, 5)} />
            </section>
          </>}

          {page === 'Shipments' && <section className="panel table-panel">
            <div className="panel-heading"><div><h2>Shipment register</h2><p>{totalShipments} records reported by the API</p></div></div>
            <ManualActions items={shipments} request={request} onComplete={loadData} />
            <div className="table-toolbar">
              <div className="search-box"><Search size={17} /><input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search AWB, customer, brand or city" /></div>
              <select value={status} onChange={e => setStatus(e.target.value)}><option value="all">All statuses</option><option value="pending">Pending</option><option value="delivered">Delivered</option><option value="rto">RTO</option></select>
            </div>
            <ShipmentTable items={filteredShipments} />
            <div className="table-foot">Showing {filteredShipments.length} of {totalShipments} loaded records. Search filters the currently loaded records.</div>
          </section>}

          {page === 'Conversations' && <section className="panel conversation-panel">
            <div className="panel-heading">
              <div><h2>Customer conversations</h2><p>Interactive bot simulator · {conversations.length} saved conversations</p></div>
              <span className="status-pill">Sandbox mode</span>
            </div>
            <div className="chat-workspace">
              <aside className="chat-sidebar">
                <form className="new-chat-form" onSubmit={startConversation}>
                  <strong>Start a conversation</strong>
                  <label htmlFor="chat-shipment">Select shipment</label>
                  <select id="chat-shipment" value={selectedAwb || shipments[0]?.awb || ''}
                    onChange={e => setSelectedAwb(e.target.value)} required>
                    {shipments.length === 0 && <option value="">No shipments available</option>}
                    {shipments.map(item => <option key={item.awb} value={item.awb}>
                      {item.awb}{item.customer_name ? ` · ${item.customer_name}` : ''}
                    </option>)}
                  </select>
                  <label htmlFor="chat-language">Bot language</label>
                  <select id="chat-language" value={chatLanguage}
                    onChange={e => setChatLanguage(e.target.value)}>
                    <option>English</option>
                    <option>Hindi</option>
                    <option>Hinglish</option>
                    <option>Tamil</option>
                  </select>
                  <button className="primary-button" type="submit"
                    disabled={chatBusy || shipments.length === 0}>
                    {chatBusy ? 'Please wait…' : '+ Start new chat'}
                  </button>
                </form>
                <div className="chat-history-heading">RECENT CONVERSATIONS</div>
                <div className="chat-history-list">
                  {conversations.map(item => <button type="button" key={item.id}
                    className={`chat-history-item ${activeConversation?.id === item.id ? 'selected' : ''}`}
                    onClick={() => void openConversation(item.id)}>
                    <MessageSquare size={17} />
                    <span><strong>{item.awb}</strong><small>{readable(item.reason_code)} · {readable(item.state)}</small></span>
                  </button>)}
                  {conversations.length === 0 && <p className="chat-history-empty">Your conversations will appear here.</p>}
                </div>
              </aside>
              <section className="chat-panel">
                {activeConversation ? <>
                  <header className="chat-header">
                    <div><strong>{activeConversation.awb}</strong><small>{activeConversation.id} · {readable(activeConversation.state)}</small></div>
                    <span className={`status-pill ${activeConversation.human_takeover ? 'warning' : 'neutral'}`}>
                      {activeConversation.human_takeover ? 'Human takeover' : readable(activeConversation.outcome || activeConversation.state)}
                    </span>
                  </header>
                  <div className="chat-messages">
                    {(activeConversation.messages ?? []).map((message, index) =>
                      <div key={message.id ?? index}
                        className={`chat-bubble ${message.role === 'assistant' ? 'bot' : 'customer'}`}>
                        <small>{message.role === 'assistant' ? 'Delivery Rescue Bot' : 'Customer'}</small>
                        <p>{message.content}</p>
                        {message.created_at && <time>{new Date(message.created_at).toLocaleTimeString()}</time>}
                      </div>
                    )}
                  </div>
                  <form className="chat-compose" onSubmit={sendChatMessage}>
                    <input value={chatInput} onChange={e => setChatInput(e.target.value)}
                      placeholder={activeConversation.opted_out ? 'Customer has opted out' : 'Type a customer message…'}
                      disabled={chatBusy || activeConversation.opted_out || activeConversation.state === 'closed'} />
                    <button className="primary-button" type="submit"
                      disabled={chatBusy || !chatInput.trim() || activeConversation.opted_out || activeConversation.state === 'closed'}>
                      {chatBusy ? 'Sending…' : 'Send'}
                    </button>
                  </form>
                  {(activeConversation.opted_out || activeConversation.state === 'closed') &&
                    <p className="chat-closed-note">This conversation is closed or opted out. Start a new conversation to continue testing.</p>}
                </> : <div className="chat-empty">
                  <MessageSquare size={34} />
                  <strong>Your bot chat appears here</strong>
                  <p>Select a previous conversation or choose a shipment and start a new chat.</p>
                </div>}
              </section>
            </div>
            <p className="chat-disclaimer">DEMO ONLY · Messages are processed by the local sandbox bot. No real customer is contacted and no carrier delivery is scheduled.</p>
          </section>}

          {page === 'Audit history' && <AuditHistory request={request} />}
        </div>
      </main>
    </div>
  )
}

function ShipmentTable({ items }: { items: Shipment[] }) {
  if (!items.length) return <EmptyState icon="package" title="No shipment records found" detail="The API returned no matching shipments. Records will appear here when available." />
  return <div className="table-scroll"><table className="data-table">
    <thead><tr><th>SHIPMENT</th><th>CUSTOMER</th><th>DESTINATION</th><th>REASON</th><th>STATUS</th><th>ATTEMPT</th></tr></thead>
    <tbody>{items.map((item, index) => <tr key={item.awb || index}>
      <td><strong className="awb">{item.awb}</strong><small>{item.brand || '—'}</small></td>
      <td><strong>{item.customer_name || '—'}</strong><small>{item.customer_phone_masked || ''}</small></td>
      <td>{item.city || '—'}</td>
      <td>{readable(item.reason_code)}</td>
      <td><span className={`status-pill ${item.status?.toLowerCase() === 'rto' ? 'danger' : 'neutral'}`}>{readable(item.status)}</span></td>
      <td>{item.attempt_no ?? '—'}</td>
    </tr>)}</tbody>
  </table></div>
}


function ManualActions({
  items,
  request,
  onComplete,
}: {
  items: Shipment[]
  request: (path: string, options?: RequestInit) => Promise<any>
  onComplete: () => Promise<void>
}) {
  const [awb, setAwb] = useState('')
  const [action, setAction] = useState('reattempt')
  const [targetDate, setTargetDate] = useState(() => {
    const d = new Date()
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  })
  const [slot, setSlot] = useState('morning')
  const [line1, setLine1] = useState('')
  const [landmark, setLandmark] = useState('')
  const [city, setCity] = useState('')
  const [pincode, setPincode] = useState('')
  const [reason, setReason] = useState('customer_refused')
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [failure, setFailure] = useState(false)

  useEffect(() => {
    if (!awb && items.length) setAwb(items[0].awb)
  }, [items, awb])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!awb || busy) return

    if (action === 'rto' && !window.confirm(
      `Confirm marking shipment ${awb} for Return-to-Origin? This changes its recorded status.`
    )) return

    if (action === 'opt_out' && !window.confirm(
      `Confirm opt-out for ${awb}? Use this only when the customer explicitly requested STOP.`
    )) return

    const payload: Record<string, string> = { action }
    if (action === 'reattempt') {
      payload.date = targetDate
      payload.slot = slot
    }
    if (action === 'address_update') {
      payload.line1 = line1.trim()
      payload.landmark = landmark.trim()
      payload.city = city.trim()
      payload.pincode = pincode.trim()
    }
    if (action === 'rto') payload.reason = reason

    setBusy(true)
    setFeedback('')
    setFailure(false)
    try {
      const result = await request(
        `/shipments/${encodeURIComponent(awb)}/manual-action`,
        { method: 'POST', body: JSON.stringify(payload) }
      )
      setFeedback(
        result.message || result.detail || result.success_detail ||
        `Action "${action.replaceAll('_', ' ')}" completed. API response: ${JSON.stringify(result)}`
      )
      await onComplete()
    } catch (err) {
      setFailure(true)
      setFeedback(err instanceof Error ? err.message : 'The action could not be completed.')
    } finally {
      setBusy(false)
    }
  }

  return <section className="manual-actions">
    <div className="manual-actions-heading">
      <div><h3>Manual shipment actions</h3><p>Operator-initiated actions · Local TMS sandbox</p></div>
      <span className="status-pill warning">Sandbox only</span>
    </div>
    {items.length === 0 ? <p className="manual-help">No loaded shipments are available for an action.</p> :
      <form className="manual-actions-form" onSubmit={submit}>
        <div className="manual-field">
          <label htmlFor="manual-awb">Shipment / AWB</label>
          <select id="manual-awb" value={awb} onChange={e => setAwb(e.target.value)} required>
            {items.map(item => <option key={item.awb} value={item.awb}>
              {item.awb}{item.customer_name ? ` · ${item.customer_name}` : ''}
            </option>)}
          </select>
        </div>
        <div className="manual-field">
          <label htmlFor="manual-action">Action</label>
          <select id="manual-action" value={action} onChange={e => { setAction(e.target.value); setFeedback('') }}>
            <option value="reattempt">Schedule reattempt</option>
            <option value="address_update">Correct delivery address</option>
            <option value="prepaid">Switch COD to prepaid</option>
            <option value="rto">Mark Return-to-Origin (RTO)</option>
            <option value="opt_out">Record customer STOP / opt-out</option>
          </select>
        </div>

        {action === 'reattempt' && <>
          <div className="manual-field">
            <label htmlFor="manual-date">Reattempt date</label>
            <input id="manual-date" type="date" value={targetDate}
              onChange={e => setTargetDate(e.target.value)} required />
          </div>
          <div className="manual-field">
            <label htmlFor="manual-slot">Delivery time slot</label>
            <select id="manual-slot" value={slot} onChange={e => setSlot(e.target.value)}>
              <option value="morning">Morning</option>
              <option value="afternoon">Afternoon</option>
              <option value="evening">Evening</option>
            </select>
          </div>
          <p className="manual-help">Allowed date: today through the next 3 days. Sundays are not available. The backend checks this before saving.</p>
        </>}

        {action === 'address_update' && <>
          <div className="manual-field manual-field-wide">
            <label htmlFor="manual-line1">House / building / street</label>
            <input id="manual-line1" value={line1} onChange={e => setLine1(e.target.value)}
              minLength={5} placeholder="Enter complete delivery address" required />
          </div>
          <div className="manual-field">
            <label htmlFor="manual-landmark">Nearby landmark</label>
            <input id="manual-landmark" value={landmark} onChange={e => setLandmark(e.target.value)}
              minLength={2} placeholder="Nearby landmark" required />
          </div>
          <div className="manual-field">
            <label htmlFor="manual-city">City</label>
            <input id="manual-city" value={city} onChange={e => setCity(e.target.value)}
              placeholder="City" required />
          </div>
          <div className="manual-field">
            <label htmlFor="manual-pincode">6-digit pincode</label>
            <input id="manual-pincode" value={pincode}
              onChange={e => setPincode(e.target.value.replace(/\D/g, '').slice(0, 6))}
              inputMode="numeric" pattern="[0-9]{6}" maxLength={6} placeholder="6-digit pincode" required />
          </div>
          <p className="manual-help">The backend also checks whether the pincode is serviceable.</p>
        </>}

        {action === 'rto' && <>
          <div className="manual-field">
            <label htmlFor="manual-rto-reason">RTO reason</label>
            <select id="manual-rto-reason" value={reason} onChange={e => setReason(e.target.value)}>
              <option value="customer_refused">Customer refused</option>
              <option value="customer_unreachable">Customer unreachable</option>
              <option value="delivery_failed">Delivery failed</option>
              <option value="operator_rto">Operator decision</option>
            </select>
          </div>
          <p className="manual-help">Only use this when the shipment should genuinely be returned. Confirmation is required.</p>
        </>}

        {action === 'prepaid' &&
          <p className="manual-help">Requests the sandbox TMS to switch the shipment from COD to prepaid. Check customer consent before proceeding.</p>}

        {action === 'opt_out' &&
          <p className="manual-help">Only record this when the customer explicitly requested STOP. This flags the shipment as opted out of automated messages.</p>}

        <div className="manual-submit-row">
          <button className="primary-button" type="submit" disabled={busy || !awb}>
            {busy ? 'Processing…' : 'Execute action'}
          </button>
        </div>
        {feedback && <div className={failure ? 'manual-feedback error' : 'manual-feedback success'}>{feedback}</div>}
      </form>
    }
  </section>
}

function EmptyState({ icon, title, detail }: { icon: string; title: string; detail: string }) {
  return <div className="empty-state"><div className="empty-icon">{icon === 'message' ? <MessageSquare size={22} /> : <Package size={22} />}</div><strong>{title}</strong><p>{detail}</p></div>
}

function AuditHistory({ request }: { request: (path: string) => Promise<any> }) {
  const [items, setItems] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    request('/audit-logs?limit=50')
      .then(data => { if (active) setItems(data.items ?? []) })
      .catch(err => { if (active) setError(err instanceof Error ? err.message : 'Unable to load audit history') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [request])
  return <section className="panel table-panel">
    <div className="panel-heading"><div><h2>Audit history</h2><p>Recent recorded API activity</p></div></div>
    {loading ? <div className="empty-state">Loading audit records…</div> :
      error ? <div className="error-banner"><AlertCircle size={17} />{error}</div> :
      !items.length ? <EmptyState icon="package" title="No audit records available" detail="Recorded API activity will appear here." /> :
      <div className="table-scroll"><table className="data-table"><thead><tr><th>TIME</th><th>METHOD</th><th>ENDPOINT</th><th>STATUS</th><th>DURATION</th></tr></thead>
        <tbody>{items.map((item, index) => <tr key={item.id ?? index}>
          <td>{item.created_at ? new Date(item.created_at).toLocaleString() : '—'}</td><td><strong>{item.method}</strong></td><td>{item.path}</td>
          <td><span className={`status-pill ${item.status_code >= 400 ? 'danger' : 'neutral'}`}>{item.status_code ?? '—'}</span></td>
          <td>{item.duration_ms ?? '—'} ms</td>
        </tr>)}</tbody></table></div>}
  </section>
}

export default App
