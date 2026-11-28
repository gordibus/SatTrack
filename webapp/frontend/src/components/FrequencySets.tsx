import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { Card } from './Card'

export interface FreqEntry { id: string; channel: string; freq_hz: number; role: string; label: string; mode: string }
export interface FreqSet {
  id: string
  name: string
  source: string
  builtin: boolean
  airport?: { lat: number; lon: number }
  entries: FreqEntry[]
}

const ACTIVE_DB = 8 // au-dessus du bruit de fond pendant le scan : quelqu'un a parle
const MODES: Record<string, string> = { am: 'AM', nfm: 'FM étroite', wfm: 'FM large (radio)' }
const MODE_TAG: Record<string, string> = { nfm: 'FM-É', wfm: 'FM' }

function ActivityBar({ db }: { db: number | undefined }) {
  if (db === undefined) return <span className="act act-none" />
  const w = Math.max(4, Math.min(100, (db / 25) * 100))
  return <span className="act" title={`${db.toFixed(1)} dB au-dessus du bruit`}>
    <span className={db >= ACTIVE_DB ? 'act-fill act-on' : 'act-fill'} style={{ width: `${w}%` }} /></span>
}

/** Jeux de frequences (data/frequencies/*.json) : choix, ecoute, ajout, import, export. */
export function FrequencySets({ sets, roles, levels, current, prefill, onListen, onChanged }: {
  sets: FreqSet[]
  roles: Record<string, string>
  levels: Record<string, number>
  current: number | undefined
  prefill: { channel: string; mode: string; label?: string; at: number } | null // pre-remplit le formulaire
  onListen: (e: FreqEntry) => void
  onChanged: () => Promise<FreqSet[]>
}) {
  const [active, setActive] = useState<string>('lfpg')
  const [panel, setPanel] = useState<'none' | 'entry' | 'set'>('none')
  const [modulation, setModulation] = useState('am')
  const [channel, setChannel] = useState('')
  const [label, setLabel] = useState('')
  const [role, setRole] = useState('autre')
  const [target, setTarget] = useState('')
  const [setName, setSetName] = useState('')
  const [setSource, setSetSource] = useState('')
  const [lat, setLat] = useState('')
  const [lon, setLon] = useState('')
  const [message, setMessage] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const editable = sets.filter((s) => !s.builtin)
  const shown = sets.find((s) => s.id === active) ?? sets[0]

  useEffect(() => {
    if (prefill) {
      setChannel(prefill.channel); setModulation(prefill.mode); setLabel(prefill.label ?? '')
      setRole(prefill.mode === 'wfm' ? 'autre' : role); setPanel('entry'); setMessage(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefill])
  useEffect(() => {
    if (!editable.some((s) => s.id === target)) setTarget(editable[0]?.id ?? '')
  }, [editable, target])

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMessage(null)
    try {
      await fn()
      setMessage({ tone: 'ok', text: ok })
      return true
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
      return false
    }
  }

  const addEntry = async () => {
    const id = target
    if (await run(() => api(`/api/radio/sets/${id}/entries`, { channel, role, label, mode: modulation }),
      `${channel} ajoutée et enregistrée dans data/frequencies/${id}.json.`)) {
      setChannel(''); setLabel('')
      await onChanged()
      setActive(id)
    }
  }
  const createSet = async () => {
    let created: FreqSet | null = null
    const ok = await run(async () => {
      created = await api<FreqSet>('/api/radio/sets', {
        name: setName, source: setSource,
        airport_lat: lat ? Number(lat.replace(',', '.')) : null, airport_lon: lon ? Number(lon.replace(',', '.')) : null,
      })
    }, `Jeu « ${setName} » créé.`)
    if (ok && created) {
      setSetName(''); setSetSource(''); setLat(''); setLon('')
      await onChanged()
      setActive((created as FreqSet).id); setTarget((created as FreqSet).id); setPanel('entry')
    }
  }
  const importFile = async (file: File) => {
    let created: FreqSet | null = null
    const ok = await run(async () => {
      let data: unknown
      try { data = JSON.parse(await file.text()) } catch { throw new Error(`${file.name} n'est pas un fichier JSON valide`) }
      created = await api<FreqSet>('/api/radio/sets/import', data)
    }, `${file.name} importé.`)
    if (ok && created) { await onChanged(); setActive((created as FreqSet).id) }
    if (fileRef.current) fileRef.current.value = ''
  }
  const duplicate = async (s: FreqSet) => {
    let created: FreqSet | null = null
    if (await run(async () => { created = await api<FreqSet>(`/api/radio/sets/${s.id}/duplicate`, {}) },
      `Copie de « ${s.name} » créée : tu peux la modifier.`) && created) {
      await onChanged(); setActive((created as FreqSet).id)
    }
  }
  const removeSet = async (s: FreqSet) => {
    if (!window.confirm(`Supprimer le jeu « ${s.name} » et son fichier ?`)) return
    if (await run(() => api(`/api/radio/sets/${s.id}`, {}, 'DELETE'), `Jeu « ${s.name} » supprimé.`)) {
      await onChanged(); setActive('lfpg')
    }
  }
  const removeEntry = async (s: FreqSet, e: FreqEntry) => {
    if (await run(() => api(`/api/radio/sets/${s.id}/entries/${e.id}`, {}, 'DELETE'), `${e.channel} retirée.`)) await onChanged()
  }

  const grouped = shown ? Object.keys(roles).map((r) => ({ role: r, list: shown.entries.filter((e) => e.role === r) }))
    .filter((g) => g.list.length) : []

  return (
    <Card title="Fréquences">
      <div className="sets-bar">
        <div className="sets-tabs" role="tablist">
          {sets.map((s) => (
            <button key={s.id} role="tab" aria-selected={s.id === shown?.id}
              className={s.id === shown?.id ? 'set-tab set-tab-on' : 'set-tab'} onClick={() => setActive(s.id)}>
              {s.name}<span className="set-count">{s.entries.length}</span>{s.builtin && <span className="set-badge">fourni</span>}
            </button>
          ))}
        </div>
        <div className="sets-actions">
          <button className={panel === 'entry' ? 'plan' : 'ghost'} onClick={() => setPanel(panel === 'entry' ? 'none' : 'entry')}>+ Fréquence</button>
          <button className={panel === 'set' ? 'plan' : 'ghost'} onClick={() => setPanel(panel === 'set' ? 'none' : 'set')}>+ Jeu</button>
          <button className="ghost" onClick={() => fileRef.current?.click()}>Importer…</button>
          <input ref={fileRef} type="file" accept=".json,application/json" hidden
            onChange={(e) => e.target.files?.[0] && importFile(e.target.files[0])} />
        </div>
      </div>

      {message && <p className={message.tone === 'ok' ? 'banner banner-ok' : 'banner banner-warn'}>{message.text}</p>}

      {panel === 'entry' && (
        <div className="set-form">
          {editable.length === 0 ? (
            <p className="hint">Crée d'abord un jeu à toi (« + Jeu ») ou duplique le jeu fourni : il ne se modifie pas.</p>
          ) : <>
            <label>Fréquence (MHz)<input className="mono" placeholder="ex. 118,700" value={channel} onChange={(e) => setChannel(e.target.value)} /></label>
            <label>Nom<input placeholder={modulation === 'wfm' ? 'vide : nom RDS de la station' : 'ex. Tour Le Bourget'}
              value={label} onChange={(e) => setLabel(e.target.value)} /></label>
            <label>Mode<select value={modulation} onChange={(e) => setModulation(e.target.value)}>
              {Object.entries(MODES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label>Rôle<select value={role} onChange={(e) => setRole(e.target.value)}>
              {Object.entries(roles).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label>Dans le jeu<select value={target} onChange={(e) => setTarget(e.target.value)}>
              {editable.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
            <button className="plan" disabled={!channel.trim() || !target} onClick={addEntry}>Ajouter</button>
            <p className="hint set-form-hint">Écris la fréquence comme sur les cartes. Dans la bande aviation, un canal 8,33 kHz
              (ex. 119,255) est converti en vraie fréquence (119,250 MHz). Mode : AM pour l'aviation, FM large pour la radio,
              FM étroite pour les talkies-walkies, radioamateurs et la marine.</p>
          </>}
        </div>
      )}

      {panel === 'set' && (
        <div className="set-form">
          <label>Nom du jeu<input placeholder="ex. Le Bourget" value={setName} onChange={(e) => setSetName(e.target.value)} /></label>
          <label>Source<input placeholder="ex. carte VAC, juin 2026" value={setSource} onChange={(e) => setSetSource(e.target.value)} /></label>
          <label>Aéroport, latitude<input className="mono" placeholder="48,9694" value={lat} onChange={(e) => setLat(e.target.value)} /></label>
          <label>Longitude<input className="mono" placeholder="2,4414" value={lon} onChange={(e) => setLon(e.target.value)} /></label>
          <button className="plan" disabled={!setName.trim()} onClick={createSet}>Créer le jeu</button>
          <p className="hint set-form-hint">La position de l'aéroport est facultative : elle sert à « Écouter » un avion
            (choix de la tour, de l'approche… selon sa phase de vol, pour l'aéroport le plus proche).</p>
        </div>
      )}

      {shown && <>
        <div className="set-meta">
          <span className="sub">{shown.source || 'Source non précisée'}{shown.airport ? ` · aéroport ${shown.airport.lat.toFixed(4)}, ${shown.airport.lon.toFixed(4)}` : ''}</span>
          <span className="set-meta-actions">
            <a className="ghost" href={`/api/radio/sets/${shown.id}/export`} download={`${shown.id}.json`}>Exporter</a>
            <button className="ghost" onClick={() => duplicate(shown)}>Dupliquer</button>
            {!shown.builtin && <button className="ghost danger" onClick={() => removeSet(shown)}>Supprimer le jeu</button>}
          </span>
        </div>
        {shown.entries.length === 0 ? <p className="hint">Ce jeu est vide : ajoute une fréquence avec « + Fréquence ».</p> : (
          <div className="chan-groups">
            {grouped.map((g) => (
              <div key={g.role} className="chan-group">
                <h3>{roles[g.role]}</h3>
                <div className="chan-list">{g.list.map((e) => (
                  <div key={e.id} className="chan-row">
                    <button className={current === e.freq_hz ? 'chan chan-on' : 'chan'} onClick={() => onListen(e)}>
                      <span className="chan-name mono">{e.channel}</span>
                      <span className="chan-label">{e.label}{MODE_TAG[e.mode] && <span className="mode-tag small-tag">{MODE_TAG[e.mode]}</span>}</span>
                      <ActivityBar db={levels[String(e.freq_hz)]} />
                    </button>
                    {!shown.builtin && <button className="ghost small chan-del" title="Retirer" onClick={() => removeEntry(shown, e)}>✕</button>}
                  </div>
                ))}</div>
              </div>
            ))}
          </div>
        )}
      </>}
      <p className="hint">Chaque jeu est un fichier <span className="mono">data/frequencies/&lt;nom&gt;.json</span>.
        « Paris-Charles de Gaulle » est fourni (SIA, AIP LFPG, juin 2026) et ne se modifie pas : duplique-le pour
        l'adapter. Un fichier exporté peut être réimporté ou partagé.</p>
    </Card>
  )
}

export { ACTIVE_DB }
