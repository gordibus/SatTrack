/** Appel JSON au backend ; leve une Error avec le message 'detail' de FastAPI. */
export async function api<T>(path: string, body?: unknown, method = 'POST'): Promise<T> {
  const res = await fetch(path, body === undefined ? undefined : {
    method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error((data as { detail?: string }).detail ?? `erreur ${res.status}`)
  return data as T
}

export interface CategoryDef {
  key: string
  label: string
  decoders: Record<string, string>
}

export interface CategorizedSatellite {
  norad_id: number
  satellite_name: string
  orbit: 'defilant' | 'geostationnaire'
  modulation: string | null
  category: string
  category_label: string
  decoder: string | null
}

export interface CategoryTable {
  categories: CategoryDef[]
  satellites: CategorizedSatellite[]
}

export const CARDINALS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSO', 'SO', 'OSO', 'O', 'ONO', 'NO', 'NNO']
export const cardinal = (az: number) => CARDINALS[Math.round(az / 22.5) % 16]
