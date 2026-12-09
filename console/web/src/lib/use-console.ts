import { createContext, useContext } from 'react'
import type { StreamState } from './api'
import type { ConsoleEvent, ControlPatch, RuntimeConfig, Status } from './types'

export interface ConsoleState {
  status: Status | null
  error: string
  events: ConsoleEvent[]
  stream: StreamState
  saving: boolean
  refresh: () => Promise<void>
  update: (patch: ControlPatch) => Promise<RuntimeConfig>
}
export const ConsoleContext = createContext<ConsoleState | null>(null)
export function useConsole() {
  const state = useContext(ConsoleContext)
  if (!state) throw new Error('Console provider is missing')
  return state
}
