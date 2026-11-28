import { useEffect, useState } from 'react'
import { api } from '../api'
import { Card, Field } from '../components/Card'

interface Analysis {
  name: string
  kind: 'iq' | 'image'
  bytes_analyzed: number
  entropy: number
  label: string
  blocks: { index: number; offset: number; entropy: number; label: string }[]
  protocol: { name: string; modulation: string; fec: string } | null
  content_encryption: string | null
  findings: { id: string; title: string; severity: string }[]
}

const tone = (e: number) => (e >= 7.5 ? 'off' : e >= 6 ? 'warn' : 'ok')
const SEVERITY: Record<string, string> = { CRITIQUE: 'off', HAUTE: 'warn', MOYENNE: 'idle', INFO: 'idle' }

function Bar({ value }: { value: number }) {
  return <span className="ebar"><span className={`ebar-fill elev-${tone(value)}`} style={{ width: `${(value / 8) * 100}%` }} /></span>
}

export function Security({ preselect }: { preselect: { name: string; kind: 'iq' | 'image' } | null }) {
  const [files, setFiles] = useState<{ name: string; kind: 'iq' | 'image' }[]>([])
  const [choice, setChoice] = useState<string>(preselect ? `${preselect.kind}:${preselect.name}` : '')
  const [result, setResult] = useState<Analysis | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api<{ name: string; kind: 'iq' | 'image' }[]>('/api/security/files').then((f) => {
      setFiles(f)
      setChoice((c) => c || (f[0] ? `${f[0].kind}:${f[0].name}` : ''))
    }).catch((e) => setError((e as Error).message))
  }, [])
  useEffect(() => { if (preselect) setChoice(`${preselect.kind}:${preselect.name}`) }, [preselect])

  const analyze = async () => {
    const [kind, ...rest] = choice.split(':')
    setBusy(true); setError(null)
    try { setResult(await api<Analysis>('/api/security/analyze', { name: rest.join(':'), kind })) }
    catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }

  return (
    <div className="page">
      <div className="decode-grid">
        <Card title="Analyse d'entropie">
          <div className="search">
            <select className="wide-select" value={choice} onChange={(e) => setChoice(e.target.value)}>
              {files.map((f) => <option key={`${f.kind}:${f.name}`} value={`${f.kind}:${f.name}`}>{f.kind === 'iq' ? 'IQ' : 'Image'} · {f.name}</option>)}
            </select>
            <button onClick={analyze} disabled={!choice || busy}>{busy ? 'Analyse…' : 'Analyser'}</button>
          </div>
          {error && <p className="note">{error}</p>}
          {result && (
            <>
              <div className="entropy-big">
                <span className="big-value mono">{result.entropy.toFixed(2)}</span>
                <span className="sub">bit / octet sur {(result.bytes_analyzed / 1e6).toFixed(1)} Mo</span>
              </div>
              <Bar value={result.entropy} />
              <p className={`verdict verdict-${tone(result.entropy)}`}>{result.label}</p>
              <div className="fields">
                <Field label="Protocole" value={result.protocol ? `${result.protocol.name} · ${result.protocol.modulation}` : result.kind === 'image' ? 'image' : 'non identifié'} />
                <Field label="Chiffrement du contenu" value={result.content_encryption ?? '—'} />
              </div>
              <table className="table blocks">
                <thead><tr><th>Bloc</th><th>Décalage</th><th>Entropie</th><th /><th>Classification</th></tr></thead>
                <tbody>{result.blocks.map((b) => (
                  <tr key={b.index}><td className="mono">{b.index}</td><td className="mono">{(b.offset / 1024).toFixed(0)} Kio</td>
                    <td className="mono">{b.entropy.toFixed(2)}</td><td><Bar value={b.entropy} /></td><td>{b.label}</td></tr>
                ))}</tbody>
              </table>
              <p className="hint">Repères : &lt; 6 bit/o clair ou structuré · 6–7,5 compressé · ≥ 7,5 chiffré ou compressé. Un IQ brut bruité est naturellement haut.</p>
            </>
          )}
        </Card>

        <Card title="Rapport d'audit B8">
          <p className="sub mono">docs/audit_b8_lab_report.md</p>
          <ul className="findings">
            {(result?.findings ?? DEFAULT_FINDINGS).map((f) => (
              <li key={f.id}>
                <span className={`pill pill-${SEVERITY[f.severity] ?? 'idle'}`}>{f.severity}</span>
                <span className="mono">{f.id}</span>
                <span>{f.title}</span>
              </li>
            ))}
          </ul>
          <p className="hint">Constats issus du laboratoire de simulation (GMR-1 / A5-GMR-1), sans signal réel intercepté.</p>
        </Card>
      </div>
    </div>
  )
}

const DEFAULT_FINDINGS = [
  { id: 'FIND-01', title: 'Cryptanalyse A5/GMR-1', severity: 'CRITIQUE' },
  { id: 'FIND-02', title: 'Clonage IMSI', severity: 'HAUTE' },
  { id: 'FIND-03', title: 'Replay session', severity: 'HAUTE' },
  { id: 'FIND-05', title: 'Absence MAC', severity: 'HAUTE' },
  { id: 'FIND-04', title: 'Billing gap', severity: 'MOYENNE' },
  { id: 'FIND-06', title: 'Taps A5/GMR-1 documentés', severity: 'INFO' },
]
