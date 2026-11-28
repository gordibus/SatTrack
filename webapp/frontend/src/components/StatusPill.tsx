export type Tone = 'ok' | 'warn' | 'off' | 'idle'

export function StatusPill({ tone, label }: { tone: Tone; label: string }) {
  return (
    <span className={`pill pill-${tone}`}>
      <span className="pill-dot" />
      {label}
    </span>
  )
}
