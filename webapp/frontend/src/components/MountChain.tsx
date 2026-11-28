import type { MountStatus, UsbDevice } from '../types'

type Step = { label: string; detail: string; state: 'ok' | 'bad' | 'wait' }

/** Chaine de connexion de la monture : cable USB -> pilote -> port serie -> trepied/raquette. */
export function MountChain({ mount, adapter, checked }: { mount: MountStatus; adapter?: UsbDevice; checked: boolean }) {
  const responds = mount.state === 'connecte' || mount.state === 'en mouvement'
  const steps: Step[] = [
    {
      label: 'Câble USB',
      detail: adapter?.present ? 'adaptateur FTDI branché' : checked ? 'adaptateur non détecté' : 'vérification…',
      state: adapter?.present ? 'ok' : checked ? 'bad' : 'wait',
    },
    {
      label: 'Pilote',
      detail: adapter?.present
        ? adapter.working ? `${adapter.driver?.provider ?? ''} ${adapter.driver?.version ?? ''}`.trim() || 'installé' : adapter.problem || 'en erreur'
        : '—',
      state: adapter?.present ? (adapter.working ? 'ok' : 'bad') : checked ? 'bad' : 'wait',
    },
    {
      label: 'Port série',
      detail: adapter?.port
        ? adapter.port === mount.port ? adapter.port : `${adapter.port} (config : ${mount.port || 'aucun'})`
        : mount.port || '—',
      state: adapter?.port ? (adapter.port === mount.port ? 'ok' : 'bad') : checked ? 'bad' : 'wait',
    },
    {
      label: 'Trépied / raquette',
      detail: responds ? 'détecté, répond' : mount.state === 'occupe' ? 'port utilisé ailleurs' : mount.state === 'inconnu' ? 'vérification…' : 'ne répond pas (éteint ?)',
      state: responds ? 'ok' : mount.state === 'occupe' || mount.state === 'inconnu' ? 'wait' : 'bad',
    },
  ]
  return (
    <ol className="chain" aria-label="Chaîne de connexion de la monture">
      {steps.map((s) => (
        <li key={s.label} className={`chain-step chain-${s.state}`}>
          <span className="chain-icon">{s.state === 'ok' ? '✓' : s.state === 'bad' ? '✕' : '…'}</span>
          <span className="chain-text"><span className="chain-label">{s.label}</span><span className="chain-detail">{s.detail}</span></span>
        </li>
      ))}
    </ol>
  )
}
