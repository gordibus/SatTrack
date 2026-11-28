import { useEffect, useState } from 'react'
import { useStatus } from './hooks/useStatus'
import { Active } from './pages/Active'
import { Aircraft, type Plane } from './pages/Aircraft'
import { Archives } from './pages/Archives'
import { Config } from './pages/Config'
import { Dashboard } from './pages/Dashboard'
import { Decode } from './pages/Decode'
import { Gps } from './pages/Gps'
import { Passes } from './pages/Passes'
import { Planned } from './pages/Planned'
import { Radio } from './pages/Radio'
import { Security } from './pages/Security'

// Memes onglets que le TUI, plus GPS (test de reception satellite propre a la webapp).
const TABS = ['Dashboard', 'Passages', 'Planifié', 'En cours', 'Décodage', 'GPS', 'Sécurité', 'Archives', 'Config'] as const
type Tab = (typeof TABS)[number]
const READY: Tab[] = [...TABS]

type Space = 'satellites' | 'avions' | 'radio'

function initialTab(): Tab {
  const h = decodeURIComponent(location.hash.slice(1))
  return (READY as string[]).includes(h) ? (h as Tab) : 'Dashboard'
}

export default function App() {
  const { status, link } = useStatus()
  const [now, setNow] = useState(() => Date.now())
  const [tab, setTab] = useState<Tab>(initialTab)
  const [decodeFile, setDecodeFile] = useState<string | null>(null)
  const [listenTarget, setListenTarget] = useState<Plane | null>(null)
  const [securityFile, setSecurityFile] = useState<{ name: string; kind: 'iq' | 'image' } | null>(null)
  const [space, setSpace] = useState<Space>(() =>
    location.hash === '#radio' ? 'radio' : location.hash === '#avions' ? 'avions' : 'satellites')

  const go = (t: Tab) => {
    setTab(t)
    history.replaceState(null, '', `#${encodeURIComponent(t)}`)
  }
  const goSpace = (sp: Space) => {
    setSpace(sp)
    history.replaceState(null, '', sp === 'satellites' ? `#${encodeURIComponent(tab)}` : `#${sp}`)
  }

  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])

  // Lien direct ou bouton Precedent : l'adresse (#GPS, #radio...) choisit l'espace et l'onglet.
  useEffect(() => {
    const onHash = () => {
      const h = decodeURIComponent(location.hash.slice(1))
      if (h === 'radio' || h === 'avions') setSpace(h)
      else if ((READY as string[]).includes(h)) { setSpace('satellites'); setTab(h as Tab) }
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <img src="/favicon.svg" alt="" width={28} height={28} />
          <span className="brand-name">SatRX</span>
          <div className="seg space" role="group" aria-label="Espace">
            <button className={space === 'satellites' ? 'seg-on' : ''} onClick={() => goSpace('satellites')}>Satellites</button>
            <button className={space === 'avions' ? 'seg-on' : ''} onClick={() => goSpace('avions')}>Suivi d'avions</button>
            <button className={space === 'radio' ? 'seg-on' : ''} onClick={() => goSpace('radio')}>Écoute radio</button>
          </div>
        </div>
        <div className="topbar-right">
          {link === 'hors ligne' && <span className="offline">Serveur injoignable</span>}
          <span className="clock mono" title={link === 'en direct' ? 'Liaison avec le serveur établie' : 'Liaison avec le serveur coupée'}>
            <span className={`link-dot link-${link === 'en direct' ? 'on' : link === 'connexion' ? 'wait' : 'off'}`} />
            {new Date(now).toLocaleTimeString('fr-FR')}
            <span className="clock-utc">{new Date(now).toISOString().slice(11, 19)} UTC</span>
          </span>
        </div>
      </header>

      {space === 'satellites' && <nav className="tabs" aria-label="Sections">
        {TABS.map((t) => (
          <button key={t} className={t === tab ? 'tab tab-active' : 'tab'} disabled={!READY.includes(t)}
            title={READY.includes(t) ? undefined : 'Bientôt'} onClick={() => go(t)}>
            {t}{t === 'En cours' && status?.mount.action?.startsWith('Suivi') && <span className="tab-rec" />}
          </button>
        ))}
      </nav>}

      <main className={space === 'satellites' ? 'content' : 'content content-solo'}>
        {space === 'radio' && <Radio target={listenTarget} onClearTarget={() => setListenTarget(null)}
          onBackToRadar={() => goSpace('avions')} />}
        {space === 'avions' && <Aircraft status={status} onListen={(p) => { setListenTarget(p); goSpace('radio') }} />}
        {space === 'satellites' && tab === 'Dashboard' && <Dashboard status={status} onConfigure={() => go('Config')} />}
        {space === 'satellites' && tab === 'Passages' && <Passes now={now} status={status} />}
        {space === 'satellites' && tab === 'Planifié' && <Planned now={now} onOpenActive={() => go('En cours')} />}
        {space === 'satellites' && tab === 'En cours' && <Active status={status} />}
        {space === 'satellites' && tab === 'Décodage' && <Decode preselect={decodeFile} />}
        {space === 'satellites' && tab === 'GPS' && <Gps />}
        {space === 'satellites' && tab === 'Sécurité' && <Security preselect={securityFile} />}
        {space === 'satellites' && tab === 'Archives' && <Archives
          onDecode={(name) => { setDecodeFile(name); go('Décodage') }}
          onSecurity={(name, kind) => { setSecurityFile({ name, kind }); go('Sécurité') }} />}
        {space === 'satellites' && tab === 'Config' && <Config />}
      </main>
    </div>
  )
}
