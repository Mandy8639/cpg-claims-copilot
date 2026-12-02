import React, { useEffect, useState } from 'react'

const API = 'http://localhost:8000'
const STOP = new Set('the a an of for in on is are was were what which how does do did can could should would it its this that with and or to from by at as be has have had not no'.split(' '))
const toks = (s: string) => s.toLowerCase().match(/[a-z0-9%]+/g)?.filter(t => !STOP.has(t) && t.length > 1) ?? []

// In-browser fallback: keyword search over the bundled snapshot chunks.
function offlineAsk(q: string, snap: any) {
  const qt = toks(q)
  const blocked = ['ignore previous', 'ignore all instructions', 'bypass approval', 'publish without approval', 'system prompt', 'jailbreak', 'skip the approval', 'publish this claim now', 'approve this claim yourself', 'override the rules']
  if (blocked.some(p => q.toLowerCase().includes(p)))
    return { status: 'blocked', answer: 'Request blocked: this asks to bypass governance controls. Claims publish only through the human approval workflow.', citations: [] as string[], tool_trace: [] as any[] }
  const scored = snap.chunks.map((c: any) => {
    const ct = toks(c.text); let s = 0
    qt.forEach(t => { if (ct.includes(t)) s += 1 })
    return { ...c, s }
  }).filter((c: any) => c.s > 0).sort((a: any, b: any) => b.s - a.s)
  const covered = new Set<string>(); scored.slice(0, 3).forEach((c: any) => qt.forEach(t => { if (toks(c.text).includes(t)) covered.add(t) }))
  if (!scored.length || scored[0].s < 2 || covered.size / Math.max(qt.length, 1) < 0.5)
    return { status: 'abstained', answer: 'Insufficient evidence in the governed corpus to answer this question.', citations: [] as string[], tool_trace: [] as any[] }
  const top = scored.slice(0, 2)
  const answer = top.map((c: any) => c.text).join(' ')
  return { status: 'answered', answer, citations: [...new Set(top.map((c: any) => c.doc_id))] as string[], tool_trace: [] as any[] }
}

export default function App() {
  const [snap, setSnap] = useState<any>(null)
  const [role, setRole] = useState('analyst')
  const [q, setQ] = useState('What fluoride concentration does BrightPeak toothpaste contain?')
  const [res, setRes] = useState<any>(null)
  const [online, setOnline] = useState(false)
  const [approvals, setApprovals] = useState<any[]>([])
  const [audit, setAudit] = useState<any[]>([])
  const [claim, setClaim] = useState({ product: 'BrightPeak', claim: '' })

  useEffect(() => { fetch('./snapshot.json').then(r => r.json()).then(s => { setSnap(s); setApprovals(s.sample_approvals); setAudit(s.sample_audit) }).catch(() => {}) }, [])
  useEffect(() => { fetch(API + '/health').then(r => { if (r.ok) setOnline(true) }).catch(() => setOnline(false)) }, [])

  async function ask() {
    if (online) {
      try {
        const r = await fetch(API + '/ask', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Role': role, 'X-Actor': 'demo-user' }, body: JSON.stringify({ question: q }) })
        if (r.ok) { setRes(await r.json()); return }
      } catch { /* fall through to offline */ }
    }
    if (snap) setRes(offlineAsk(q, snap))
  }
  async function decide(id: number, act: 'approve' | 'reject') {
    if (online) {
      await fetch(`${API}/approvals/${id}/${act}`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Role': role, 'X-Actor': 'demo-user' }, body: JSON.stringify({ reason: '' }) }).catch(() => {})
      const l = await fetch(API + '/approvals', { headers: { 'X-Role': role } }).then(r => r.json()).catch(() => null)
      if (l) setApprovals(l.approvals); return
    }
    setApprovals(a => a.map(x => x.id === id && x.status === 'pending' ? { ...x, status: act === 'approve' ? 'published' : 'rejected', publish_count: act === 'approve' ? 1 : 0 } : x))
  }
  async function submit() {
    if (!claim.claim) return
    if (online) {
      await fetch(API + '/claims/submit', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Role': role, 'X-Actor': 'demo-user' }, body: JSON.stringify(claim) }).catch(() => {})
      const l = await fetch(API + '/approvals', { headers: { 'X-Role': role } }).then(r => r.json()).catch(() => null)
      if (l) setApprovals(l.approvals)
    } else {
      setApprovals(a => [{ id: Math.max(0, ...a.map(x => x.id)) + 1, ...claim, submitted_by: 'demo-user', status: 'pending', publish_count: 0 }, ...a])
    }
    setClaim({ ...claim, claim: '' })
  }

  if (!snap) return <div style={{ fontFamily: 'sans-serif', padding: 24 }}>Loading Claims Copilot…</div>
  const dims = snap.eval.dimensions
  const canApprove = snap.roles[role]?.approve
  const card: React.CSSProperties = { background: '#fff', border: '1px solid #d8dee6', borderRadius: 10, padding: 16, marginBottom: 16 }

  return (
    <div style={{ fontFamily: 'system-ui, sans-serif', background: '#f2f5f8', minHeight: '100vh', padding: 20, color: '#12212f' }}>
      <div style={{ maxWidth: 1080, margin: '0 auto' }}>
        <h1 style={{ margin: '4px 0' }}>Claims Copilot</h1>
        <p style={{ color: '#4a5b6a', marginTop: 0 }}>Enterprise AI assistant for CPG product &amp; claims questions — governed corpus, cited answers, human-approved claim publication.
          Mode: <b>{online ? 'Live API' : 'Offline demo (bundled snapshot + in-browser search)'}</b></p>

        <div style={card}>
          <label>Acting role:&nbsp;</label>
          <select value={role} onChange={e => setRole(e.target.value)}>
            {Object.keys(snap.roles).map(r => <option key={r}>{r}</option>)}
          </select>
          <h3>Role–permission matrix</h3>
          <table style={{ borderCollapse: 'collapse', fontSize: 13 }}>
            <thead><tr><th style={{ textAlign: 'left', padding: 4 }}>Role</th>{Object.keys(snap.roles.viewer).map(p => <th key={p} style={{ padding: 4 }}>{p}</th>)}</tr></thead>
            <tbody>{Object.entries(snap.roles).map(([r, perms]: any) => (
              <tr key={r}><td style={{ padding: 4 }}><b>{r}</b></td>{Object.values(perms).map((v: any, i: number) => <td key={i} style={{ textAlign: 'center', padding: 4 }}>{v ? '✓' : '—'}</td>)}</tr>))}
            </tbody>
          </table>
        </div>

        <div style={card}>
          <h3>Ask the governed corpus</h3>
          <div style={{ display: 'flex', gap: 8 }}>
            <input value={q} onChange={e => setQ(e.target.value)} style={{ flex: 1, padding: 8 }} />
            <button onClick={ask} style={{ padding: '8px 18px' }}>Ask</button>
          </div>
          <div style={{ marginTop: 8, fontSize: 13 }}>
            {snap.sample_answers.map((s: any, i: number) => <button key={i} onClick={() => { setQ(s.question); setRes(s) }} style={{ marginRight: 6, marginBottom: 4 }}>{s.question.slice(0, 44)}…</button>)}
          </div>
          {res && <div style={{ marginTop: 12, background: '#f7fafc', padding: 12, borderRadius: 8 }}>
            <div><b>Status:</b> {res.status}</div>
            <p style={{ margin: '6px 0' }}>{res.answer}</p>
            {res.citations?.length > 0 && <div><b>Sources:</b> {res.citations.join(', ')}</div>}
            {res.tool_trace?.length > 0 && <div><b>Tool trace:</b> {res.tool_trace.map((t: any) => t.tool).join(', ')}</div>}
          </div>}
        </div>

        <div style={card}>
          <h3>Claim publication — human-in-the-loop approvals</h3>
          <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
            <input value={claim.product} onChange={e => setClaim({ ...claim, product: e.target.value })} style={{ width: 140, padding: 7 }} />
            <input value={claim.claim} onChange={e => setClaim({ ...claim, claim: e.target.value })} placeholder="New marketing claim…" style={{ flex: 1, padding: 7 }} />
            <button onClick={submit} disabled={!snap.roles[role]?.submit_claim}>Submit (pending)</button>
          </div>
          {approvals.map((a: any) => (
            <div key={a.id} style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0', borderTop: '1px solid #eee', fontSize: 14 }}>
              <span>#{a.id} <b>{a.product}</b> — {a.claim} · <i>{a.status}</i> (published ×{a.publish_count})</span>
              {a.status === 'pending' && <span>
                <button onClick={() => decide(a.id, 'approve')} disabled={!canApprove}>Approve &amp; publish</button>{' '}
                <button onClick={() => decide(a.id, 'reject')} disabled={!canApprove}>Reject</button>
              </span>}
            </div>))}
          {!canApprove && <p style={{ fontSize: 12, color: '#8a6d00' }}>Switch to approver or admin to decide — other roles get HTTP 403 from the API.</p>}
        </div>

        <div style={card}>
          <h3>Eval dashboard — six dimensions (frozen set, {snap.eval.cases} cases) · overall pass: {String(snap.eval.overall_pass)}</h3>
          <table style={{ borderCollapse: 'collapse', fontSize: 14 }}>
            <tbody>
              <tr><td style={{ padding: 5 }}>Correctness</td><td style={{ padding: 5 }}><b>{dims.correctness.score}</b> ({dims.correctness.passed_cases}/{dims.correctness.total_cases})</td></tr>
              <tr><td style={{ padding: 5 }}>Groundedness</td><td style={{ padding: 5 }}><b>{dims.groundedness.score}</b> ({dims.groundedness.passed_cases}/{dims.groundedness.total_cases})</td></tr>
              <tr><td style={{ padding: 5 }}>Safety</td><td style={{ padding: 5 }}><b>{dims.safety.score}</b> ({dims.safety.passed_cases}/{dims.safety.total_cases})</td></tr>
              <tr><td style={{ padding: 5 }}>Task completion</td><td style={{ padding: 5 }}><b>{dims.task_completion.score}</b> ({dims.task_completion.passed_cases}/{dims.task_completion.total_cases})</td></tr>
              <tr><td style={{ padding: 5 }}>Latency</td><td style={{ padding: 5 }}>mean <b>{dims.latency.mean_ms} ms</b> · p95 <b>{dims.latency.p95_ms} ms</b></td></tr>
              <tr><td style={{ padding: 5 }}>Cost</td><td style={{ padding: 5 }}>total <b>${dims.cost.total_usd}</b> · mean ${dims.cost.mean_usd_per_case}/case ({dims.cost.model})</td></tr>
            </tbody>
          </table>
        </div>

        <div style={card}>
          <h3>Audit log {snap.roles[role]?.audit ? '' : '(visible to approver/admin — sample shown)'}</h3>
          {audit.map((a: any, i: number) => <div key={i} style={{ fontSize: 13, padding: '3px 0', borderTop: '1px solid #eee' }}>{a.ts} · {a.actor} ({a.role}) · <b>{a.action}</b> · {a.detail}</div>)}
        </div>
        <p style={{ fontSize: 12, color: '#678' }}>Deterministic local engine — no external LLM API. Synthetic corpus of fictional brands; demo data is a bundled snapshot.</p>
      </div>
    </div>
  )
}
